import re
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, get_ctx, get_user
from ..models import Guardian, Membership, OtpCode, Tenant, User
from ..security import hash_otp, hash_password, make_token, new_otp, verify_password
from ..services import defaults, messaging
from ..util import audit, normalize_phone, now

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _lifetime(role: str) -> timedelta:
    s = get_settings()
    return timedelta(days=s.parent_token_days) if role in ("parent", "learner") else timedelta(hours=s.staff_token_hours)


def _membership_out(m: Membership) -> dict:
    return {"membership_id": m.id, "tenant_id": m.tenant_id, "school": m.tenant.name, "role": m.role}


def _session(user: User, memberships: list[Membership]) -> dict:
    """One school: sign straight in. Several: return the list so the user picks one."""
    out = {"user": {"id": user.id, "full_name": user.full_name, "phone": user.phone, "email": user.email},
           "memberships": [_membership_out(m) for m in memberships]}
    if len(memberships) == 1:
        m = memberships[0]
        out["token"] = make_token(user.id, m.id, _lifetime(m.role))
        out["active"] = _membership_out(m)
    else:  # short-lived token that can only be exchanged at /use/{membership_id}
        out["pick_token"] = make_token(user.id, None, timedelta(minutes=15))
    return out


class SignupIn(BaseModel):
    school_name: str = Field(min_length=3, max_length=200)
    kind: str = Field("private", pattern="^(private|public)$")
    levels: list[str] = ["pre_primary", "primary", "junior"]
    county: str | None = None
    full_name: str = Field(min_length=2)
    phone: str
    email: str | None = None
    password: str = Field(min_length=8)


@router.post("/signup")
def signup(body: SignupIn, db: Session = Depends(get_db)):
    """Self-serve onboarding: a new school with its director, calendar, grades, vote heads and rubrics."""
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Enter a valid Kenyan phone number")
    email = body.email.strip().lower() if body.email else None
    user = db.scalar(select(User).where(or_(User.phone == phone, User.email == email) if email else User.phone == phone))
    if user and user.password_hash and not verify_password(body.password, user.password_hash):
        raise HTTPException(409, "That phone or email already has an account; sign in with its password")
    slug_base = re.sub(r"[^a-z0-9]+", "-", body.school_name.lower()).strip("-")[:60] or "school"
    slug, n = slug_base, 1
    while db.scalar(select(Tenant.id).where(Tenant.slug == slug)):
        n += 1
        slug = f"{slug_base}-{n}"
    tenant = Tenant(name=body.school_name.strip(), slug=slug, kind=body.kind, county=body.county, phone=phone,
                    email=email)
    db.add(tenant)
    db.flush()
    defaults.seed_school(db, tenant, body.levels)
    if user is None:
        user = User(full_name=body.full_name, phone=phone, email=email, password_hash=hash_password(body.password))
        db.add(user)
        db.flush()
    elif not user.password_hash:
        user.password_hash = hash_password(body.password)
    m = Membership(user_id=user.id, tenant_id=tenant.id, role="director")
    db.add(m)
    db.flush()
    audit(db, tenant.id, user.id, "school.created", "tenant", tenant.id, name=tenant.name)
    db.commit()
    db.refresh(m)
    return _session(user, [m])


class LoginIn(BaseModel):
    identifier: str  # phone or email
    password: str


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    ident = body.identifier.strip().lower()
    phone = normalize_phone(ident)
    user = db.scalar(select(User).where(User.phone == phone) if phone else select(User).where(User.email == ident))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Wrong phone/email or password")
    memberships = [m for m in user.memberships if m.is_active]
    if not memberships:
        raise HTTPException(403, "This account is not linked to any school")
    return _session(user, memberships)


class OtpRequestIn(BaseModel):
    phone: str


