"""How the service itself is doing: the worker's sign of life, backups, configuration and file space."""
import logging
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..config import get_settings, problems
from ..models import (AuthThrottle, BackupRun, ErrorEvent, Job, LearnerPhoto, LmsFile, OtpCode, PushMessage,
                      SystemStatus, Tenant)
from ..util import now
from . import billing, errors

log = logging.getLogger(__name__)
WORKER_LATE = timedelta(minutes=15)  # one big job can keep it busy for minutes


def put(db: Session, key: str, data: dict | None = None) -> None:
    q = insert(SystemStatus).values(key=key, at=now(), data=data or {})
    db.execute(q.on_conflict_do_update(index_elements=["key"], set_={"at": q.excluded.at, "data": q.excluded.data}))


def worker(db: Session) -> dict:
    row = db.get(SystemStatus, "worker")
    state = "never" if row is None else "late" if row.at < now() - WORKER_LATE else "ok"
    waiting, oldest = db.execute(select(func.count(), func.min(Job.run_after))
                                 .where(Job.status == "queued", Job.run_after <= now())).one()
    failed = db.scalar(select(func.count()).select_from(Job).where(Job.status == "failed",
                                                                   Job.finished_at > now() - timedelta(days=7)))
    return {"state": state, "seen_at": row.at if row else None, "jobs_waiting": waiting, "oldest_waiting": oldest,
            "jobs_failed_7d": failed}


def backups(db: Session) -> dict:
    s = get_settings()
    last_ok = db.scalar(select(BackupRun).where(BackupRun.status == "ok").order_by(BackupRun.id.desc()).limit(1))
    last = db.scalar(select(BackupRun).order_by(BackupRun.id.desc()).limit(1))
    if not s.expect_backups and last is None:
        state = "off"
    elif last_ok is None or last_ok.finished_at < now() - timedelta(hours=s.backup_max_age_hours):
        state = "late"
    elif last.status == "failed":
        state = "failed"
    else:
        state = "ok"
    recent = db.scalars(select(BackupRun).order_by(BackupRun.id.desc()).limit(10)).all()
    return {"state": state, "last_ok_at": last_ok.finished_at if last_ok else None,
            "recent": [{"id": b.id, "started_at": b.started_at, "finished_at": b.finished_at, "status": b.status,
                        "filename": b.filename, "size_bytes": b.size_bytes, "rows": b.rows, "verified": b.verified,
                        "offsite": b.offsite, "error": b.error} for b in recent]}


def archiving(db: Session) -> dict:
    """Whether every change is reaching the WAL archive that restores to any minute need. "failing": the last
    attempt failed (a full disk, a permissions problem); restores then reach only as far as the last success."""
    from sqlalchemy import text
    mode = db.scalar(text("SELECT current_setting('archive_mode')"))
    if mode == "off":
        return {"state": "off"}
    count, last_ok, last_fail = db.execute(text(
        "SELECT archived_count, last_archived_time, last_failed_time FROM pg_stat_archiver")).one()
    failing = last_fail is not None and (last_ok is None or last_fail > last_ok) \
        and last_fail > now() - timedelta(hours=1)
    return {"state": "failing" if failing else "ok", "archived": count, "last_archived_at": last_ok,
            "last_failed_at": last_fail}


def overview(db: Session, rls: str) -> dict:
    s = get_settings()
    stop, warn = problems(s, rls)
    used = dict(db.execute(select(LmsFile.tenant_id, func.sum(LmsFile.size)).group_by(LmsFile.tenant_id)).all())
    schools = []
    for t in db.scalars(select(Tenant).where(Tenant.id.in_(list(used) or [0]))):
        limit = billing.storage_limit(t)
        schools.append({"id": t.id, "name": t.name, "used_bytes": int(used[t.id]), "limit_bytes": limit,
                        "custom": t.storage_limit_mb is not None,
                        "pct": round(100 * int(used[t.id]) / limit) if limit else 100})
    return {"release": s.release or None, "debug": s.debug, "row_level_security": rls,
            "must_fix": stop, "warnings": warn, "worker": worker(db), "backups": backups(db),
            "archiving": archiving(db),
            "errors_open": db.scalar(select(func.count()).select_from(ErrorEvent).where(ErrorEvent.resolved_at.is_(None))),
            "database_bytes": db.scalar(select(func.pg_database_size(func.current_database()))),
            "storage": sorted(schools, key=lambda x: -x["pct"])[:50]}


def watch(db: Session) -> None:
    """Run by the worker: tell ElimuBora's people when backups stop, once a day until they work again."""
    if not get_settings().expect_backups:
        return
    b = backups(db)
    seen = db.get(SystemStatus, "backup_alert")
    if b["state"] in ("late", "failed"):
        started = db.get(SystemStatus, "watch_started")
        if started is None:  # a new installation gets a day to make its first backup
            put(db, "watch_started")
            db.commit()
            return
        if b["last_ok_at"] is None and b["state"] == "late" and started.at > now() - timedelta(days=1) \
                and not any(r["status"] == "failed" for r in b["recent"]):
            return
        if seen is None or seen.at < now() - timedelta(days=1):
            last = f"The last good one was {b['last_ok_at']:%d %b %H:%M} UTC." if b["last_ok_at"] else "There has never been a good one."
            if errors.notify(f"ElimuBora: backups need attention ({b['state']}). {last}"):
                put(db, "backup_alert")
                db.commit()
    elif seen is not None:
        db.delete(seen)
        db.commit()


def tidy(db: Session) -> None:
    """Daily: drop what is no longer needed."""
    old = now() - timedelta(days=30)
    db.execute(delete(OtpCode).where(OtpCode.created_at < old))
    db.execute(delete(AuthThrottle).where(AuthThrottle.window_start < old))
    db.execute(delete(PushMessage).where(PushMessage.created_at < old))
    errors.tidy(db)
    db.commit()
    sweep_storage(db)


def sweep_storage(db: Session) -> int:
    """With files in a bucket: delete objects no row points to any more (homework deleted, a photo replaced, an
    upload whose transaction failed). Only objects older than a day, so an upload in progress is never touched."""
    from . import storage
    if not storage.enabled():
        return 0
    try:
        found = storage.keys("t")
    except storage.StorageError as exc:
        log.warning("storage sweep: %s", exc)
        return 0
    used = set(db.scalars(select(LmsFile.storage_key).where(LmsFile.storage_key.is_not(None)))) | \
        set(db.scalars(select(LearnerPhoto.storage_key).where(LearnerPhoto.storage_key.is_not(None))))
    cutoff, n = now() - timedelta(days=1), 0
    for key, written in found:
        if key not in used and written < cutoff:
            try:
                storage.delete(key)
                n += 1
            except storage.StorageError:
                pass
    if n:
        log.info("storage sweep: %s unused file(s) deleted", n)
    return n
