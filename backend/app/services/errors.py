"""Errors from the API, the worker and browsers, kept in our own database and grouped so a repeat only raises a
count. ElimuBora's admins read them in the partner portal (System); the worker sends the alerts.

Learner and parent data must not leak into an error log: no request bodies, addresses, variables or query values
are stored, only code locations, and messages are masked."""
import hashlib
import logging
import re
import traceback
from datetime import timedelta

from sqlalchemy import case, delete, func, null, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError

from ..config import get_settings
from ..db import SessionLocal
from ..models import ErrorEvent
from ..util import now

log = logging.getLogger("elimubora.errors")
BROWSER_PER_HOUR = 60  # different browser errors kept per hour, so a script cannot fill the table


def mask(text: str) -> str:
    """The first line, without what could identify someone: quoted or bracketed values, emails, numbers."""
    line = (text or "").strip().split("\n")[0]
    line = re.sub(r"=\([^)]*\)", "=(…)", line)
    line = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "(email)", line)
    line = re.sub(r"'[^']*[\s\d][^']*'|\"[^\"]*[\s\d][^\"]*\"", "'…'", line)
    return re.sub(r"\+?\d{4,}", "#", line)[:300]


def mask_path(path: str) -> str:
    """/learners/123?name=x -> /learners/#"""
    return re.sub(r"/[^/]*\d[^/]*", "/#", (path or "").split("?")[0].split("#")[0])[:160]


def mask_frames(lines: list[str]) -> str | None:
    """Browser stack lines without the address they ran from."""
    return "\n".join(re.sub(r"https?://[^/\s]+", "", re.sub(r"\?[^:)\s]*", "", ln))[:200] for ln in lines) or None


def _frames(exc: BaseException) -> tuple[str, str]:
    """(code locations, the deepest one inside our own code)."""
    frames = traceback.extract_tb(exc.__traceback__)
    ours = [f for f in frames if "/app/" in f.filename and "site-packages" not in f.filename]
    lines = [f"{f.filename.rsplit('/app/', 1)[-1]}:{f.lineno} in {f.name}\n    {f.line or ''}" for f in (ours or frames)[-25:]]
    last = (ours or frames)[-1:]
    return "\n".join(lines), f"{last[0].filename.rsplit('/', 1)[-1]}:{last[0].name}" if last else ""


def store(source: str, kind: str, message: str, place: str, trace: str | None, spot: str = "",
          school_id: int | None = None) -> str | None:
    """Count the error; returns the short code people can quote to support. Never raises."""
    fp = hashlib.sha256(f"{source}|{kind}|{place}|{spot}".encode()).hexdigest()
    t = now()
    try:
        with SessionLocal() as db:
            if source == "browser":
                fresh = db.scalar(select(func.count()).select_from(ErrorEvent).where(
                    ErrorEvent.source == "browser", ErrorEvent.first_seen > t - timedelta(hours=1)))
                if fresh >= BROWSER_PER_HOUR and not db.scalar(select(ErrorEvent.id).where(ErrorEvent.fingerprint == fp)):
                    return None
            new = {"message": message[:300], "trace": trace, "school_id": school_id, "last_seen": t,
                   "release": get_settings().release[:40] or None}
            q = insert(ErrorEvent).values(fingerprint=fp, source=source, kind=kind[:120], place=place[:200],
                                          count=1, first_seen=t, **new)
            db.execute(q.on_conflict_do_update(index_elements=["fingerprint"], set_={
                **new, "count": ErrorEvent.count + 1,
                # back after being marked fixed: alert again
                "alerted_at": case((ErrorEvent.resolved_at.is_not(None), null()), else_=ErrorEvent.alerted_at),
                "resolved_at": None}))
            db.commit()
        return fp[:8].upper()
    except Exception:  # the database may be what is broken
        log.exception("could not store an error")
        return None


def record(source: str, exc: BaseException, place: str, school_id: int | None = None) -> str | None:
    """Store an exception."""
    kind = type(exc).__name__
    text = str(exc)
    if isinstance(exc, DBAPIError) and exc.orig is not None:  # leave out the statement and its values
        kind, text = f"{kind} ({type(exc.orig).__name__})", str(exc.orig)
    trace, spot = _frames(exc)
    return store(source, kind, mask(text), place, trace, spot, school_id)


# ---------------------------------------------------------------- telling someone

def notify(text: str) -> bool:
    """Send a short note to ElimuBora's own people. Returns whether at least one way worked (or none is set)."""
    import httpx

    from . import messaging
    s = get_settings()
    ways = ok = 0
    if s.alert_webhook_url:
        ways += 1
        try:
            httpx.post(s.alert_webhook_url, json={"text": text}, timeout=10).raise_for_status()
            ok += 1
        except httpx.HTTPError as exc:
            log.error("alert webhook failed: %s", type(exc).__name__)  # the address itself is a secret
    for phone in s.alert_phones:
        ways += 1
        with SessionLocal() as db:
            m = messaging.send(db, None, phone, text[:300], kind="alert")
            ok += bool(m and m.status != "failed")
            db.commit()
    return ok > 0 or ways == 0


def send_alerts() -> int:
    """One message about every error that is new (or back) since the last one. Run by the worker."""
    with SessionLocal() as db:
        rows = db.scalars(select(ErrorEvent).where(ErrorEvent.alerted_at.is_(None), ErrorEvent.resolved_at.is_(None))
                          .order_by(ErrorEvent.id).with_for_update(skip_locked=True)).all()
        if not rows:
            return 0
        lines = [f"{e.fingerprint[:8].upper()} {e.source}: {e.kind} at {e.place}" for e in rows[:5]]
        more = f"\n…and {len(rows) - 5} more" if len(rows) > 5 else ""
        if not notify(f"ElimuBora: {len(rows)} new error{'s' if len(rows) > 1 else ''}\n" + "\n".join(lines) + more):
            return 0  # try again at the next round
        for e in rows:
            e.alerted_at = now()
        db.commit()
        return len(rows)


def tidy(db) -> None:
    """Forget errors not seen for a long time."""
    db.execute(delete(ErrorEvent).where(ErrorEvent.last_seen < now() - timedelta(days=get_settings().error_keep_days)))

