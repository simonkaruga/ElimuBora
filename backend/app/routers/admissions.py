"""Admissions: a public page where parents apply for a place, and the office's list from application to admission.

The public routes need no sign-in, so they say little: a school's name and open grades, and an application's status
only to someone who gives both its reference and the parent's phone. Each phone and each address can send only a few
applications in a quarter of an hour.
"""
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import ADMIN, STAFF, Ctx, private, require
from ..models import Application, Grade, Learner, Tenant
from ..services import billing, messaging, throttle
from ..util import audit, next_number, normalize_phone, now

public = APIRouter(prefix="/api/admissions/public", tags=["admissions"])
router = APIRouter(prefix="/api/admissions", tags=["admissions"])

STATUSES = ("submitted", "reviewing", "offered", "accepted", "admitted", "declined", "withdrawn")
OPEN = ("submitted", "reviewing", "offered", "accepted")  # still being dealt with
PATHWAYS = ("STEM", "Social Sciences", "Arts and Sports Science")
STATUS_WORDS = {"submitted": "received", "reviewing": "being reviewed", "offered": "offered a place",
                "accepted": "accepted, awaiting admission", "admitted": "admitted", "declined": "not successful",
                "withdrawn": "withdrawn"}


def _settings(t: Tenant) -> dict:
    a = (t.settings or {}).get("admissions") or {}
    return {"open": bool(a.get("open")), "grade_ids": a.get("grade_ids") or [], "intake_year": a.get("intake_year"),
            "message": a.get("message") or "", "adm_prefix": a.get("adm_prefix") or ""}


def _school(db: Session, slug: str) -> tuple[Tenant, dict]:
    t = db.scalar(select(Tenant).where(Tenant.slug == slug))
    cfg = _settings(t) if t else None
    if t is None or not cfg["open"] or (t.settings or {}).get("suspended") or billing.state(db, t)["read_only"]:
        raise HTTPException(404, "This school is not taking applications online")
    return t, cfg


def _intake(cfg: dict) -> int:
    return int(cfg["intake_year"] or date.today().year + (1 if date.today().month >= 9 else 0))


