"""Führt Pipeline-Schritte als Subprozesse aus (wie run_etl.py/run_compute.py es schon
tun), streamt Status + Log-Zeilen live pro Run an alle abonnierten SSE-Verbindungen
und schreibt denselben Stand in SQLite (db.py), damit ein Browser-Reload die Run-
Historie nicht verliert.
"""

from __future__ import annotations

import queue
import subprocess
import sys
import threading

import db
import pipelines

_subscribers: dict[int, list[queue.Queue]] = {}
_subscribers_lock = threading.Lock()

_active_processes: dict[int, subprocess.Popen] = {}
_active_lock = threading.Lock()

_cancelled: set[int] = set()


def subscribe(run_id: int) -> queue.Queue:
    q: queue.Queue = queue.Queue()
    with _subscribers_lock:
        _subscribers.setdefault(run_id, []).append(q)
    return q


def unsubscribe(run_id: int, q: queue.Queue) -> None:
    with _subscribers_lock:
        subs = _subscribers.get(run_id, [])
        if q in subs:
            subs.remove(q)


def _emit(run_id: int, event: dict) -> None:
    with _subscribers_lock:
        subs = list(_subscribers.get(run_id, []))
    for q in subs:
        q.put(event)


def start_run(pipeline_key: str, params: dict, triggered_by: str = "manual") -> int:
    cfg = pipelines.get_pipeline(pipeline_key)
    run_id = db.create_run(pipeline_key, params, triggered_by)
    db.add_run_steps(run_id, cfg["steps"])
    thread = threading.Thread(target=_execute_run, args=(run_id, pipeline_key, params), daemon=True)
    thread.start()
    return run_id


def cancel_run(run_id: int) -> bool:
    _cancelled.add(run_id)
    with _active_lock:
        proc = _active_processes.get(run_id)
    if proc and proc.poll() is None:
        proc.terminate()
        return True
    return False


def _execute_run(run_id: int, pipeline_key: str, params: dict) -> None:
    cfg = pipelines.get_pipeline(pipeline_key)
    steps = cfg["steps"]
    try:
        from_step = int(params.get("from_step", 1) or 1)
    except (TypeError, ValueError):
        from_step = 1
    cwd = cfg["cwd"]

    db.update_run_status(run_id, "running")
    _emit(run_id, {"type": "run_status", "status": "running"})

    overall_ok = True
    for i, (script, _label) in enumerate(steps):
        step_num = i + 1

        if run_id in _cancelled or step_num < from_step:
            status = "cancelled" if run_id in _cancelled else "skipped"
            db.update_step_status(run_id, i, status)
            _emit(run_id, {"type": "step_status", "step_index": i, "status": status})
            continue

        args = cfg["build_args"](params, i, from_step)
        db.update_step_status(run_id, i, "running", start=True)
        _emit(run_id, {"type": "step_status", "step_index": i, "status": "running"})

        script_path = cwd / script
        try:
            proc = subprocess.Popen(
                [sys.executable, str(script_path), *args],
                cwd=str(cwd),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except Exception as e:
            msg = f"[FEHLER beim Start] {e}\n"
            db.append_step_log(run_id, i, msg)
            db.update_step_status(run_id, i, "failed", finish=True)
            _emit(run_id, {"type": "step_log", "step_index": i, "line": msg})
            _emit(run_id, {"type": "step_status", "step_index": i, "status": "failed"})
            overall_ok = False
            break

        with _active_lock:
            _active_processes[run_id] = proc

        for line in proc.stdout:
            db.append_step_log(run_id, i, line)
            _emit(run_id, {"type": "step_log", "step_index": i, "line": line})

        proc.wait()
        with _active_lock:
            _active_processes.pop(run_id, None)

        if run_id in _cancelled:
            db.update_step_status(run_id, i, "cancelled", finish=True)
            _emit(run_id, {"type": "step_status", "step_index": i, "status": "cancelled"})
            overall_ok = False
            break

        if proc.returncode != 0:
            db.update_step_status(run_id, i, "failed", finish=True)
            _emit(run_id, {"type": "step_status", "step_index": i, "status": "failed"})
            overall_ok = False
            break

        db.update_step_status(run_id, i, "success", finish=True)
        _emit(run_id, {"type": "step_status", "step_index": i, "status": "success"})

    final_status = "cancelled" if run_id in _cancelled else ("success" if overall_ok else "failed")
    db.update_run_status(run_id, final_status, finished=True)
    _emit(run_id, {"type": "run_status", "status": final_status})
    _emit(run_id, {"type": "done"})
    _cancelled.discard(run_id)
