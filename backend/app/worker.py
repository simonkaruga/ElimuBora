"""Run background jobs.

    python -m app.worker          keep running, polling for work
    python -m app.worker --once   run what is queued now, then exit (e.g. from cron)

It also runs the billing sweep (ElimuBora's invoices to schools, and reminders) every billing_sweep_minutes,
sends alerts about new errors and late backups, and clears out old sign-in codes once a day.

On SIGTERM (a deploy, "docker stop") it finishes the job in hand and then exits, so nothing runs twice.
"""
import logging
import signal
import sys
import threading
import time

from . import migrate
from .config import get_settings
from .db import SessionLocal
from .services import billing, errors, etims, jobs, paystack, push, system

log = logging.getLogger("app.worker")
POLL_SECONDS = 2.0


def sweep() -> None:
    with SessionLocal() as db:
        r = billing.sweep(db)
    if r["issued"] or r["reminders"]:
        log.info("billing: %s invoice(s) issued, %s reminder(s) sent", r["issued"], r["reminders"])


def _beat() -> None:
    with SessionLocal() as db:
        system.put(db, "worker")
        db.commit()


def _watch() -> None:
    errors.send_alerts()
    with SessionLocal() as db:
        system.watch(db)


def _etims() -> None:
    with SessionLocal() as db:
        if n := etims.send_pending(db):
            log.info("eTIMS: %s invoice(s) signed", n)


def _push() -> None:
    with SessionLocal() as db:
        if n := push.send_pending(db):
            log.info("push: %s notification(s) sent", n)


def _paystack() -> None:
    with SessionLocal() as db:
        if n := paystack.check_pending(db):
            log.info("paystack: %s late payment(s) recorded", n)


def _tidy() -> None:
    with SessionLocal() as db:
        system.tidy(db)


def _wait_for_schema(stop: threading.Event) -> None:
    """At a first start the migrations may still be running."""
    while not stop.is_set():
        try:
            if not migrate.behind(get_settings().database_url):
                return
            log.info("waiting for the database migrations")
        except Exception as exc:
            log.warning("waiting for the database: %s", type(exc).__name__)
        stop.wait(POLL_SECONDS)


def loop(stop: threading.Event | None = None) -> None:
    stop = stop or threading.Event()
    _wait_for_schema(stop)
    log.info("job worker started")
    chores = [("heartbeat", _beat, 30), ("alerts", _watch, 60), ("tidy", _tidy, 86400), ("etims", _etims, 30),
              ("push", _push, 3), ("paystack", _paystack, 300),
              ("billing sweep", sweep, get_settings().billing_sweep_minutes * 60)]
    due = {name: 0.0 for name, _, _ in chores}
    while not stop.is_set():
        for name, fn, every in chores:
            if time.monotonic() < due[name]:
                continue
            try:
                fn()
                due[name] = time.monotonic() + every
            except Exception as exc:  # try this one again soon; the others and the jobs carry on
                log.exception("%s failed", name)
                errors.record("worker", exc, name)
                due[name] = time.monotonic() + 60
        try:
            if not jobs.run_one():
                stop.wait(POLL_SECONDS)
        except Exception as exc:  # database down etc.: wait and try again
            log.exception("worker loop error")
            errors.record("worker", exc, "job queue")
            stop.wait(10)
    log.info("job worker stopped")


def start_in_thread() -> threading.Event:
    stop = threading.Event()
    threading.Thread(target=loop, args=(stop,), name="job-worker", daemon=True).start()
    return stop


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if "--once" in sys.argv:
        sweep()
        _watch()
        print(f"Ran {jobs.run_pending()} job(s).")
    else:
        stopping = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stopping.set())
        loop(stopping)
