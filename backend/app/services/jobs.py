"""Background jobs on Postgres (no Redis needed): rows in `jobs`, claimed with FOR UPDATE SKIP LOCKED.

Bulk endpoints (term invoicing, fee reminders, bulk SMS, report cards) run inline for small schools and are
queued above ELIMU_INLINE_JOB_LIMIT learners. The worker (`python -m app.worker`) runs the very same endpoint
function, scoped to the school, as the person who asked; so a job does exactly what the request would have.
"""
import logging
from datetime import timedelta

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select, update

from ..config import get_settings
from ..db import SessionLocal, set_tenant
from ..models import Job, Membership, Message, User
from ..util import jsonable, now

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
STALE_AFTER = timedelta(minutes=30)  # a "running" job silent for this long lost its worker


def _registry() -> dict:
    from ..routers import academics, finance, messages, timetable
    return {
        "invoices.generate": (finance.generate_invoices, finance.GenerateIn, "Term invoices"),
        "reminders.send": (finance.send_reminders, finance.ReminderIn, "Fee reminders"),
        "messages.bulk": (messages.bulk, messages.BulkIn, "Bulk message"),
        "report_cards.generate": (academics.generate_report_cards, academics.GenerateIn, "Report cards"),
        "timetable.generate": (timetable.generate, timetable.GenerateIn, "The timetable"),
    }


def maybe_queue(ctx, kind: str, body: BaseModel, size: int) -> dict | None:
    """Queue the work when it is big; return None to run it now. Never queues inside the worker itself."""
    if ctx.background or size <= get_settings().inline_job_limit:
        return None
    job = Job(tenant_id=ctx.tenant_id, kind=kind, created_by=ctx.user.id,
              payload={"body": body.model_dump(mode="json"), "membership_id": ctx.membership.id, "size": size})
    ctx.db.add(job)
    ctx.db.commit()
    return {"queued": True, "job": job_out(job)}


def already_sent(ctx) -> tuple[int, int]:
    """(messages, cost) this job sent before it was interrupted; (0, 0) for a request or a first run."""
    if ctx.job_id is None:
        return 0, 0
    n, cost = ctx.db.execute(select(func.count(), func.coalesce(func.sum(Message.cost_cents), 0)).where(
        Message.tenant_id == ctx.tenant_id, Message.job_id == ctx.job_id)).one()
    return n, int(cost)


def send_once(ctx, phone: str, text: str, *, kind: str, learner_id: int, channel: str = "sms") -> Message | None:
    """Send one message of a bulk run. In a job each is saved as it goes out, so a job that is cut off and started
    again carries on with the people it has not reached. Returns None for someone already reached."""
    from . import messaging
    if ctx.job_id is None:
        return messaging.send(ctx.db, ctx.tenant_id, phone, text, kind=kind, learner_id=learner_id, channel=channel)
    if ctx.db.scalar(select(Message.id).where(Message.tenant_id == ctx.tenant_id, Message.job_id == ctx.job_id,
                                              Message.learner_id == learner_id,
                                              Message.to_phone == messaging.normalize_phone(phone)).limit(1)):
        return None
    m = messaging.send(ctx.db, ctx.tenant_id, phone, text, kind=kind, learner_id=learner_id, channel=channel)
    if m:
        m.job_id = ctx.job_id
    ctx.db.execute(update(Job).where(Job.id == ctx.job_id).values(beat_at=now()))
    ctx.db.commit()
    return m


def job_out(j: Job) -> dict:
    label = _registry().get(j.kind, (None, None, j.kind))[2]
    return {"id": j.id, "kind": j.kind, "label": label, "status": j.status, "size": (j.payload or {}).get("size"),
            "attempts": j.attempts, "result": j.result, "error": j.error, "created_at": j.created_at,
            "started_at": j.started_at, "finished_at": j.finished_at}


def _claim() -> int | None:
    with SessionLocal() as db:
        db.execute(update(Job).where(Job.status == "running", func.coalesce(Job.beat_at, Job.started_at) < now() - STALE_AFTER)
                   .values(status="queued"))
        j = db.scalar(select(Job).where(Job.status == "queued", Job.run_after <= now())
                      .order_by(Job.id).limit(1).with_for_update(skip_locked=True))
        if j is None:
            db.commit()
            return None
        j.status, j.started_at, j.attempts = "running", now(), j.attempts + 1
        j.beat_at = None
        db.commit()
        return j.id


def _execute(job_id: int) -> None:
    from ..deps import Ctx
    with SessionLocal() as db:
        j = db.get(Job, job_id)
        tenant_id, kind, payload = j.tenant_id, j.kind, dict(j.payload or {})
    fn, model, _label = _registry()[kind]
    with SessionLocal() as db:
        set_tenant(db, tenant_id)  # row-level security applies to the job like to the request
        m = db.get(Membership, payload.get("membership_id"))
        if m is None or not m.is_active or m.tenant_id != tenant_id:
            raise HTTPException(403, "The person who started this job no longer has access")
        ctx = Ctx(db=db, user=db.get(User, m.user_id), membership=m, tenant=m.tenant, amr="pwd", background=True,
                  job_id=job_id)
        result = fn(model(**payload["body"]), ctx)
        db.commit()
    with SessionLocal() as db:
        j = db.get(Job, job_id)
        j.status, j.result, j.error, j.finished_at = "done", jsonable(result), None, now()
        db.commit()


def run_one() -> bool:
    """Run the next job, if any. Returns whether one ran."""
    job_id = _claim()
    if job_id is None:
        return False
    try:
        _execute(job_id)
    except Exception as exc:  # record and maybe retry; a bad job must not stop the worker
        final = isinstance(exc, HTTPException)  # the request itself was refused: retrying will not help
        msg = exc.detail if isinstance(exc, HTTPException) else f"{type(exc).__name__}: {exc}"
        log.exception("job %s failed", job_id) if not final else log.warning("job %s refused: %s", job_id, msg)
        if not final:
            from . import errors
            errors.record("worker", exc, "job")
        with SessionLocal() as db:
            j = db.get(Job, job_id)
            j.error = str(msg)[:2000]
            if final or j.attempts >= MAX_ATTEMPTS:
                j.status, j.finished_at = "failed", now()
            else:
                j.status, j.run_after = "queued", now() + timedelta(minutes=2 ** j.attempts)
            db.commit()
    return True


def run_pending(limit: int = 100) -> int:
    n = 0
    while n < limit and run_one():
        n += 1
    return n
