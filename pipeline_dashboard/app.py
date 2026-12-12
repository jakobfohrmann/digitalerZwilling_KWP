"""Pipeline-Dashboard: lokale/containerisierte Flask-App zum Anstoßen/Überwachen/Planen
von ETL-, Compute- und PostGIS-Import-Läufen (1_ETL/run_etl.py, 2_COMPUTE/compute_main.py,
push_to_db.py) -- inklusive Drag-and-Drop-Upload der ETL-Eingabedateien, damit keine Datei
mehr manuell ins Repo-Dateisystem gelegt werden muss.

Start (lokal):
  cd pipeline_dashboard && python app.py   -> http://localhost:5050
Start (Docker): siehe docker-compose.yml, Service 'dashboard'.
"""

from __future__ import annotations

import json
import os
import queue
import time

from flask import Flask, Response, jsonify, render_template, request, stream_with_context

import ags_fetch
import db
import pipelines
import runner
import scheduler
import uploads
import zensus

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024 * 1024  # 2 GB -- LOD1/LOD2-GML-Kacheln können groß sein

# Dashboard und Karte (Service 'web') laufen im einfachen docker-compose-Setup auf
# demselben Host, nur Port 5555 -- das Standard-Compose-File braucht dafür keine
# Konfiguration, siehe dashboard.html (errät das aus dem Hostnamen). Sobald beide
# Services aber über unterschiedliche Reverse-Proxy-Hostnamen laufen (z.B. eigene
# Subdomains hinter Caddy, wie im Test-Deployment), stimmt diese Annahme nicht mehr --
# MAP_URL als Override setzen, um die echte URL direkt vorzugeben.
MAP_URL = os.environ.get("MAP_URL", "")


@app.route("/")
def index():
    return render_template("dashboard.html", map_url=MAP_URL)


@app.route("/api/pipelines")
def api_pipelines():
    return jsonify(pipelines.public_pipeline_config())


@app.route("/api/etl/available-gpkgs")
def api_available_gpkgs():
    return jsonify(pipelines.available_gpkgs())


@app.route("/api/compute/available-gpkgs")
def api_available_compute_inputs():
    return jsonify(pipelines.available_compute_inputs())


# --- ALKIS-Gebäude per AGS/Name (WFS-Fetch statt Upload) ---

@app.route("/api/ags/fetch", methods=["POST"])
def api_ags_fetch():
    payload = request.get_json(silent=True) or {}
    ags = str(payload.get("ags", "")).strip() or None
    name = str(payload.get("name", "")).strip() or None
    try:
        result = ags_fetch.fetch_gemeinde(ags, name)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(result), (201 if result["ok"] else 500)


# --- Zensus (einmaliges bundesweites Caching, Zuschnitt läuft automatisch mit /api/ags/fetch) ---

@app.route("/api/zensus/status")
def api_zensus_status():
    return jsonify({"cached": zensus.is_cached()})


@app.route("/api/zensus/cache", methods=["POST"])
def api_zensus_cache():
    payload = request.get_json(silent=True) or {}
    result = zensus.cache_bundesweit(force=bool(payload.get("force")))
    return jsonify(result), (201 if result["ok"] else 500)


# --- Uploads ---

@app.route("/api/uploads/spec")
def api_uploads_spec():
    return jsonify(uploads.get_spec())


@app.route("/api/uploads/<kind>", methods=["POST"])
def api_upload(kind: str):
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "Keine Datei(en) im Request."}), 400
    gemeinde = request.form.get("gemeinde")
    try:
        result = uploads.save_upload(kind, files, gemeinde)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(result), 201


# --- Runs ---

@app.route("/api/runs", methods=["GET"])
def api_list_runs():
    return jsonify(db.list_runs())


@app.route("/api/runs", methods=["POST"])
def api_start_run():
    payload = request.get_json(silent=True) or {}
    pipeline_key = payload.get("pipeline")
    params = payload.get("params", {})
    try:
        cfg = pipelines.get_pipeline(pipeline_key)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    for p in cfg["params"]:
        if p.get("required") and not str(params.get(p["name"], "")).strip():
            return jsonify({"error": f"Parameter '{p['name']}' ist erforderlich."}), 400

    run_id = runner.start_run(pipeline_key, params, triggered_by="manual")
    return jsonify({"run_id": run_id}), 201


@app.route("/api/runs/<int:run_id>")
def api_get_run(run_id: int):
    run = db.get_run(run_id)
    if run is None:
        return jsonify({"error": "Run nicht gefunden."}), 404
    return jsonify(run)


@app.route("/api/runs/<int:run_id>/cancel", methods=["POST"])
def api_cancel_run(run_id: int):
    ok = runner.cancel_run(run_id)
    return jsonify({"cancelled": ok})


@app.route("/api/runs/<int:run_id>/stream")
def api_stream_run(run_id: int):
    def generate():
        run = db.get_run(run_id)
        if run is None:
            yield f"event: error\ndata: {json.dumps({'error': 'Run nicht gefunden.'})}\n\n"
            return

        yield f"event: snapshot\ndata: {json.dumps(run)}\n\n"

        if run["status"] not in ("running",):
            yield "event: done\ndata: {}\n\n"
            return

        q = runner.subscribe(run_id)
        try:
            while True:
                try:
                    event = q.get(timeout=15)
                except queue.Empty:
                    yield ": keepalive\n\n"
                    continue
                event_type = event.pop("type")
                yield f"event: {event_type}\ndata: {json.dumps(event)}\n\n"
                if event_type == "done":
                    break
        finally:
            runner.unsubscribe(run_id, q)

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- Schedules ---

@app.route("/api/schedules", methods=["GET"])
def api_list_schedules():
    return jsonify(db.list_schedules())


@app.route("/api/schedules", methods=["POST"])
def api_create_schedule():
    payload = request.get_json(silent=True) or {}
    pipeline_key = payload.get("pipeline")
    params = payload.get("params", {})
    cron_expr = str(payload.get("cron_expr", "")).strip()
    label = str(payload.get("label", "")).strip()

    try:
        pipelines.get_pipeline(pipeline_key)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not cron_expr:
        return jsonify({"error": "cron_expr ist erforderlich (z.B. '0 2 * * *' = täglich 02:00)."}), 400

    try:
        schedule_id = scheduler.add_schedule(pipeline_key, params, cron_expr, label)
    except ValueError as e:
        return jsonify({"error": f"Ungültiger Cron-Ausdruck: {e}"}), 400
    return jsonify({"schedule_id": schedule_id}), 201


@app.route("/api/schedules/<int:schedule_id>", methods=["DELETE"])
def api_delete_schedule(schedule_id: int):
    scheduler.remove_schedule(schedule_id)
    return jsonify({"ok": True})


@app.route("/api/schedules/<int:schedule_id>/toggle", methods=["POST"])
def api_toggle_schedule(schedule_id: int):
    sched = db.get_schedule(schedule_id)
    if sched is None:
        return jsonify({"error": "Schedule nicht gefunden."}), 404
    scheduler.set_schedule_enabled(schedule_id, not sched["enabled"])
    return jsonify({"enabled": not sched["enabled"]})


db.init_db()
scheduler.init_scheduler()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5050, debug=True, threaded=True, use_reloader=False)
