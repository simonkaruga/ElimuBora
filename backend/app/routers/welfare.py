"""Welfare: discipline and merits, the sick bay, exeat (leave-out) passes checked at the gate, and the visitors' book.

Health records are sensitive personal data under the Data Protection Act, 2019: only the nurse (a "staff" login) and
the school's leaders open them, and a parent's SMS says that the child was seen and what happens next, not why.
"""
import secrets
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..deps import ADMIN, Ctx, require, require_duty
from ..models import ClinicVisit, ConductRecord, Exeat, Learner, Visitor
from ..services import messaging
from ..util import audit, now

router = APIRouter(prefix="/api/welfare", tags=["welfare"])
LEADERS = (*ADMIN, "deputy")
HEALTH = LEADERS  # and the nurse: a staff login with the "nurse" duty (deps.require_duty)
READ_CONDUCT = (*LEADERS, "teacher")  # discipline is not for the bursar, the gate or the kitchen
GATE = (*LEADERS, "staff", "teacher")
CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L


def _learner(ctx: Ctx, learner_id: int) -> Learner:
    return ctx.get(Learner, learner_id)


def _tell_parents(ctx: Ctx, l: Learner, text: str, kind: str) -> int:
    sent = 0
    for phone in messaging.guardian_phones(ctx.db, l.id, primary_only=True):
        if messaging.send(ctx.db, ctx.tenant_id, phone, f"{ctx.tenant.name}: {text}", kind=kind, learner_id=l.id):
            sent += 1
    return sent


# -------------------------------------------------------------------------------------------- conduct

class ConductIn(BaseModel):
    learner_id: int
    kind: str = Field("incident", pattern="^(incident|merit)$")
    happened_on: date | None = None
    category: str = Field(min_length=2, max_length=40)
    severity: str = Field("minor", pattern="^(minor|major|serious)$")
    points: int = Field(0, ge=-100, le=100)
    description: str = Field(min_length=3, max_length=4000)
    action: str | None = Field(None, max_length=40)
    action_until: date | None = None
    notify: bool = False


def conduct_out(ctx: Ctx, r: ConductRecord) -> dict:
    l = ctx.db.get(Learner, r.learner_id)
    return {"id": r.id, "learner_id": r.learner_id, "name": l.full_name, "admission_no": l.admission_no,
            "class": f"{l.grade.name if l.grade else ''} {l.stream.name if l.stream else ''}".strip(),
            "kind": r.kind, "happened_on": r.happened_on, "category": r.category, "severity": r.severity,
            "points": r.points, "description": r.description, "action": r.action, "action_until": r.action_until,
            "status": r.status, "parent_notified": r.parent_notified, "created_at": r.created_at}


@router.post("/conduct")
def add_conduct(body: ConductIn, ctx: Ctx = Depends(require(*LEADERS, "teacher"))):
    l = _learner(ctx, body.learner_id)
    if body.kind == "merit":
        body.severity, body.points, body.action, body.action_until = "minor", abs(body.points), None, None
    else:
        body.points = -abs(body.points)
        if body.action == "suspension" and ctx.role not in ADMIN:
            raise HTTPException(403, "Only the principal or director can suspend a learner")
    if body.action_until and body.action_until < (body.happened_on or date.today()):
        raise HTTPException(422, "The action cannot end before the day it happened")
    r = ConductRecord(tenant_id=ctx.tenant_id, recorded_by=ctx.user.id, **body.model_dump(exclude={"notify"}))
    r.happened_on = r.happened_on or date.today()
    r.status = "closed" if body.kind == "merit" else "open"
    ctx.db.add(r)
    ctx.db.flush()
    if body.notify:
        if body.kind == "merit":
            text = f"well done! {l.first_name} was commended for {body.category.lower()}: {body.description[:120]}"
        else:
            text = (f"{l.first_name} was involved in a {body.severity} {body.category.lower()} matter on "
                    f"{r.happened_on:%d %b}." + (f" Action: {body.action.replace('_', ' ')}"
                                                  + (f" until {body.action_until:%d %b}" if body.action_until else "")
                                                  + "." if body.action else "")
                    + " Please contact the school.")
        r.parent_notified = _tell_parents(ctx, l, text, "conduct") > 0
    audit(ctx.db, ctx.tenant_id, ctx.user.id, f"conduct.{body.kind}", "learner", l.id, category=body.category,
          taken=body.action)
    ctx.db.commit()
    return conduct_out(ctx, r)


