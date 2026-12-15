"""Run background jobs.

    python -m app.worker          keep running, polling for work
    python -m app.worker --once   run what is queued now, then exit (e.g. from cron)
"""
import logging
import sys
import threading
import time

from .services import jobs

log = logging.getLogger("app.worker")
POLL_SECONDS = 2.0


def loop(stop: threading.Event | None = None) -> None:
    log.info("job worker started")
    while not (stop and stop.is_set()):
        try:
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
        print(f"Ran {jobs.run_pending()} job(s).")
    else:
        loop()
