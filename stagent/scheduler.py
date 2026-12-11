"""Tâches planifiées : collecte régulière dans une plage horaire, résumé quotidien par e-mail."""

from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from . import config, db, notify, pipeline

log = logging.getLogger("stagent")
_scheduler: BackgroundScheduler | None = None


def _collect_job() -> None:
    try:
        reports = pipeline.collect()
        log.info("collecte planifiée : %s", ", ".join(f"{r.source}={'ok' if r.ok else 'erreur'}" for r in reports))
        if config.app_settings()["notifications"]["email"]:
            notify.digest(only_new=True)
    except notify.NotifyError as exc:
        log.warning("notification impossible : %s", exc)
    except Exception:  # noqa: BLE001
        log.exception("collecte planifiée en erreur")


def _daily_job() -> None:
    try:
        if config.app_settings()["notifications"]["email"]:
            notify.digest(only_new=True)
    except Exception:  # noqa: BLE001
        log.exception("résumé quotidien en erreur")


def start() -> BackgroundScheduler | None:
    global _scheduler
    settings = config.app_settings()["planification"]
    if not settings.get("active", True):
        return None
    _scheduler = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600})
    every = max(1, int(settings["frequence_heures"]))
    hours = f"{int(settings['heure_debut'])}-{int(settings['heure_fin'])}/{every}"
    _scheduler.add_job(_collect_job, CronTrigger(hour=hours, minute=5), id="collecte")
    hh, mm = str(settings["resume_quotidien"]).split(":")
    _scheduler.add_job(_daily_job, CronTrigger(hour=int(hh), minute=int(mm)), id="resume")
    _scheduler.start()
    with db.session() as s:
        db.log(s, "planification", f"collecte à {hours}h05, résumé à {settings['resume_quotidien']}")
        s.commit()
    return _scheduler


def stop() -> None:
    if _scheduler:
        _scheduler.shutdown(wait=False)


def next_runs() -> dict[str, str]:
    if not _scheduler:
        return {}
    return {j.id: j.next_run_time.strftime("%d/%m %H:%M") for j in _scheduler.get_jobs() if j.next_run_time}
