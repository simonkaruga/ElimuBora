import hmac
import re
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, true
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import MFA_ROLES, STAFF, Ctx, can_open, check_sign_in, get_ctx, get_payload, get_user, mfa_enabled
from ..models import Guardian, Membership, OtpCode, Tenant, User
from ..security import hash_otp, hash_password, make_token, new_otp, verify_password
from ..services import defaults, messaging, throttle
from ..util import audit, normalize_phone, now
from . import site

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _lifetime(role: str) -> timedelta:
    s = get_settings()
    return timedelta(days=s.parent_token_days) if role in ("parent", "learner") else timedelta(hours=s.staff_token_hours)


def _membership_out(m: Membership) -> dict:
    return {"membership_id": m.id, "tenant_id": m.tenant_id, "school": m.tenant.name, "role": m.role,
            "duties": m.duties or []}


def _session(user: User, memberships: list[Membership], amr: str) -> dict:
    """One school: sign straight in. Several: return the list so the user picks one.
    Only memberships this sign-in method may open are offered (an SMS code opens parent roles only)."""
    linked, memberships = memberships, [m for m in memberships if can_open(user, m, amr)]
    if not memberships:
        if linked and amr != "otp":
            raise HTTPException(403, "Use “Forgot password” to confirm your phone and choose your own password")
        raise HTTPException(403, "Staff sign in with their password" if amr == "otp"
                            else "This account is not linked to any school")
    out = {"user": {"id": user.id, "full_name": user.full_name, "phone": user.phone, "email": user.email},
           "memberships": [_membership_out(m) for m in memberships]}
    if len(memberships) == 1:
        m = memberships[0]
        out["token"] = make_token(user, m.id, _lifetime(m.role), amr=amr)
        out["active"] = _membership_out(m)
    else:  # short-lived token that can only be exchanged at /use/{membership_id}
        out["pick_token"] = make_token(user, None, timedelta(minutes=15), scope="pick", amr=amr)
    return out


def _password_session(db: Session, user: User) -> dict:
    """After a correct password: straight in, or a two-step challenge when the account has it on."""
    memberships = [m for m in user.memberships if m.is_active]
    if not memberships:
        raise HTTPException(403, "This account is not linked to any school")
    if mfa_enabled(db, user.id) and any(m.role in STAFF for m in memberships):
        return {"mfa_required": True, "mfa_token": make_token(user, None, timedelta(minutes=5), scope="mfa")}
    return _session(user, memberships, "pwd")


class SignupIn(BaseModel):
    school_name: str = Field(min_length=3, max_length=200)
    kind: str = Field("private", pattern="^(private|public)$")
    levels: list[str] = ["pre_primary", "primary", "junior"]
    county: str | None = None
    full_name: str = Field(min_length=2)
    phone: str
    email: str | None = None
    password: str = Field(min_length=8)
    agent_code: str | None = Field(None, max_length=20)  # the ElimuBora agent who brought the school, if any
    plan: str = Field("core", pattern="^(free|core|complete)$")
    source: str | None = Field(None, max_length=120)  # where the website first saw this visitor come from


def had_trial(db: Session, phone: str, email: str | None, user: User | None) -> bool:
    """One free trial per person: a school already opened with this phone or email, or headed by this
    account, has had it. A second school starts on its plan straight away (Avinaya can still give a trial)."""
    same = [Tenant.phone == phone] + ([func.lower(Tenant.email) == email] if email else [])
    if user is not None:
        same.append(Tenant.id.in_(select(Membership.tenant_id).where(Membership.user_id == user.id,
                                                                     Membership.role == "director")))
    return db.scalar(select(Tenant.id).where(or_(*same), Tenant.trial_ends_on.is_not(None)).limit(1)) is not None