@router.get("/conduct")
def list_conduct(learner_id: int | None = None, kind: str | None = None, status: str | None = None,
                 days: int = 90, ctx: Ctx = Depends(require(*READ_CONDUCT))):
    q = select(ConductRecord).where(ConductRecord.tenant_id == ctx.tenant_id)
    if learner_id:
        q = q.where(ConductRecord.learner_id == learner_id)
    else:
        q = q.where(ConductRecord.happened_on >= date.today() - timedelta(days=max(1, min(days, 3650))))
    if kind:
        q = q.where(ConductRecord.kind == kind)
    if status:
        q = q.where(ConductRecord.status == status)
    rows = ctx.db.scalars(q.order_by(ConductRecord.happened_on.desc(), ConductRecord.id.desc()).limit(500)).all()
    return [conduct_out(ctx, r) for r in rows]


@router.get("/conduct/summary")
def conduct_summary(days: int = 90, ctx: Ctx = Depends(require(*READ_CONDUCT))):
    """Who keeps coming up, and the categories this term: for the deputy's weekly meeting."""
    since = date.today() - timedelta(days=max(1, min(days, 3650)))
    base = select(ConductRecord).where(ConductRecord.tenant_id == ctx.tenant_id, ConductRecord.happened_on >= since)
    rows = ctx.db.scalars(base).all()
    by_learner: dict[int, dict] = {}
    cats: dict[str, int] = {}
    for r in rows:
        x = by_learner.setdefault(r.learner_id, {"incidents": 0, "merits": 0, "points": 0})
        x["incidents" if r.kind == "incident" else "merits"] += 1
        x["points"] += r.points
        if r.kind == "incident":
            cats[r.category] = cats.get(r.category, 0) + 1
    repeat = sorted(((lid, v) for lid, v in by_learner.items() if v["incidents"] >= 3), key=lambda t: t[1]["points"])
    names = {l.id: l for l in ctx.db.scalars(select(Learner).where(Learner.id.in_([lid for lid, _ in repeat])))}
    return {"incidents": sum(1 for r in rows if r.kind == "incident"), "merits": sum(1 for r in rows if r.kind == "merit"),
            "open": sum(1 for r in rows if r.status == "open"),
            "categories": sorted(({"category": k, "count": v} for k, v in cats.items()), key=lambda c: -c["count"]),
            "repeat": [{"learner_id": lid, "name": names[lid].full_name, "admission_no": names[lid].admission_no, **v}
                       for lid, v in repeat]}


@router.post("/conduct/{record_id}/close")
def close_conduct(record_id: int, ctx: Ctx = Depends(require(*LEADERS, "teacher"))):
    r = ctx.get(ConductRecord, record_id, lock=True)
    r.status = "closed"
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "conduct.closed", "conduct", r.id)
    ctx.db.commit()
    return conduct_out(ctx, r)


# ------------------------------------------------------------------------------------------- sick bay

class VisitIn(BaseModel):
    learner_id: int
    complaint: str = Field(min_length=2, max_length=300)
    temperature: float | None = Field(None, ge=30, le=45)
    treatment: str | None = Field(None, max_length=4000)
    medication: str | None = Field(None, max_length=300)
    outcome: str = Field("back_to_class", pattern="^(back_to_class|rest|sent_home|referred)$")
    notify: bool = True


OUTCOME_TEXT = {"back_to_class": "was seen at the sick bay and has gone back to class",
                "rest": "was seen at the sick bay and is resting under the nurse's care",
                "sent_home": "was seen at the sick bay and needs to go home. Please arrange to collect them",
                "referred": "was seen at the sick bay and has been referred to hospital. Please call the school now"}


def visit_out(ctx: Ctx, v: ClinicVisit) -> dict:
    l = ctx.db.get(Learner, v.learner_id)
    return {"id": v.id, "learner_id": v.learner_id, "name": l.full_name, "admission_no": l.admission_no,
            "medical_notes": l.medical_notes, "seen_at": v.seen_at, "complaint": v.complaint,
            "temperature": v.temperature, "treatment": v.treatment, "medication": v.medication,
            "outcome": v.outcome, "parent_notified": v.parent_notified}


