"""Run background jobs.

    python -m app.worker          keep running, polling for work
    python -m app.worker --once   run what is queued now, then exit (e.g. from cron)

It also runs the billing sweep (ElimuBora's invoices to schools, and reminders) every billing_sweep_minutes.
"""
import logging
import sys
import threading
import time

from .config import get_settings
from .db import SessionLocal
from .services import billing, jobs

log = logging.getLogger("app.worker")
POLL_SECONDS = 2.0


def sweep() -> None:
    with SessionLocal() as db:
        r = billing.sweep(db)
    if r["issued"] or r["reminders"]:
        log.info("billing: %s invoice(s) issued, %s reminder(s) sent", r["issued"], r["reminders"])


def loop(stop: threading.Event | None = None) -> None:
    log.info("job worker started")
    next_sweep = 0.0
    while not (stop and stop.is_set()):
        try:
            if time.monotonic() >= next_sweep:
                next_sweep = time.monotonic() + get_settings().billing_sweep_minutes * 60
                sweep()
            if not jobs.run_one():
                time.sleep(POLL_SECONDS)
        except Exception:  # database down etc.: wait and try again
            log.exception("worker loop error")
            time.sleep(10)


def start_in_thread() -> threading.Event:
    stop = threading.Event()
    threading.Thread(target=loop, args=(stop,), name="job-worker", daemon=True).start()
    return stop


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if "--once" in sys.argv:
        sweep()
        print(f"Ran {jobs.run_pending()} job(s).")
    else:
        loop()
