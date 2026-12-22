from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from ..config import get_settings
from ..deps import ADMIN, DUTIES, FINANCE, STAFF, Ctx, require
from ..models import (AcademicYear, Competency, FeeItem, FeeStructure, Grade, GradingScheme, Learner, Membership,
                      RubricLevel, RubricScheme, Stream, Strand, SubStrand, Subject, Term, User, VoteHead)
from ..security import hash_password
from ..services import ai, ledger
from ..util import audit, normalize_phone

router = APIRouter(prefix="/api/setup", tags=["setup"])


def _commit(ctx: Ctx, conflict_msg: str = "That already exists"):
    try:
        ctx.db.commit()
    except IntegrityError:
        ctx.db.rollback()
        raise HTTPException(409, conflict_msg)


# ------------------------------------------------------------------ school profile

class SchoolIn(BaseModel):
    name: str | None = None
    county: str | None = None
    uic: str | None = None
    mpesa_shortcode: str | None = None
    sms_sender_id: str | None = None
    phone: str | None = None
    email: str | None = None
    address: str | None = None
    settings: dict | None = None


def _school(t) -> dict:
    return {"id": t.id, "name": t.name, "slug": t.slug, "kind": t.kind, "county": t.county, "uic": t.uic,
            "mpesa_shortcode": t.mpesa_shortcode, "sms_sender_id": t.sms_sender_id, "phone": t.phone,
            "email": t.email, "address": t.address, "plan": t.plan, "settings": t.settings or {}}


@router.get("/school")
def get_school(ctx: Ctx = Depends(require(*STAFF))):
    return _school(ctx.tenant)


@router.get("/ai")
def ai_status(ctx: Ctx = Depends(require(*STAFF))):
    """Whether Claude helps with questions, comments, quiz drafts and the parent assistant, and today's use."""
    return ai.status(ctx.db, ctx.tenant)


# What this form may change. Everything else in settings has its own rules and its own page: closing the books,
# two-step sign-in, suspension by ElimuBora.
OPEN_SETTINGS = {"reminder_template": str, "absence_template": str, "library_fine_cents_per_day": int,
                 "library_max_loans": int, "wallet_daily_limit_cents": int, "bus_texts": bool,
                 "ai_off": bool, "kra_pin": str}


@router.patch("/school")
def update_school(body: SchoolIn, ctx: Ctx = Depends(require(*ADMIN))):
    data = body.model_dump(exclude_unset=True)
    if "settings" in data:
        given = {k: v for k, v in (data.pop("settings") or {}).items() if k in OPEN_SETTINGS}
        if bad := [k for k, v in given.items() if v is not None and type(v) is not OPEN_SETTINGS[k]]:
            raise HTTPException(422, f"Wrong kind of value for {', '.join(bad)}")
        ctx.tenant.settings = {**(ctx.tenant.settings or {}), **given}
        data["changed_settings"] = sorted(given)
    if data.get("mpesa_shortcode") and data["mpesa_shortcode"].strip() == get_settings().platform_paybill:
        raise HTTPException(422, "That is ElimuBora's own paybill. Enter the school's paybill.")
    for k, v in data.items():
        if k != "changed_settings":
            setattr(ctx.tenant, k, v or None)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.updated", "tenant", ctx.tenant_id, **data)
    _commit(ctx, "That paybill is already registered to another school")
    return _school(ctx.tenant)


# ------------------------------------------------------------------ calendar

def _term(t: Term) -> dict:
    return {"id": t.id, "name": t.name, "number": t.number, "year": t.academic_year.year,
            "start_date": t.start_date, "end_date": t.end_date, "is_current": t.is_current,
            "label": f"{t.name} {t.academic_year.year}"}


@router.get("/terms")
def list_terms(ctx: Ctx = Depends(require(*STAFF))):
    terms = ctx.db.scalars(select(Term).join(AcademicYear).where(Term.tenant_id == ctx.tenant_id)
                           .order_by(AcademicYear.year.desc(), Term.number)).all()
    return [_term(t) for t in terms]


class TermIn(BaseModel):
    year: int
    number: int = Field(ge=1, le=4)
    start_date: date
    end_date: date
    is_current: bool = False