@router.post("/clinic")
def add_visit(body: VisitIn, ctx: Ctx = Depends(require_duty(HEALTH, "nurse"))):
    l = _learner(ctx, body.learner_id)
    v = ClinicVisit(tenant_id=ctx.tenant_id, seen_by=ctx.user.id, **body.model_dump(exclude={"notify"}))
    ctx.db.add(v)
    ctx.db.flush()
    # always tell the parent when the child must leave or go to hospital
    if body.notify or body.outcome in ("sent_home", "referred"):
        v.parent_notified = _tell_parents(ctx, l, f"{l.first_name} {OUTCOME_TEXT[body.outcome]}.", "clinic") > 0
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "clinic.visit", "learner", l.id, outcome=body.outcome)
    ctx.db.commit()
    return visit_out(ctx, v)


@router.get("/clinic")
def list_visits(learner_id: int | None = None, days: int = 30, ctx: Ctx = Depends(require_duty(HEALTH, "nurse"))):
    q = select(ClinicVisit).where(ClinicVisit.tenant_id == ctx.tenant_id)
    if learner_id:
        q = q.where(ClinicVisit.learner_id == learner_id)
    else:
        q = q.where(ClinicVisit.seen_at >= now() - timedelta(days=max(1, min(days, 3650))))
    rows = ctx.db.scalars(q.order_by(ClinicVisit.seen_at.desc()).limit(500)).all()
    # several learners with the same complaint in two days may be an outbreak
    recent = ctx.db.execute(select(func.lower(ClinicVisit.complaint), func.count(func.distinct(ClinicVisit.learner_id)))
                            .where(ClinicVisit.tenant_id == ctx.tenant_id, ClinicVisit.seen_at >= now() - timedelta(days=2))
                            .group_by(func.lower(ClinicVisit.complaint))).all()
    return {"visits": [visit_out(ctx, v) for v in rows],
            "clusters": [{"complaint": c, "learners": n} for c, n in recent if n >= 5]}


# ---------------------------------------------------------------------------------------------- exeat

class ExeatIn(BaseModel):
    learner_id: int
    reason: str = Field(min_length=3, max_length=300)
    leaves_at: datetime
    due_back_at: datetime
    collected_by: str | None = Field(None, max_length=200)
    collector_phone: str | None = Field(None, max_length=20)
    collector_id_no: str | None = Field(None, max_length=30)


def exeat_out(ctx: Ctx, e: Exeat) -> dict:
    l = ctx.db.get(Learner, e.learner_id)
    late = e.status == "out" and e.due_back_at < now()
    return {"id": e.id, "code": e.code, "learner_id": e.learner_id, "name": l.full_name,
            "admission_no": l.admission_no, "class": f"{l.grade.name if l.grade else ''} {l.stream.name if l.stream else ''}".strip(),
            "reason": e.reason, "leaves_at": e.leaves_at, "due_back_at": e.due_back_at, "collected_by": e.collected_by,
            "collector_phone": e.collector_phone, "collector_id_no": e.collector_id_no, "status": e.status,
            "out_at": e.out_at, "returned_at": e.returned_at, "late": late}


@router.post("/exeats")
def add_exeat(body: ExeatIn, ctx: Ctx = Depends(require(*LEADERS, "teacher"))):
    l = _learner(ctx, body.learner_id)
    if body.due_back_at <= body.leaves_at:
        raise HTTPException(422, "The return time must be after the leaving time")
    if ctx.db.scalar(select(Exeat.id).where(Exeat.learner_id == l.id, Exeat.status.in_(("approved", "out")))):
        raise HTTPException(409, f"{l.first_name} already has an open exeat")
    while True:
        code = "".join(secrets.choice(CODE_CHARS) for _ in range(6))
        if not ctx.db.scalar(select(Exeat.id).where(Exeat.tenant_id == ctx.tenant_id, Exeat.code == code)):
            break
    e = Exeat(tenant_id=ctx.tenant_id, code=code, approved_by=ctx.user.id, **body.model_dump())
    ctx.db.add(e)
    ctx.db.flush()
    _tell_parents(ctx, l, f"{l.first_name} has permission to leave school on {e.leaves_at:%d %b %H:%M} "
                          f"({e.reason}), back by {e.due_back_at:%d %b %H:%M}. Gate pass {code}.", "exeat")
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "exeat.approved", "learner", l.id, code=code)
    ctx.db.commit()
    return exeat_out(ctx, e)