def create_school(db: Session, body: SignupIn, agent=None, trusted: bool = False) -> tuple[User, Membership, Tenant]:
    """A new school with its director, calendar, grades, vote heads and rubrics. Flushes; the caller commits.
    agent: a PlatformUser to credit (agent-assisted signup) — else body.agent_code is looked up.
    trusted: opened by an Avinaya admin, so an existing account is made head without its password."""
    from ..models import AgentLead, AgentSchool, PlatformUser
    if agent is None and body.agent_code:
        agent = db.scalar(select(PlatformUser).where(func.upper(PlatformUser.agent_code) == body.agent_code.strip()
                                                     .upper(), PlatformUser.role == "agent", PlatformUser.is_active))
        if agent is None:
            raise HTTPException(422, "Unknown agent code; check it with your agent or leave it blank")
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Enter a valid Kenyan phone number")
    email = body.email.strip().lower() if body.email else None
    user = db.scalar(select(User).where(or_(User.phone == phone, User.email == email) if email else User.phone == phone))
    key = f"login:{(user.phone if user else None) or phone}"
    if not trusted:
        throttle.check(key)
    if not trusted and user and user.password_hash and not verify_password(body.password, user.password_hash):
        throttle.fail(key)  # guessing here counts like guessing at the sign-in page
        raise HTTPException(409, "That phone or email already has an account; sign in with its password")
    slug_base = re.sub(r"[^a-z0-9]+", "-", body.school_name.lower()).strip("-")[:60] or "school"
    slug, n = slug_base, 1
    while db.scalar(select(Tenant.id).where(Tenant.slug == slug)):
        n += 1
        slug = f"{slug_base}-{n}"
    # A school that asked for a demo first: its lead is closed as signed, and the agent it was handed to is credited.
    lead = db.scalar(select(AgentLead).where(AgentLead.kind == "school", AgentLead.tenant_id.is_(None),
                                             or_(AgentLead.agent_id == agent.id, AgentLead.agent_id.is_(None)) if agent is not None else true(),
                                             or_(AgentLead.phone == phone,
                                                 func.lower(AgentLead.school_name) == body.school_name.strip().lower()))
                     .order_by(AgentLead.agent_id.is_(None), AgentLead.id.desc()).limit(1))
    if agent is None and lead is not None and lead.agent_id is not None:
        agent = db.scalar(select(PlatformUser).where(PlatformUser.id == lead.agent_id, PlatformUser.is_active))
    from .marketing import clean_source
    source = clean_source(body.source) or (lead.source if lead else None) \
        or (f"agent:{agent.agent_code.lower()}" if agent is not None and agent.agent_code else None)
    tenant = Tenant(name=body.school_name.strip(), slug=slug, kind=body.kind, county=body.county, phone=phone,
                    email=email, plan=body.plan,
                    trial_ends_on=now().date() + timedelta(days=get_settings().trial_days)
                    if get_settings().trial_days > 0 and not had_trial(db, phone, email, user) else None)
    db.add(tenant)
    db.flush()
    defaults.seed_school(db, tenant, body.levels)
    if source:
        tenant.settings = {**(tenant.settings or {}), "source": source}
    if user is None:
        user = User(full_name=body.full_name, phone=phone, email=email, password_hash=hash_password(body.password),
                    password_tenant_id=tenant.id)
        db.add(user)
        db.flush()
    elif not user.password_hash:  # e.g. a parent, who signs in by SMS: nobody has proved this is them
        user.password_hash, user.password_tenant_id = hash_password(body.password), tenant.id
    m = Membership(user_id=user.id, tenant_id=tenant.id, role="director")
    db.add(m)
    db.flush()
    audit(db, tenant.id, user.id, "school.created", "tenant", tenant.id, name=tenant.name,
          agent=agent.agent_code if agent else None)
    if agent is not None:
        db.add(AgentSchool(agent_id=agent.id, tenant_id=tenant.id, signed_on=now().date()))
    if lead is not None:
        lead.status, lead.tenant_id, lead.updated_at = "signed", tenant.id, now()
    db.flush()
    return user, m, tenant


@router.post("/signup")
def signup(body: SignupIn, request: Request, db: Session = Depends(get_db)):
    """Self-serve onboarding. A few new schools per address in 15 minutes (ELIMU_SIGNUP_LIMIT), so a script
    cannot fill the platform with made-up schools."""
    key = f"signup-ip:{request.client.host if request.client else '-'}"
    throttle.check(key)
    throttle.fail(key, get_settings().signup_limit)  # every attempt counts: past the limit the address waits
    user, m, _tenant = create_school(db, body)
    db.commit()
    db.refresh(m)
    if mfa_enabled(db, user.id):  # an existing account with two-step sign-in adds a school
        return _password_session(db, user)
    if not can_open(user, m, "pwd"):
        return _password_session(db, user)
    return _session(user, [m], "pwd")


class LoginIn(BaseModel):
    identifier: str  # phone or email
    password: str


LOGIN_FAILS_PER_ADDRESS = 60  # in 15 minutes: far more than a school's staff mistyping, far fewer than a script
_DUMMY_HASH = hash_password("not-a-real-password-elimubora")