@router.post("/terms")
def create_term(body: TermIn, ctx: Ctx = Depends(require(*ADMIN))):
    if body.end_date <= body.start_date:
        raise HTTPException(422, "Term must end after it starts")
    ay = ctx.db.scalar(select(AcademicYear).where(AcademicYear.tenant_id == ctx.tenant_id,
                                                  AcademicYear.year == body.year))
    if ay is None:
        ay = AcademicYear(tenant_id=ctx.tenant_id, year=body.year)
        ctx.db.add(ay)
        ctx.db.flush()
    t = Term(tenant_id=ctx.tenant_id, academic_year_id=ay.id, number=body.number, name=f"Term {body.number}",
             start_date=body.start_date, end_date=body.end_date)
    ctx.db.add(t)
    ctx.db.flush()
    if body.is_current:
        _make_current(ctx, t)
    _commit(ctx, "That term already exists")
    return _term(t)


def _make_current(ctx: Ctx, term: Term):
    for t in ctx.db.scalars(select(Term).where(Term.tenant_id == ctx.tenant_id)):
        t.is_current = t.id == term.id
    for y in ctx.db.scalars(select(AcademicYear).where(AcademicYear.tenant_id == ctx.tenant_id)):
        y.is_current = y.id == term.academic_year_id


@router.post("/terms/{term_id}/current")
def set_current_term(term_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    term = ctx.get(Term, term_id)
    _make_current(ctx, term)
    ctx.db.commit()
    return _term(term)


def current_term(ctx: Ctx) -> Term:
    t = ctx.db.scalar(select(Term).where(Term.tenant_id == ctx.tenant_id, Term.is_current))
    if t is None:
        raise HTTPException(400, "Set the current term under School setup first")
    return t


# ------------------------------------------------------------------ grades and streams

@router.get("/grades")
def list_grades(ctx: Ctx = Depends(require(*STAFF))):
    counts = dict(ctx.db.execute(select(Learner.stream_id, func.count()).where(
        Learner.tenant_id == ctx.tenant_id, Learner.status == "active").group_by(Learner.stream_id)).all())
    gcounts = dict(ctx.db.execute(select(Learner.grade_id, func.count()).where(
        Learner.tenant_id == ctx.tenant_id, Learner.status == "active").group_by(Learner.grade_id)).all())
    grades = ctx.db.scalars(select(Grade).where(Grade.tenant_id == ctx.tenant_id).order_by(Grade.order)
                            .options(selectinload(Grade.streams))).all()
    return [{"id": g.id, "name": g.name, "level": g.level, "order": g.order, "learners": gcounts.get(g.id, 0),
             "streams": [{"id": s.id, "name": s.name, "class_teacher_id": s.class_teacher_id,
                          "learners": counts.get(s.id, 0)} for s in g.streams]} for g in grades]


class GradeIn(BaseModel):
    name: str
    level: str = Field(pattern="^(pre_primary|primary|junior|senior|legacy)$")
    order: int = 0


@router.post("/grades")
def create_grade(body: GradeIn, ctx: Ctx = Depends(require(*ADMIN))):
    g = Grade(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(g)
    _commit(ctx, "A grade with that name exists")
    return {"id": g.id, "name": g.name, "level": g.level}


@router.delete("/grades/{grade_id}")
def delete_grade(grade_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    g = ctx.get(Grade, grade_id)
    if ctx.db.scalar(select(func.count()).where(Learner.grade_id == g.id)):
        raise HTTPException(409, "Move the learners in this grade first")
    ctx.db.delete(g)
    _commit(ctx, "This grade is in use")
    return {"ok": True}


class StreamIn(BaseModel):
    grade_id: int
    name: str
    class_teacher_id: int | None = None


@router.post("/streams")
def create_stream(body: StreamIn, ctx: Ctx = Depends(require(*ADMIN))):
    ctx.get(Grade, body.grade_id)
    s = Stream(tenant_id=ctx.tenant_id, grade_id=body.grade_id, name=body.name.strip().title(),
               class_teacher_id=body.class_teacher_id)
    ctx.db.add(s)
    _commit(ctx, "That stream exists in this grade")
    return {"id": s.id, "name": s.name, "grade_id": s.grade_id}


@router.patch("/streams/{stream_id}")
def update_stream(stream_id: int, body: StreamIn, ctx: Ctx = Depends(require(*ADMIN))):
    s = ctx.get(Stream, stream_id)
    s.name, s.class_teacher_id = body.name.strip().title(), body.class_teacher_id
    _commit(ctx)
    return {"id": s.id, "name": s.name}


@router.delete("/streams/{stream_id}")
def delete_stream(stream_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    s = ctx.get(Stream, stream_id)
    if ctx.db.scalar(select(func.count()).where(Learner.stream_id == s.id)):
        raise HTTPException(409, "Move the learners in this stream first")
    ctx.db.delete(s)
    _commit(ctx)
    return {"ok": True}


# ------------------------------------------------------------------ subjects and curriculum

@router.get("/subjects")
def list_subjects(ctx: Ctx = Depends(require(*STAFF))):
    return [{"id": s.id, "code": s.code, "name": s.name, "levels": [x for x in s.levels.split(",") if x]}
            for s in ctx.db.scalars(select(Subject).where(Subject.tenant_id == ctx.tenant_id).order_by(Subject.order))]


class SubjectIn(BaseModel):
    code: str
    name: str
    levels: list[str] = []


@router.post("/subjects")
def create_subject(body: SubjectIn, ctx: Ctx = Depends(require(*ADMIN, "deputy"))):
    s = Subject(tenant_id=ctx.tenant_id, code=body.code.upper(), name=body.name, levels=",".join(body.levels),
                order=100)
    ctx.db.add(s)
    _commit(ctx, "A subject with that code exists")
    return {"id": s.id, "code": s.code, "name": s.name}


@router.get("/curriculum/{subject_id}")
def curriculum(subject_id: int, grade_id: int | None = None, ctx: Ctx = Depends(require(*STAFF))):
    ctx.get(Subject, subject_id)
    q = select(Strand).where(Strand.subject_id == subject_id, Strand.tenant_id == ctx.tenant_id)
    if grade_id:
        q = q.where((Strand.grade_id == grade_id) | Strand.grade_id.is_(None))
    return [{"id": st.id, "name": st.name, "grade_id": st.grade_id,
             "sub_strands": [{"id": ss.id, "name": ss.name, "learning_outcome": ss.learning_outcome}
                             for ss in st.sub_strands]} for st in ctx.db.scalars(q.order_by(Strand.order))]


class StrandIn(BaseModel):
    subject_id: int
    grade_id: int | None = None
    name: str
    sub_strands: list[str] = []


@router.post("/strands")
def create_strand(body: StrandIn, ctx: Ctx = Depends(require(*ADMIN, "deputy", "teacher"))):
    ctx.get(Subject, body.subject_id)
    st = Strand(tenant_id=ctx.tenant_id, subject_id=body.subject_id, grade_id=body.grade_id, name=body.name)
    for name in body.sub_strands:
        if name.strip():
            st.sub_strands.append(SubStrand(tenant_id=ctx.tenant_id, name=name.strip()))
    ctx.db.add(st)
    ctx.db.commit()
    return {"id": st.id}


@router.get("/rubrics")
def list_rubrics(ctx: Ctx = Depends(require(*STAFF))):
    return [{"id": r.id, "name": r.name, "version": r.version, "is_active": r.is_active,
             "levels": [{"id": lv.id, "code": lv.code, "label": lv.label, "points": lv.points,
                         "min_percent": lv.min_percent} for lv in r.levels]}
            for r in ctx.db.scalars(select(RubricScheme).where(RubricScheme.tenant_id == ctx.tenant_id))]


class RubricVersionIn(BaseModel):
    levels: list[dict]  # [{code, label, points, min_percent}]


@router.post("/rubrics/{scheme_id}/new-version")
def new_rubric_version(scheme_id: int, body: RubricVersionIn, ctx: Ctx = Depends(require(*ADMIN, "deputy"))):
    """KICD/KNEC changed the levels: retire the old version (results keep pointing at it) and add a new one."""
    old = ctx.get(RubricScheme, scheme_id)
    old.is_active = False
    new = RubricScheme(tenant_id=ctx.tenant_id, name=old.name, version=old.version + 1)
    for lv in body.levels:
        new.levels.append(RubricLevel(code=lv["code"], label=lv["label"], points=int(lv["points"]),
                                      min_percent=float(lv.get("min_percent", 0))))
    ctx.db.add(new)
    ctx.db.commit()
    return {"id": new.id, "version": new.version}


@router.get("/competencies")
def list_competencies(ctx: Ctx = Depends(require(*STAFF))):
    return [{"id": c.id, "name": c.name} for c in ctx.db.scalars(
        select(Competency).where(Competency.tenant_id == ctx.tenant_id))]


@router.get("/grading-schemes")
def list_grading(ctx: Ctx = Depends(require(*STAFF))):
    return [{"id": g.id, "name": g.name, "kind": g.kind,
             "bands": [{"min_score": b.min_score, "label": b.label, "points": b.points} for b in g.bands]}
            for g in ctx.db.scalars(select(GradingScheme).where(GradingScheme.tenant_id == ctx.tenant_id))]


# ------------------------------------------------------------------ vote heads and fee structures

@router.get("/vote-heads")
def list_vote_heads(ctx: Ctx = Depends(require(*STAFF))):
    return [{"id": v.id, "code": v.code, "name": v.name, "priority": v.priority, "is_optional": v.is_optional}
            for v in ctx.db.scalars(select(VoteHead).where(VoteHead.tenant_id == ctx.tenant_id)
                                    .order_by(VoteHead.priority))]


class VoteHeadIn(BaseModel):
    code: str
    name: str
    priority: int = 100
    is_optional: bool = False


@router.post("/vote-heads")
def create_vote_head(body: VoteHeadIn, ctx: Ctx = Depends(require(*FINANCE))):
    v = VoteHead(tenant_id=ctx.tenant_id, code=body.code.upper(), name=body.name, priority=body.priority,
                 is_optional=body.is_optional)
    ctx.db.add(v)
    ctx.db.flush()
    ledger.income_account_for(ctx.db, ctx.tenant_id, v.id)
    _commit(ctx, "A vote head with that code exists")
    return {"id": v.id}


@router.patch("/vote-heads/{vh_id}")
def update_vote_head(vh_id: int, body: VoteHeadIn, ctx: Ctx = Depends(require(*FINANCE))):
    v = ctx.get(VoteHead, vh_id)
    v.code, v.name, v.priority, v.is_optional = body.code.upper(), body.name, body.priority, body.is_optional
    _commit(ctx)
    return {"id": v.id}


def _structure(s: FeeStructure) -> dict:
    return {"id": s.id, "name": s.name, "term_id": s.term_id, "grade_id": s.grade_id,
            "total_cents": sum(i.amount_cents for i in s.items if not i.vote_head.is_optional),
            "items": [{"id": i.id, "vote_head_id": i.vote_head_id, "vote_head": i.vote_head.name,
                       "is_optional": i.vote_head.is_optional, "amount_cents": i.amount_cents} for i in s.items]}


@router.get("/fee-structures")
def list_fee_structures(term_id: int | None = None, ctx: Ctx = Depends(require(*STAFF))):
    q = select(FeeStructure).where(FeeStructure.tenant_id == ctx.tenant_id)
    if term_id:
        q = q.where(FeeStructure.term_id == term_id)
    return [_structure(s) for s in ctx.db.scalars(q)]


class FeeItemIn(BaseModel):
    vote_head_id: int
    amount_cents: int = Field(ge=0)


class FeeStructureIn(BaseModel):
    term_id: int
    grade_id: int
    name: str | None = None
    items: list[FeeItemIn]


@router.put("/fee-structures")
def upsert_fee_structure(body: FeeStructureIn, ctx: Ctx = Depends(require(*FINANCE))):
    """Create or replace the fee structure for one grade in one term. Issued invoices are not changed."""
    term, grade = ctx.get(Term, body.term_id), ctx.get(Grade, body.grade_id)
    s = ctx.db.scalar(select(FeeStructure).where(FeeStructure.tenant_id == ctx.tenant_id,
                                                 FeeStructure.term_id == term.id, FeeStructure.grade_id == grade.id))
    if s is None:
        s = FeeStructure(tenant_id=ctx.tenant_id, term_id=term.id, grade_id=grade.id, name="")
        ctx.db.add(s)
    s.name = body.name or f"{grade.name} {term.name} {term.academic_year.year}"
    s.items.clear()
    ctx.db.flush()
    for it in body.items:
        ctx.get(VoteHead, it.vote_head_id)
        if it.amount_cents:
            s.items.append(FeeItem(tenant_id=ctx.tenant_id, vote_head_id=it.vote_head_id, amount_cents=it.amount_cents))
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "fee_structure.saved", "fee_structure", s.id,
          items=[i.model_dump() for i in body.items])
    ctx.db.commit()
    ctx.db.refresh(s)
    return _structure(s)


class CopyIn(BaseModel):
    from_term_id: int
    to_term_id: int


@router.post("/fee-structures/copy")
def copy_fee_structures(body: CopyIn, ctx: Ctx = Depends(require(*FINANCE))):
    ctx.get(Term, body.from_term_id)
    to = ctx.get(Term, body.to_term_id)
    copied = 0
    for src in ctx.db.scalars(select(FeeStructure).where(FeeStructure.tenant_id == ctx.tenant_id,
                                                          FeeStructure.term_id == body.from_term_id)):
        if ctx.db.scalar(select(FeeStructure.id).where(FeeStructure.term_id == to.id,
                                                       FeeStructure.grade_id == src.grade_id)):
            continue
        dst = FeeStructure(tenant_id=ctx.tenant_id, term_id=to.id, grade_id=src.grade_id,
                           name=f"{ctx.db.get(Grade, src.grade_id).name} {to.name} {to.academic_year.year}")
        for i in src.items:
            dst.items.append(FeeItem(tenant_id=ctx.tenant_id, vote_head_id=i.vote_head_id, amount_cents=i.amount_cents))
        ctx.db.add(dst)
        copied += 1
    ctx.db.commit()
    return {"copied": copied}


# ------------------------------------------------------------------ staff

@router.get("/staff")
def list_staff(ctx: Ctx = Depends(require(*STAFF))):
    rows = ctx.db.execute(select(Membership, User).join(User, User.id == Membership.user_id).where(
        Membership.tenant_id == ctx.tenant_id, Membership.role.in_(STAFF)).order_by(User.full_name)).all()
    return [{"membership_id": m.id, "user_id": u.id, "full_name": u.full_name, "phone": u.phone, "email": u.email,
             "role": m.role, "duties": m.duties or [], "is_active": m.is_active} for m, u in rows]


@router.get("/staff/duties")
def duty_list(ctx: Ctx = Depends(require(*ADMIN))):
    """What a general staff login can be trusted with, beyond the everyday work every staff login does."""
    return [{"key": k, "label": v} for k, v in DUTIES.items()]


class DutiesIn(BaseModel):
    duties: list[str] = Field(default_factory=list, max_length=len(DUTIES))


def _duties(role: str, duties: list[str]) -> list[str]:
    bad = [d for d in duties if d not in DUTIES]
    if bad:
        raise HTTPException(422, f"Unknown duty: {', '.join(bad)}")
    if duties and role != "staff":
        raise HTTPException(422, "Duties are for staff logins. Leaders and teachers already have what their role needs")
    return sorted(set(duties))


@router.put("/staff/{membership_id}/duties")
def set_duties(membership_id: int, body: DutiesIn, ctx: Ctx = Depends(require(*ADMIN))):
    m = ctx.get(Membership, membership_id)
    if m.role not in STAFF:
        raise HTTPException(404, "Membership not found")
    before, m.duties = m.duties or [], _duties(m.role, body.duties)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "staff.duties", "membership", m.id, before=before, after=m.duties)
    ctx.db.commit()
    return {"membership_id": m.id, "duties": m.duties}


class StaffIn(BaseModel):
    full_name: str
    phone: str
    email: str | None = None
    role: str = Field(pattern="^(principal|deputy|bursar|teacher|staff|director)$")
    password: str = Field(min_length=8)
    duties: list[str] = Field(default_factory=list)


@router.post("/staff")
def add_staff(body: StaffIn, ctx: Ctx = Depends(require(*ADMIN))):
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Enter a valid Kenyan phone number")
    user, own_password = ctx.db.scalar(select(User).where(User.phone == phone)), False
    if user is None:
        user = User(full_name=body.full_name, phone=phone, email=(body.email or "").lower() or None,
                    password_hash=hash_password(body.password), password_tenant_id=ctx.tenant_id)
        ctx.db.add(user)
        ctx.db.flush()
    elif not user.password_hash:  # a parent: this password opens this school only until they confirm their phone
        user.password_hash, user.password_tenant_id = hash_password(body.password), ctx.tenant_id
    else:
        own_password = True
    m = Membership(user_id=user.id, tenant_id=ctx.tenant_id, role=body.role, duties=_duties(body.role, body.duties))
    ctx.db.add(m)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "staff.added", "user", user.id, role=body.role, duties=m.duties)
    _commit(ctx, "This person already has that role, or the email is taken")
    return {"membership_id": m.id, "user_id": user.id, "own_password": own_password}


@router.post("/staff/{membership_id}/sign-out")
def sign_out_staff(membership_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    """End a colleague's sessions on every device, e.g. when their phone is lost. They can sign in again."""
    m = ctx.get(Membership, membership_id)
    if m.role not in STAFF:
        raise HTTPException(404, "Membership not found")
    if m.user_id == ctx.user.id:
        raise HTTPException(400, "Use My account to sign out your own other devices")
    m.user.session_version = User.session_version + 1
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "staff.signed_out", "membership", m.id)
    ctx.db.commit()
    return {"ok": True}


@router.post("/staff/{membership_id}/deactivate")
def deactivate_staff(membership_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    m = ctx.get(Membership, membership_id)
    if m.user_id == ctx.user.id:
        raise HTTPException(400, "You cannot deactivate yourself")
    m.is_active = False
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "staff.deactivated", "membership", m.id)
    ctx.db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ Avinaya support access
def _support_rows(ctx: Ctx) -> list:
    from ..models import SupportSession
    from ..util import now
    rows = ctx.db.execute(select(SupportSession, User.full_name).join(User, User.id == SupportSession.user_id)
                          .where(SupportSession.tenant_id == ctx.tenant_id)
                          .order_by(SupportSession.id.desc()).limit(20)).all()
    return [{"id": ss.id, "by": name, "reason": ss.reason, "started_at": ss.started_at, "ends_at": ss.ends_at,
             "ended_at": ss.ended_at, "ended_by": ss.ended_by, "live": ss.ended_at is None and ss.ends_at > now(),
             "pages": ss.pages or []} for ss, name in rows]


@router.get("/support")
def support_log(ctx: Ctx = Depends(require(*ADMIN))):
    """When Avinaya's team looked at the school's screens, why, and which pages they opened."""
    from ..deps import support_allowed
    return {"allowed": support_allowed(ctx.tenant), "sessions": _support_rows(ctx)}


class SupportAccessIn(BaseModel):
    allowed: bool


@router.put("/support-access")
def set_support_access(body: SupportAccessIn, ctx: Ctx = Depends(require("director"))):
    """The director decides whether Avinaya may open support sessions. Switching it off ends any open one."""
    from ..models import SupportSession
    from ..util import now
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "support_access": body.allowed}
    if not body.allowed:
        for ss in ctx.db.scalars(select(SupportSession).where(SupportSession.tenant_id == ctx.tenant_id,
                                                              SupportSession.ended_at.is_(None))).all():
            ss.ended_at, ss.ended_by = min(now(), ss.ends_at), ss.ended_by or "school"
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.support_access", "tenant", ctx.tenant_id, allowed=body.allowed)
    ctx.db.commit()
    return {"allowed": body.allowed}


