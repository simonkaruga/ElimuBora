"""Slow down guessing: after too many failures for one key (a phone, an email, a user) it is locked for a while.

Stored in the database so it holds across API workers and restarts. Each call commits its own row change
on a separate session, so a failed sign-in is counted even though the request then raises.
"""
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..db import SessionLocal
from ..models import AuthThrottle
from ..util import now

WINDOW = timedelta(minutes=15)
LOCK = timedelta(minutes=15)
# Over a whole day, for six-digit codes: fresh codes and short locks would otherwise allow a few hundred
# guesses a day at the same phone or account, enough to get in within months.
DAY = timedelta(hours=24)
CODE_GUESSES_PER_DAY = 15


def check(key: str) -> None:
    """Raise 429 while the key is locked."""
    with SessionLocal() as db:
        row = db.scalar(select(AuthThrottle).where(AuthThrottle.key == key))
        if row and row.locked_until and row.locked_until > now():
            mins = max(1, int((row.locked_until - now()).total_seconds() // 60) + 1)
            wait = f"{mins} minute{'s' if mins > 1 else ''}" if mins <= 90 else f"{round(mins / 60)} hours"
            raise HTTPException(429, f"Too many failed attempts. Try again in {wait}.")


def fail(key: str, limit: int = 10, window: timedelta = WINDOW, lock: timedelta = LOCK) -> None:
    try:
        _fail(key, limit, window, lock)
    except IntegrityError:  # two first failures at once: the row exists now
        _fail(key, limit, window, lock)


def fail_code(key: str) -> None:
    """A wrong six-digit code (SMS or authenticator): counted per day, locked until tomorrow past the limit."""
    fail(key, CODE_GUESSES_PER_DAY, DAY, DAY)


def _fail(key: str, limit: int, window: timedelta, lock: timedelta) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(AuthThrottle).where(AuthThrottle.key == key).with_for_update())
        t = now()
        if row is None:
            row = AuthThrottle(key=key, failures=0, window_start=t)
            db.add(row)
        if t - row.window_start > window:
            row.failures, row.window_start = 0, t
        row.failures += 1
        if row.failures >= limit:
            row.locked_until, row.failures, row.window_start = t + lock, 0, t
        db.commit()


def clear(key: str) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(AuthThrottle).where(AuthThrottle.key == key))
        if row:
            db.delete(row)
            db.commit()