class ApplyIn(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    middle_name: str | None = Field(None, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    gender: str | None = Field(None, pattern="^(M|F)$")
    dob: date | None = None
    grade_id: int
    previous_school: str | None = Field(None, max_length=200)
    upi: str | None = Field(None, max_length=20)
    assessment_no: str | None = Field(None, max_length=30)
    birth_cert_no: str | None = Field(None, max_length=30)
    is_boarder: bool = False
    pathway: str | None = Field(None, max_length=40)
    medical_notes: str | None = Field(None, max_length=2000)
    guardian_name: str = Field(min_length=2, max_length=200)
    guardian_phone: str = Field(min_length=9, max_length=20)
    guardian_email: str | None = Field(None, max_length=200)
    guardian_relationship: str | None = Field(None, max_length=40)
    note: str | None = Field(None, max_length=2000)


def _check(db: Session, tenant_id: int, body: ApplyIn, grade_ids: list[int] | None) -> tuple[Grade, str]:
    g = db.get(Grade, body.grade_id)
    if g is None or g.tenant_id != tenant_id or (grade_ids is not None and grade_ids and g.id not in grade_ids):
        raise HTTPException(422, "Choose one of the grades the school is admitting to")
    if body.pathway and body.pathway not in PATHWAYS:
        raise HTTPException(422, f"Pathway is one of: {', '.join(PATHWAYS)}")
    if body.dob and not (date(date.today().year - 25, 1, 1) <= body.dob <= date.today()):
        raise HTTPException(422, "Check the date of birth")
    phone = normalize_phone(body.guardian_phone)
    if not phone:
        raise HTTPException(422, "Give a Kenyan phone number for the parent or guardian")
    return g, phone


def _new(db: Session, t: Tenant, body: ApplyIn, phone: str, year: int, source: str) -> Application:
    ref = f"APP-{year}-{next_number(db, t.id, f'application-{year}'):04d}"
    a = Application(tenant_id=t.id, ref=ref, intake_year=year, source=source, guardian_phone=phone,
                    **body.model_dump(exclude={"guardian_phone"}))
    a.upi = (a.upi or "").strip().upper() or None
    db.add(a)
    db.flush()
    return a


# ---------------------------------------------------------------------------------------------- public

@public.get("/{slug}")
def school_page(slug: str, db: Session = Depends(get_db)):
    t, cfg = _school(db, slug)
    grades = db.scalars(select(Grade).where(Grade.tenant_id == t.id).order_by(Grade.order, Grade.id)).all()
    if cfg["grade_ids"]:
        grades = [g for g in grades if g.id in cfg["grade_ids"]]
    return {"school": t.name, "county": t.county, "phone": t.phone, "email": t.email, "message": cfg["message"],
            "intake_year": _intake(cfg), "pathways": PATHWAYS,
            "grades": [{"id": g.id, "name": g.name, "senior": g.level == "senior"} for g in grades]}


@public.post("/{slug}")
def apply(slug: str, body: ApplyIn, request: Request, db: Session = Depends(get_db)):
    t, cfg = _school(db, slug)
    g, phone = _check(db, t.id, body, cfg["grade_ids"])
    keys = [f"apply:{phone}", f"apply-ip:{request.client.host if request.client else '-'}"]
    for k in keys:
        throttle.check(k)
    for k, limit in zip(keys, (5, 20)):  # counted as "failures" so a burst locks the key for a while
        throttle.fail(k, limit)
    dup = db.scalar(select(Application).where(
        Application.tenant_id == t.id, Application.guardian_phone == phone, Application.status.in_(OPEN),
        func.lower(Application.first_name) == body.first_name.strip().lower(),
        func.lower(Application.last_name) == body.last_name.strip().lower()))
    if dup:
        return {"ref": dup.ref, "status": STATUS_WORDS[dup.status], "already": True}
    a = _new(db, t, body, phone, _intake(cfg), "online")
    messaging.send(db, t.id, phone, f"{t.name}: we have received the application for {a.first_name} to {g.name}. "
                                    f"Your reference is {a.ref}. We will contact you on this number.", kind="admissions")
    db.commit()
    return {"ref": a.ref, "status": STATUS_WORDS[a.status], "already": False}


@public.get("/{slug}/status")
def application_status(slug: str, ref: str, phone: str, db: Session = Depends(get_db)):
    t = db.scalar(select(Tenant).where(Tenant.slug == slug))
    p = normalize_phone(phone)
    key = f"apply-status:{p or phone}"
    throttle.check(key)
    a = t and p and db.scalar(select(Application).where(
        Application.tenant_id == t.id, Application.ref == ref.strip().upper(), Application.guardian_phone == p))
    if not a:
        throttle.fail(key)
        raise HTTPException(404, "No application with that reference and phone number")
    return {"ref": a.ref, "name": a.first_name, "grade": a.grade_id and db.get(Grade, a.grade_id).name,
            "status": STATUS_WORDS[a.status],
            "interview_on": a.interview_on if a.status in ("reviewing", "offered") else None}


# ---------------------------------------------------------------------------------------------- office

def app_out(db: Session, a: Application) -> dict:
    g = db.get(Grade, a.grade_id) if a.grade_id else None
    return {"id": a.id, "ref": a.ref, "status": a.status, "name": " ".join(
        p for p in (a.first_name, a.middle_name, a.last_name) if p), "first_name": a.first_name,
        "middle_name": a.middle_name, "last_name": a.last_name, "gender": a.gender, "dob": a.dob,
        "grade_id": a.grade_id, "grade": g.name if g else None, "intake_year": a.intake_year,
        "previous_school": a.previous_school, "upi": a.upi, "assessment_no": a.assessment_no,
        "birth_cert_no": a.birth_cert_no, "is_boarder": a.is_boarder, "pathway": a.pathway,
        "medical_notes": a.medical_notes, "guardian_name": a.guardian_name, "guardian_phone": a.guardian_phone,
        "guardian_email": a.guardian_email, "guardian_relationship": a.guardian_relationship, "note": a.note,
        "staff_note": a.staff_note, "interview_on": a.interview_on, "source": a.source, "learner_id": a.learner_id,
        "decided_at": a.decided_at, "created_at": a.created_at}


@router.get("/settings")
def get_settings_(ctx: Ctx = Depends(require(*STAFF))):
    return {**_settings(ctx.tenant), "slug": ctx.tenant.slug}


class SettingsIn(BaseModel):
    open: bool
    grade_ids: list[int] = []
    intake_year: int | None = Field(None, ge=2020, le=2100)
    message: str = Field("", max_length=1000)
    adm_prefix: str = Field("", max_length=10, pattern=r"^[A-Za-z0-9/-]*$")


@router.put("/settings")
def put_settings(body: SettingsIn, ctx: Ctx = Depends(require(*ADMIN))):
    for gid in body.grade_ids:
        ctx.get(Grade, gid)
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "admissions": body.model_dump()}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "admissions.settings", "tenant", ctx.tenant_id, open=body.open)
    ctx.db.commit()
    return {**_settings(ctx.tenant), "slug": ctx.tenant.slug}