@router.post("/support/{session_id}/end")
def end_support_session(session_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    from ..models import SupportSession
    from ..util import now
    ss = ctx.get(SupportSession, session_id)
    if ss.ended_at is None:
        ss.ended_at, ss.ended_by = min(now(), ss.ends_at), "school"
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.support_ended", "support_session", ss.id)
        ctx.db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ the school's own M-Pesa payout keys
class PayoutKeysIn(BaseModel):
    consumer_key: str = Field(min_length=10, max_length=120)
    consumer_secret: str = Field(min_length=10, max_length=200)
    shortcode: str = Field(pattern=r"^\d{5,10}$")
    initiator: str = Field(min_length=2, max_length=80)
    security_credential: str = Field(min_length=20, max_length=4000)


def _keys_out(row) -> dict:
    return {"set": row is not None, "shortcode": row.shortcode if row else None,
            "initiator": row.initiator if row else None, "updated_at": row.updated_at if row else None}


def _need_two_step(ctx: Ctx) -> None:
    if ctx.amr != "mfa" and not get_settings().debug:
        raise HTTPException(403, "Turn on two-step sign-in under My account, then sign in again, to change "
                                 "the payout keys")


@router.get("/payout-keys")
def get_payout_keys(ctx: Ctx = Depends(require(*ADMIN))):
    """Whether salaries go from the school's own B2C shortcode. The secrets are never sent back."""
    from ..models import SchoolPayoutKeys
    return _keys_out(ctx.db.get(SchoolPayoutKeys, ctx.tenant_id))


@router.put("/payout-keys")
def set_payout_keys(body: PayoutKeysIn, ctx: Ctx = Depends(require("director"))):
    """From the school's Daraja app and B2C shortcode on developer.safaricom.co.ke. Kept sealed with the
    server's secret key. Director only, signed in with two-step sign-in."""
    from ..models import SchoolPayoutKeys
    from ..security import seal
    from ..util import now
    _need_two_step(ctx)
    row = ctx.db.get(SchoolPayoutKeys, ctx.tenant_id) or SchoolPayoutKeys(tenant_id=ctx.tenant_id)
    row.consumer_key, row.sealed_consumer_secret = body.consumer_key.strip(), seal(body.consumer_secret.strip())
    row.shortcode, row.initiator = body.shortcode, body.initiator.strip()
    row.sealed_credential, row.updated_at, row.updated_by = seal(body.security_credential.strip()), now(), ctx.user.id
    ctx.db.add(row)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.payout_keys_set", "tenant", ctx.tenant_id,
          shortcode=row.shortcode)
    ctx.db.commit()
    return _keys_out(row)


