
from fastapi import APIRouter, Depends, Form, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..security import secret_matches
from ..db import get_db
from ..deps import ADMIN, STAFF, Ctx, require
from ..models import Guardian, Learner, LearnerGuardian, Message, Notice, Tenant
from ..services import balances, billing, jobs, messaging, push
from ..util import audit, kes, normalize_phone

router = APIRouter(prefix="/api/messages", tags=["messages"])


class BulkIn(BaseModel):
    body: str = Field(min_length=2, max_length=918)
    target: str = Field("all", pattern="^(all|grade|stream|learners)$")
    grade_id: int | None = None
    stream_id: int | None = None
    learner_ids: list[int] | None = None
    channel: str = Field("sms", pattern="^(sms|whatsapp)$")
    dry_run: bool = False


def _recipients(ctx: Ctx, body: BulkIn) -> list[tuple[int, Learner]]:
    q = select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.status == "active")
    if body.target == "grade":
        q = q.where(Learner.grade_id == body.grade_id)
    elif body.target == "stream":
        q = q.where(Learner.stream_id == body.stream_id)
    elif body.target == "learners":
        q = q.where(Learner.id.in_(body.learner_ids or []))
    return list(ctx.db.scalars(q))


@router.post("/bulk")
def bulk(body: BulkIn, ctx: Ctx = Depends(require(*ADMIN, "deputy", "bursar", "teacher"))):
    """Message the guardians of a class, a grade or the whole school. Placeholders: {learner} {adm}
    {balance} {school}. Each guardian phone gets one message per learner."""
    learners = _recipients(ctx, body)
    if not body.dry_run and (queued := jobs.maybe_queue(ctx, "messages.bulk", body, len(learners))):
        return queued
    bals = balances.balances_for(ctx.db, ctx.tenant_id, [l.id for l in learners]) if "{balance}" in body.body else {}
    count, cost = jobs.already_sent(ctx)
    preview = None
    for l in learners:
        text = messaging.render(body.body, learner=l.first_name, adm=l.admission_no, school=ctx.tenant.name,
                                balance=kes(bals.get(l.id, 0)))
        preview = preview or text
        for phone in messaging.guardian_phones(ctx.db, l.id, primary_only=True):
            if body.dry_run:
                count += 1
                cost += messaging.sms_cost(text) if body.channel == "sms" else 0
                continue
            m = jobs.send_once(ctx, phone, text, kind="notice", learner_id=l.id, channel=body.channel)
            if m:
                count += 1
                cost += m.cost_cents
    if not body.dry_run:
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "messages.bulk", "tenant", ctx.tenant_id, count=count,
              target=body.target)
        ctx.db.commit()
    return {"messages": count, "cost_cents": cost, "dry_run": body.dry_run, "preview": preview}


@router.get("")
def list_messages(kind: str | None = None, status: str | None = None, limit: int = 100, offset: int = 0,
                  ctx: Ctx = Depends(require(*STAFF))):
    q = select(Message).where(Message.tenant_id == ctx.tenant_id)
    if kind:
        q = q.where(Message.kind == kind)
    if status:
        q = q.where(Message.status == status)
    total = ctx.db.scalar(select(func.count()).select_from(q.subquery()))
    rows = ctx.db.scalars(q.order_by(Message.id.desc()).limit(min(limit, 500)).offset(offset)).all()
    spend = ctx.db.scalar(select(func.coalesce(func.sum(Message.cost_cents), 0)).where(
        Message.tenant_id == ctx.tenant_id))
    by_status = dict(ctx.db.execute(select(Message.status, func.count()).where(
        Message.tenant_id == ctx.tenant_id).group_by(Message.status)).all())
    return {"total": total, "spend_cents": int(spend or 0), "by_status": by_status,
            "items": [{"id": m.id, "channel": m.channel, "to": m.to_phone, "body": m.body, "kind": m.kind,
                       "status": m.status, "cost_cents": m.cost_cents, "error": m.error, "created_at": m.created_at}
                      for m in rows]}