@router.get("")
def list_applications(status: str | None = None, grade_id: int | None = None, year: int | None = None,
                      search: str | None = None, ctx: Ctx = Depends(require(*STAFF))):
    q = select(Application).where(Application.tenant_id == ctx.tenant_id)
    if status == "open":
        q = q.where(Application.status.in_(OPEN))
    elif status:
        q = q.where(Application.status == status)
    if grade_id:
        q = q.where(Application.grade_id == grade_id)
    if year:
        q = q.where(Application.intake_year == year)
    if search and search.strip():
        s = f"%{search.strip()}%"
        q = q.where(Application.ref.ilike(s) | Application.first_name.ilike(s) | Application.last_name.ilike(s)
                    | Application.guardian_phone.ilike(s))
    rows = ctx.db.scalars(q.order_by(Application.id.desc()).limit(500)).all()
    counts = dict(ctx.db.execute(select(Application.status, func.count()).where(
        Application.tenant_id == ctx.tenant_id).group_by(Application.status)).all())
    return {"applications": [private(ctx, app_out(ctx.db, a)) for a in rows], "counts": counts}


@router.post("")
def office_application(body: ApplyIn, ctx: Ctx = Depends(require(*ADMIN, "deputy", "bursar", "staff"))):
    """An application taken at the office (walk-in or on paper)."""
    _, phone = _check(ctx.db, ctx.tenant_id, body, None)
    a = _new(ctx.db, ctx.tenant, body, phone, _intake(_settings(ctx.tenant)), "office")
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "application.created", "application", a.id, ref=a.ref)
    ctx.db.commit()
    return private(ctx, app_out(ctx.db, a))


class DecideIn(BaseModel):
    status: str = Field(pattern="^(reviewing|offered|accepted|declined|withdrawn)$")
    staff_note: str | None = Field(None, max_length=2000)
    interview_on: datetime | None = None
    notify: bool = True


NEXT = {"submitted": {"reviewing", "offered", "declined", "withdrawn"},
        "reviewing": {"offered", "declined", "withdrawn", "reviewing"},
        "offered": {"accepted", "declined", "withdrawn", "reviewing"},
        "accepted": {"withdrawn", "offered"},
        "declined": {"reviewing"}, "withdrawn": {"reviewing"}, "admitted": set()}