@router.delete("/payout-keys")
def remove_payout_keys(ctx: Ctx = Depends(require("director"))):
    from ..models import SchoolPayoutKeys
    _need_two_step(ctx)
    row = ctx.db.get(SchoolPayoutKeys, ctx.tenant_id)
    if row is not None:
        ctx.db.delete(row)
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.payout_keys_removed", "tenant", ctx.tenant_id)
        ctx.db.commit()
    return _keys_out(None)


# ---------------------------------------------------------------- Paystack (parents pay by card or Airtel Money)

class PaystackKeysIn(BaseModel):
    public_key: str = Field(pattern=r"^pk_(live|test)_[A-Za-z0-9]{20,100}$")
    secret_key: str = Field(pattern=r"^sk_(live|test)_[A-Za-z0-9]{20,100}$")


def _paystack_out(row) -> dict:
    from ..services import paystack
    return {"set": row is not None, "public_key": row.public_key if row else None,
            "live": bool(row and row.public_key.startswith("pk_live_")),
            "webhook_url": paystack.webhook_url(row.hook) if row else None,
            "updated_at": row.updated_at if row else None}


@router.get("/paystack-keys")
def get_paystack_keys(ctx: Ctx = Depends(require(*ADMIN))):
    """Whether parents can pay by card or Airtel Money. The secret key is never sent back."""
    from ..models import SchoolPaystackKeys
    return _paystack_out(ctx.db.get(SchoolPaystackKeys, ctx.tenant_id))


