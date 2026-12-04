"""Cron-Scheduling für Pipeline-Läufe via APScheduler.

Die db.py-Tabelle 'schedules' ist die fachliche Quelle (Label, Pipeline, Parameter,
enabled, last_run_at) für die UI; APScheduler bekommt pro Schedule einen eigenen Job
mit deterministischer ID (schedule-<id>) in einem persistenten SQLAlchemy-Jobstore
(gleiche dashboard.db-Datei, eigene Tabelle) -- so überleben Schedules einen Neustart
des Dashboards, ohne dass wir die Cron-Logik selbst nachbauen müssen.
"""

from __future__ import annotations

from typing import Optional

from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

import db
import runner
from db import DB_PATH

TIMEZONE = "Europe/Berlin"

_scheduler: Optional[BackgroundScheduler] = None


def _job_id(schedule_id: int) -> str:
    return f"schedule-{schedule_id}"


def _run_schedule(schedule_id: int) -> None:
    sched = db.get_schedule(schedule_id)
    if not sched or not sched["enabled"]:
        return
    runner.start_run(sched["pipeline"], sched["params"], triggered_by="scheduler")
    db.mark_schedule_ran(schedule_id)


def _register_job(sched: dict) -> None:
    trigger = CronTrigger.from_crontab(sched["cron_expr"], timezone=TIMEZONE)
    _scheduler.add_job(
        _run_schedule,
        trigger=trigger,
        args=[sched["id"]],
        id=_job_id(sched["id"]),
        replace_existing=True,
        misfire_grace_time=3600,
    )


def init_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler is not None:
        return _scheduler

    jobstores = {"default": SQLAlchemyJobStore(url=f"sqlite:///{DB_PATH}")}
    _scheduler = BackgroundScheduler(jobstores=jobstores, timezone=TIMEZONE)
    _scheduler.start()

    for sched in db.list_schedules():
        if sched["enabled"]:
            _register_job(sched)
    return _scheduler


def add_schedule(pipeline: str, params: dict, cron_expr: str, label: str = "") -> int:
    CronTrigger.from_crontab(cron_expr, timezone=TIMEZONE)  # wirft ValueError bei kaputtem Ausdruck
    schedule_id = db.create_schedule(pipeline, params, cron_expr, label)
    _register_job(db.get_schedule(schedule_id))
    return schedule_id


def remove_schedule(schedule_id: int) -> None:
    if _scheduler is not None:
        try:
            _scheduler.remove_job(_job_id(schedule_id))
        except Exception:
            pass
    db.delete_schedule(schedule_id)


def set_schedule_enabled(schedule_id: int, enabled: bool) -> None:
    db.set_schedule_enabled(schedule_id, enabled)
    if _scheduler is None:
        return
    if enabled:
        sched = db.get_schedule(schedule_id)
        if sched:
            _register_job(sched)
    else:
        try:
            _scheduler.remove_job(_job_id(schedule_id))
        except Exception:
            pass