def _from_gateway(token: str = Query("")) -> None:
    """Africa's Talking does not sign its callbacks, so their addresses carry a secret only it was given."""
    if not secret_matches(token, get_settings().inbound_sms_token):
        raise HTTPException(403, "Bad token")


@router.post("/delivery-report", dependencies=[Depends(_from_gateway)])
def delivery_report(ref: str = Form("", alias="id"), status: str = Form(""),
                    reason: str = Form("", alias="failureReason"), db: Session = Depends(get_db)):
    """Africa's Talking delivery-report callback."""
    m = db.scalar(select(Message).where(Message.provider_ref == ref)) if ref else None
    if m:
        st = status.lower()
        m.status = "delivered" if st == "success" else ("failed" if st in ("failed", "rejected") else m.status)
        m.error = reason[:300] or m.error
        db.commit()
    return {"ok": True}


class NoticeIn(BaseModel):
    title: str = Field(min_length=2)
    body: str = Field(min_length=2)
    grade_id: int | None = None
    also_sms: bool = False


@router.post("/notices")
def create_notice(body: NoticeIn, ctx: Ctx = Depends(require(*ADMIN, "deputy", "teacher"))):
    n = Notice(tenant_id=ctx.tenant_id, title=body.title, body=body.body, grade_id=body.grade_id,
               created_by=ctx.user.id)
    ctx.db.add(n)
    q = select(Learner.id).where(Learner.tenant_id == ctx.tenant_id, Learner.status == "active")
    if body.grade_id:
        q = q.where(Learner.grade_id == body.grade_id)
    push.to_guardians(ctx.db, ctx.db.scalars(q).all(), ctx.tenant.name, f"{body.title}. {body.body}"[:300], "notice",
                      {"screen": "notices"})
    sent, job = 0, None
    if body.also_sms:
        res = bulk(BulkIn(body=f"{ctx.tenant.name}: {body.title}. {body.body}"[:918],
                          target="grade" if body.grade_id else "all", grade_id=body.grade_id), ctx)
        sent, job = res.get("messages", 0), res.get("job")  # a big school's messages go out in the background
    ctx.db.commit()
    return {"id": n.id, "sms_sent": sent, "job": job}


@router.get("/notices")
def list_notices(ctx: Ctx = Depends(require(*STAFF))):
    return [{"id": n.id, "title": n.title, "body": n.body, "grade_id": n.grade_id, "created_at": n.created_at}
            for n in ctx.db.scalars(select(Notice).where(Notice.tenant_id == ctx.tenant_id)
                                    .order_by(Notice.created_at.desc()).limit(100))]


# ---------------------------------------------------------------- USSD balance check (Africa's Talking)

ussd_router = APIRouter(tags=["ussd"])


@ussd_router.post("/api/ussd", response_class=PlainTextResponse, dependencies=[Depends(_from_gateway)])
def ussd(phoneNumber: str = Form(...), text: str = Form(""), db: Session = Depends(get_db)):  # noqa: N803
    """Fee balance for parents on basic phones: dial the code, see every child's balance."""
    phone = normalize_phone(phoneNumber)
    rows = db.execute(select(Learner, Tenant).join(LearnerGuardian, LearnerGuardian.learner_id == Learner.id)
                      .join(Guardian, Guardian.id == LearnerGuardian.guardian_id)
                      .join(Tenant, Tenant.id == Learner.tenant_id)
                      .where(Guardian.phone == phone, Learner.status == "active")).all()
    if not rows:
        return "END This number is not registered with any school on ElimuBora."
    rows = [(l, t) for l, t in rows if billing.allows(t, "fees")]
    if not rows:
        return "END Your school does not offer fee enquiries on this service. Please contact the school."
    if text == "":
        return "CON ElimuBora\n1. Fee balance\n2. School paybill"
    lines = []
    for learner, tenant in rows:
        if text == "1":
            bal = balances.balance(db, learner.id)
            lines.append(f"{learner.first_name} ({learner.admission_no}): {kes(bal) if bal > 0 else 'Paid up'}")
        else:
            lines.append(f"{tenant.name}: Paybill {tenant.mpesa_shortcode or 'n/a'}, Acc {learner.admission_no}")
    return "END " + "\n".join(lines)