def _dummy_check(password: str) -> bool:
    verify_password(password, _DUMMY_HASH)
    return False


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ident = body.identifier.strip().lower()
    phone = normalize_phone(ident)
    key = f"login:{phone or ident}"
    ip_key = f"login-ip:{request.client.host if request.client else '-'}"
    throttle.check(key)
    throttle.check(ip_key)
    user = db.scalar(select(User).where(User.phone == phone) if phone else select(User).where(User.email == ident))
    # a password is checked even for an unknown account, so the time taken does not tell who has one
    ok = verify_password(body.password, user.password_hash if user else None) or (user is None and _dummy_check(body.password))
    if user is None or not user.is_active or not ok:
        throttle.fail(key)
        throttle.fail(ip_key, LOGIN_FAILS_PER_ADDRESS)  # one address trying many accounts (a whole school shares one)
        raise HTTPException(401, "Wrong phone/email or password")
    throttle.clear(key)
    return _password_session(db, user)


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
    channels = ["sms"] + (["whatsapp"] if messaging.whatsapp_enabled() and messaging.whatsapp_route(db, phone, "otp")
                          else [])
    db.add(OtpCode(phone=phone, code_hash=hash_otp(phone, code), channels=",".join(channels),
                   expires_at=now() + timedelta(seconds=s.otp_ttl_seconds)))
    if known:  # don't spend SMS on numbers no school has registered
        text = f"Your ElimuBora code is {code}. It expires in {s.otp_ttl_seconds // 60} minutes. Do not share it."
        for ch in channels:
            messaging.send(db, None, phone, text, kind="otp", channel=ch, code=code)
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
    day_key = f"otp-day:{phone}"  # five wrong tries per code, and no more than a few codes' worth a day
    throttle.check(day_key)
    otp = db.scalar(select(OtpCode).where(OtpCode.phone == phone, OtpCode.used.is_(False))
                    .order_by(OtpCode.id.desc()))
    if otp is None or otp.expires_at < now():
        raise HTTPException(400, "Code expired. Request a new one.")
    if otp.attempts >= 5:
        raise HTTPException(429, "Too many wrong attempts. Request a new code.")
    if not hmac.compare_digest(otp.code_hash, hash_otp(phone, body.code.strip())):
        otp.attempts += 1
        db.commit()
        throttle.fail_code(day_key)
        raise HTTPException(400, "Wrong code")
    throttle.clear(day_key)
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
    return _session(user, memberships, "otp")


@router.get("/me")
def me(ctx: Ctx = Depends(get_ctx)):
    if ctx.support is not None:  # an Avinaya admin helping this school: one stand-in role, nothing else
        active = {"membership_id": None, "tenant_id": ctx.tenant.id, "school": ctx.tenant.name, "role": ctx.role}
        return {"user": {"id": ctx.user.id, "full_name": ctx.user.full_name, "phone": ctx.user.phone, "email": None},
                "active": active, "memberships": [active],
                "security": {"mfa_enabled": True, "signed_in_with": "support", "mfa_required": False},
                "school": {"id": ctx.tenant.id, "name": ctx.tenant.name, "kind": ctx.tenant.kind,
                           "paybill": ctx.tenant.mpesa_shortcode, **site.brand(ctx.db, ctx.tenant)},
                "billing": ctx.billing,
                "support": {"id": ctx.support.id, "reason": ctx.support.reason, "ends_at": ctx.support.ends_at}}
    return {"user": {"id": ctx.user.id, "full_name": ctx.user.full_name, "phone": ctx.user.phone,
                     "email": ctx.user.email},
            "active": _membership_out(ctx.membership),
            "memberships": [_membership_out(m) for m in ctx.user.memberships
                            if m.is_active and can_open(ctx.user, m, ctx.amr)],
            "security": {"mfa_enabled": mfa_enabled(ctx.db, ctx.user.id), "signed_in_with": ctx.amr,
                         "mfa_required": ctx.role in MFA_ROLES and bool((ctx.tenant.settings or {}).get("require_mfa"))},
            "school": {"id": ctx.tenant.id, "name": ctx.tenant.name, "kind": ctx.tenant.kind,
                       "paybill": ctx.tenant.mpesa_shortcode, **site.brand(ctx.db, ctx.tenant)},
            "billing": ctx.billing if ctx.role not in ("parent", "learner") else {"features": ctx.billing["features"]}}


@router.post("/use/{membership_id}")
def use_membership(membership_id: int, user: User = Depends(get_user), payload: dict = Depends(get_payload),
                   db: Session = Depends(get_db)):
    """Pick a school after login, or switch school/role later, without signing in again. The new token keeps
    the original sign-in method, so a parent's SMS session cannot switch into a staff role."""
    m = next((m for m in user.memberships if m.id == membership_id and m.is_active), None)
    if m is None:
        raise HTTPException(404, "Membership not found")
    amr = payload.get("amr")
    check_sign_in(db, user, m, amr)
    return {"token": make_token(user, m.id, _lifetime(m.role), amr=amr), "active": _membership_out(m)}
