from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import case, func, select

from ..deps import STAFF, Ctx, require
from ..models import AttendanceRecord, AuditLog, Grade, Learner, Message, Payment, Tenant, Term, User
from ..services import balances
from .academics import completion
from .attendance import summary
from .compliance import capitation

router = APIRouter(prefix="/api", tags=["dashboard"])
MONEY = ("director", "principal", "bursar", "deputy")  # who sees the school's collections and arrears


@router.get("/dashboard")
def dashboard(ctx: Ctx = Depends(require(*STAFF))):
    """The principal's morning screen."""
    db, t = ctx.db, ctx.tenant_id
    today = date.today()
    start_today = datetime.combine(today, time.min, timezone.utc)
    term = db.scalar(select(Term).where(Term.tenant_id == t, Term.is_current))
    term_start = datetime.combine(term.start_date if term else today.replace(day=1), time.min, timezone.utc)

    def collected(since):
        return int(db.scalar(select(func.coalesce(func.sum(Payment.amount_cents), 0)).where(
            Payment.tenant_id == t, Payment.status == "matched", Payment.received_at >= since)) or 0)

    active = db.scalar(select(func.count()).where(Learner.tenant_id == t, Learner.status == "active")) or 0
    out = {"school": ctx.tenant.name, "term": f"{term.name} {term.academic_year.year}" if term else None,
           "term_id": term.id if term else None, "learners": active, "money": ctx.role in MONEY}
    att = summary(today, ctx)
    out["attendance"] = {"rate": att["rate"], "streams_done": att["streams_done"],
                         "streams_total": att["streams_total"]}
    if term:
        out["assessment_completion"] = completion(term.id, ctx)["percent"]
    att_since = today - timedelta(days=27)
    out["attendance_trend"] = [
        {"day": d, "rate": round(100 * int(p) / int(n)) if n else None, "marked": int(n)}
        for d, n, p in db.execute(
            select(AttendanceRecord.day, func.count(),
                   func.sum(case((AttendanceRecord.status.in_(("present", "late")), 1), else_=0)))
            .where(AttendanceRecord.tenant_id == t, AttendanceRecord.day >= att_since)
            .group_by(AttendanceRecord.day).order_by(AttendanceRecord.day))]
    out["collections_trend"] = []
    if ctx.role not in MONEY:  # teachers, the gate and the kitchen do not see the school's money
        return out

    bals = balances.balances_for(db, t)
    out |= {
        "collected_today_cents": collected(start_today), "collected_term_cents": collected(term_start),
        "outstanding_cents": sum(v for v in bals.values() if v > 0),
        "learners_owing": sum(1 for v in bals.values() if v > 0),
        "unmatched_count": db.scalar(select(func.count()).where(Payment.tenant_id == t,
                                                                Payment.status == "unmatched")) or 0,
        "sms_spend_term_cents": int(db.scalar(select(func.coalesce(func.sum(Message.cost_cents), 0)).where(
            Message.tenant_id == t, Message.created_at >= term_start)) or 0),
    }
    if term:
        cap = capitation(term.id, ctx)
        out["capitation"] = {"expected_cents": cap["expected_cents"], "received_cents": cap["received_cents"],
                             "shortfall_cents": cap["shortfall_cents"]}
    # the charts: days are Nairobi days
    day_of = func.date(func.timezone("Africa/Nairobi", Payment.received_at))
    since = today - timedelta(days=29)
    paid = dict(db.execute(select(day_of, func.sum(Payment.amount_cents)).where(
        Payment.tenant_id == t, Payment.status == "matched", day_of >= since).group_by(day_of)).all())
    out["collections_trend"] = [{"day": d, "amount_cents": int(paid.get(d, 0))}
                                for d in (since + timedelta(days=i) for i in range(30))]
    out["by_method"] = [{"method": m, "amount_cents": int(a), "count": n} for m, a, n in db.execute(
        select(Payment.method, func.sum(Payment.amount_cents), func.count()).where(
            Payment.tenant_id == t, Payment.status == "matched", Payment.received_at >= term_start)
        .group_by(Payment.method).order_by(func.sum(Payment.amount_cents).desc()))]
    grade_of = dict(db.execute(select(Learner.id, Grade.name).join(Grade, Grade.id == Learner.grade_id).where(
        Learner.tenant_id == t, Learner.status == "active")).all())
    owing: dict[str, list[int]] = {}
    for lid, bal in bals.items():
        if bal > 0 and lid in grade_of:
            o = owing.setdefault(grade_of[lid], [0, 0])
            o[0], o[1] = o[0] + bal, o[1] + 1
    out["owing_by_grade"] = sorted(({"grade": g, "amount_cents": a, "learners": n} for g, (a, n) in owing.items()),
                                   key=lambda x: -x["amount_cents"])
    return out


@router.get("/group")
def group_view(ctx: Ctx = Depends(require("director"))):
    """All schools this director runs, on one screen."""
    ids = [m.tenant_id for m in ctx.user.memberships if m.role == "director" and m.is_active]
    out = []
    for tenant in ctx.db.scalars(select(Tenant).where(Tenant.id.in_(ids))):
        bals = balances.balances_for(ctx.db, tenant.id)
        term = ctx.db.scalar(select(Term).where(Term.tenant_id == tenant.id, Term.is_current))
        since = datetime.combine(term.start_date if term else date.today().replace(day=1), time.min, timezone.utc)
        out.append({"tenant_id": tenant.id, "school": tenant.name,
                    "learners": ctx.db.scalar(select(func.count()).where(Learner.tenant_id == tenant.id,
                                                                         Learner.status == "active")),
                    "collected_term_cents": int(ctx.db.scalar(select(func.coalesce(func.sum(Payment.amount_cents), 0))
                                                              .where(Payment.tenant_id == tenant.id,
                                                                     Payment.status == "matched",
                                                                     Payment.received_at >= since)) or 0),
                    "outstanding_cents": sum(v for v in bals.values() if v > 0)})
    return out


@router.get("/audit")
def audit_log(entity: str | None = None, entity_id: int | None = None, limit: int = 100, offset: int = 0,
              ctx: Ctx = Depends(require("director", "principal", "bursar"))):
    q = select(AuditLog, User).outerjoin(User, User.id == AuditLog.user_id).where(AuditLog.tenant_id == ctx.tenant_id)
    if entity:
        q = q.where(AuditLog.entity == entity)
    if entity_id:
        q = q.where(AuditLog.entity_id == entity_id)
    rows = ctx.db.execute(q.order_by(AuditLog.id.desc()).limit(min(limit, 500)).offset(offset)).all()
    return [{"id": a.id, "at": a.at, "user": u.full_name if u else "System", "action": a.action,
             "entity": a.entity, "entity_id": a.entity_id, "data": a.data} for a, u in rows]