@router.post("/otp/request")
def otp_request(body: OtpRequestIn, db: Session = Depends(get_db)):
    """Phone-number login for parents. The code goes out by SMS and, when configured, WhatsApp too."""
    s = get_settings()
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Enter a valid Kenyan phone number, e.g. 0712 345 678")
    recent = db.scalar(select(func.count(OtpCode.id)).where(
        OtpCode.phone == phone, OtpCode.created_at >= now() - timedelta(hours=1)))
    if recent >= s.otp_max_per_hour:
        raise HTTPException(429, "Too many codes requested. Wait a few minutes and try again.")
    known = db.scalar(select(Guardian.id).where(Guardian.phone == phone)) or \
        db.scalar(select(User.id).where(User.phone == phone))
    code = new_otp()
    channels = ["sms"] + (["whatsapp"] if messaging.whatsapp_enabled() else [])
    db.add(OtpCode(phone=phone, code_hash=hash_otp(phone, code), channels=",".join(channels),
                   expires_at=now() + timedelta(seconds=s.otp_ttl_seconds)))
    if known:  # don't spend SMS on numbers no school has registered
        text = f"Your ElimuBora code is {code}. It expires in {s.otp_ttl_seconds // 60} minutes. Do not share it."
        for ch in channels:
            messaging.send(db, None, phone, text, kind="otp", channel=ch)
    db.commit()
    out = {"sent": True, "channels": channels, "expires_in": s.otp_ttl_seconds}
    if s.debug and known:
        out["debug_code"] = code
    return out


class OtpVerifyIn(BaseModel):
    phone: str
    code: str


@router.post("/otp/verify")
def otp_verify(body: OtpVerifyIn, db: Session = Depends(get_db)):
    phone = normalize_phone(body.phone)
    otp = db.scalar(select(OtpCode).where(OtpCode.phone == phone, OtpCode.used.is_(False))
                    .order_by(OtpCode.id.desc()))
    if otp is None or otp.expires_at < now():
        raise HTTPException(400, "Code expired. Request a new one.")
    if otp.attempts >= 5:
        raise HTTPException(429, "Too many wrong attempts. Request a new code.")
    if otp.code_hash != hash_otp(phone, body.code.strip()):
        otp.attempts += 1
        db.commit()
        raise HTTPException(400, "Wrong code")
    otp.used = True
    user = db.scalar(select(User).where(User.phone == phone))
    guardians = db.scalars(select(Guardian).where(Guardian.phone == phone)).all()
    if user is None:
        if not guardians:
            db.commit()
            raise HTTPException(404, "No school has registered this number. Ask the school office to add it.")
        user = User(full_name=guardians[0].full_name, phone=phone)
        db.add(user)
        db.flush()
    # Any school that lists this number as a guardian gets a parent membership automatically.
    for g in guardians:
        g.user_id = user.id
        if db.scalar(select(Membership).where(Membership.user_id == user.id, Membership.tenant_id == g.tenant_id,
                                              Membership.role == "parent")) is None:
            db.add(Membership(user_id=user.id, tenant_id=g.tenant_id, role="parent"))
    db.commit()
    db.refresh(user)
    memberships = [m for m in user.memberships if m.is_active]
    if not memberships:
        raise HTTPException(403, "This number is not linked to any school")
    return _session(user, memberships)


@router.get("/me")
def me(ctx: Ctx = Depends(get_ctx)):
    return {"user": {"id": ctx.user.id, "full_name": ctx.user.full_name, "phone": ctx.user.phone,
                     "email": ctx.user.email},
            "active": _membership_out(ctx.membership),
            "memberships": [_membership_out(m) for m in ctx.user.memberships if m.is_active],
            "school": {"id": ctx.tenant.id, "name": ctx.tenant.name, "kind": ctx.tenant.kind,
                       "paybill": ctx.tenant.mpesa_shortcode}}


@router.post("/use/{membership_id}")
def use_membership(membership_id: int, user: User = Depends(get_user)):
    """Pick a school after login, or switch school/role later, without signing in again."""
    m = next((m for m in user.memberships if m.id == membership_id and m.is_active), None)
    if m is None:
        raise HTTPException(404, "Membership not found")
    return {"token": make_token(user.id, m.id, _lifetime(m.role)), "active": _membership_out(m)}