@router.post("/{app_id}/decide")
def decide(app_id: int, body: DecideIn, ctx: Ctx = Depends(require(*ADMIN, "deputy"))):
    a = ctx.get(Application, app_id, lock=True)
    if body.status not in NEXT[a.status]:
        raise HTTPException(409, f"An application that is {a.status} cannot become {body.status}")
    a.status, a.decided_by, a.decided_at = body.status, ctx.user.id, now()
    if body.staff_note is not None:
        a.staff_note = body.staff_note
    if body.interview_on is not None:
        a.interview_on = body.interview_on
    sms = 0
    if body.notify and body.status in ("reviewing", "offered", "declined"):
        g = ctx.db.get(Grade, a.grade_id) if a.grade_id else None
        school = ctx.tenant.name
        text = {
            "reviewing": f"{school}: {a.first_name}'s application ({a.ref}) is being reviewed."
                         + (f" Please come for an interview on {a.interview_on:%a %d %b at %H:%M}."
                            if a.interview_on else ""),
            "offered": f"{school}: we are pleased to offer {a.first_name} a place in {g.name if g else 'the school'}"
                       f" ({a.ref}). Please contact the office to accept.",
            "declined": f"{school}: we are sorry, we cannot offer {a.first_name} a place this time ({a.ref}).",
        }[body.status]
        sms = 1 if messaging.send(ctx.db, ctx.tenant_id, a.guardian_phone, text, kind="admissions") else 0
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "application.decided", "application", a.id, status=a.status)
    ctx.db.commit()
    return {**private(ctx, app_out(ctx.db, a)), "sms": sms}


class AdmitIn(BaseModel):
    admission_no: str | None = Field(None, max_length=40)  # empty: the next number
    grade_id: int | None = None
    stream_id: int | None = None
    admitted_on: date | None = None


@router.post("/{app_id}/admit")
def admit(app_id: int, body: AdmitIn, ctx: Ctx = Depends(require(*ADMIN, "deputy", "bursar", "staff"))):
    """Turn an accepted (or offered) application into a learner with their guardian, in one step."""
    from .learners import GuardianIn, _attach_guardian, _validate_placement

    a = ctx.get(Application, app_id, lock=True)
    if a.status not in ("offered", "accepted"):
        raise HTTPException(409, "Offer a place before admitting")
    grade_id = body.grade_id or a.grade_id
    _validate_placement(ctx, grade_id, body.stream_id)
    cfg = _settings(ctx.tenant)
    adm = (body.admission_no or "").strip()
    if not adm:
        while True:  # the next free number, skipping ones typed in by hand
            adm = f"{cfg['adm_prefix']}{next_number(ctx.db, ctx.tenant_id, 'admission'):04d}"
            if not ctx.db.scalar(select(Learner.id).where(Learner.tenant_id == ctx.tenant_id,
                                                          Learner.admission_no == adm)):
                break
    l = Learner(tenant_id=ctx.tenant_id, admission_no=adm, first_name=a.first_name, middle_name=a.middle_name,
                last_name=a.last_name, gender=a.gender, dob=a.dob, grade_id=grade_id, stream_id=body.stream_id,
                pathway=a.pathway, upi=a.upi, assessment_no=a.assessment_no, birth_cert_no=a.birth_cert_no,
                is_boarder=a.is_boarder, medical_notes=a.medical_notes,
                admitted_on=body.admitted_on or date.today())
    ctx.db.add(l)
    try:
        with ctx.db.begin_nested():
            ctx.db.flush()
    except IntegrityError:
        raise HTTPException(409, f"Admission number {adm} is already used")
    _attach_guardian(ctx, l, GuardianIn(full_name=a.guardian_name, phone=a.guardian_phone, email=a.guardian_email,
                                        relationship=a.guardian_relationship, is_primary=True))
    a.status, a.learner_id, a.decided_by, a.decided_at = "admitted", l.id, ctx.user.id, now()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "learner.admitted", "learner", l.id, admission_no=adm,
          application=a.ref)
    ctx.db.commit()
    return {**private(ctx, app_out(ctx.db, a)), "admission_no": adm}