@router.get("/exeats")
def list_exeats(status: str | None = None, ctx: Ctx = Depends(require(*GATE))):
    q = select(Exeat).where(Exeat.tenant_id == ctx.tenant_id)
    if status == "active":
        q = q.where(Exeat.status.in_(("approved", "out")))
    elif status:
        q = q.where(Exeat.status == status)
    return [exeat_out(ctx, e) for e in ctx.db.scalars(q.order_by(Exeat.leaves_at.desc()).limit(300))]


@router.get("/gate/{code}")
def gate_check(code: str, ctx: Ctx = Depends(require(*GATE))):
    """The guard types the code from the parent's SMS or the printed pass."""
    e = ctx.db.scalar(select(Exeat).where(Exeat.tenant_id == ctx.tenant_id, Exeat.code == code.strip().upper()))
    if e is None:
        raise HTTPException(404, "No exeat with that code. Do not let the learner out.")
    return exeat_out(ctx, e)


class GateIn(BaseModel):
    action: str = Field(pattern="^(out|returned|cancelled)$")


@router.post("/exeats/{exeat_id}/gate")
def gate_mark(exeat_id: int, body: GateIn, ctx: Ctx = Depends(require(*GATE))):
    e = ctx.get(Exeat, exeat_id, lock=True)
    allowed = {"out": ("approved",), "returned": ("out",), "cancelled": ("approved",)}[body.action]
    if e.status not in allowed:
        raise HTTPException(409, f"This exeat is {e.status}")
    if body.action == "out" and now() < e.leaves_at - timedelta(hours=2):
        raise HTTPException(409, f"This pass is for {e.leaves_at:%d %b %H:%M}, not now")
    l = ctx.db.get(Learner, e.learner_id)
    e.status = body.action
    if body.action == "out":
        e.out_at = now()
        _tell_parents(ctx, l, f"{l.first_name} left school at {e.out_at:%H:%M}"
                              + (f" with {e.collected_by}" if e.collected_by else "") + ".", "exeat")
    elif body.action == "returned":
        e.returned_at = now()
        _tell_parents(ctx, l, f"{l.first_name} is back in school ({e.returned_at:%d %b %H:%M}).", "exeat")
    audit(ctx.db, ctx.tenant_id, ctx.user.id, f"exeat.{body.action}", "learner", l.id, code=e.code)
    ctx.db.commit()
    return exeat_out(ctx, e)


# -------------------------------------------------------------------------------------------- visitors

class VisitorIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    phone: str | None = Field(None, max_length=20)
    id_no: str | None = Field(None, max_length=30)
    purpose: str = Field(min_length=2, max_length=300)
    to_see: str | None = Field(None, max_length=200)
    learner_id: int | None = None
    vehicle_reg: str | None = Field(None, max_length=20)


def visitor_out(v: Visitor) -> dict:
    return {"id": v.id, "name": v.name, "phone": v.phone, "id_no": v.id_no, "purpose": v.purpose,
            "to_see": v.to_see, "learner_id": v.learner_id, "vehicle_reg": v.vehicle_reg, "in_at": v.in_at,
            "out_at": v.out_at}


@router.post("/visitors")
def sign_in_visitor(body: VisitorIn, ctx: Ctx = Depends(require(*GATE))):
    if body.learner_id:
        _learner(ctx, body.learner_id)
    v = Visitor(tenant_id=ctx.tenant_id, signed_in_by=ctx.user.id, **body.model_dump())
    v.vehicle_reg = (v.vehicle_reg or "").replace(" ", "").upper() or None
    ctx.db.add(v)
    ctx.db.commit()
    return visitor_out(v)


@router.get("/visitors")
def list_visitors(day: date | None = None, inside: bool = False, ctx: Ctx = Depends(require(*GATE))):
    q = select(Visitor).where(Visitor.tenant_id == ctx.tenant_id)
    if inside:
        q = q.where(Visitor.out_at.is_(None))
    else:
        d = day or date.today()
        q = q.where(func.date(Visitor.in_at) == d)
    return [visitor_out(v) for v in ctx.db.scalars(q.order_by(Visitor.in_at.desc()).limit(500))]


@router.post("/visitors/{visitor_id}/out")
def sign_out_visitor(visitor_id: int, ctx: Ctx = Depends(require(*GATE))):
    v = ctx.get(Visitor, visitor_id, lock=True)
    if v.out_at is None:
        v.out_at = now()
        ctx.db.commit()
    return visitor_out(v)