@router.put("/paystack-keys")
def set_paystack_keys(body: PaystackKeysIn, ctx: Ctx = Depends(require("director"))):
    """From the school's own Paystack dashboard (Settings > API Keys & Webhooks). Money settles to the school's
    bank; Avinaya never holds it. Director only, signed in with two-step sign-in."""
    from ..models import SchoolPaystackKeys
    from ..security import seal
    from ..services import paystack
    from ..util import now
    _need_two_step(ctx)
    if body.public_key[3:7] != body.secret_key[3:7]:
        raise HTTPException(422, "Use the public and secret keys from the same mode (both live or both test)")
    row = ctx.db.get(SchoolPaystackKeys, ctx.tenant_id)
    if row is None:
        row = SchoolPaystackKeys(tenant_id=ctx.tenant_id, hook=paystack.new_hook())
    row.public_key, row.sealed_secret_key = body.public_key.strip(), seal(body.secret_key.strip())
    row.updated_at, row.updated_by = now(), ctx.user.id
    ctx.db.add(row)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.paystack_keys_set", "tenant", ctx.tenant_id,
          live=row.public_key.startswith("pk_live_"))
    ctx.db.commit()
    return _paystack_out(row)


@router.delete("/paystack-keys")
def remove_paystack_keys(ctx: Ctx = Depends(require("director"))):
    from ..models import SchoolPaystackKeys
    _need_two_step(ctx)
    row = ctx.db.get(SchoolPaystackKeys, ctx.tenant_id)
    if row is not None:
        ctx.db.delete(row)
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.paystack_keys_removed", "tenant", ctx.tenant_id)
        ctx.db.commit()
    return _paystack_out(None)
