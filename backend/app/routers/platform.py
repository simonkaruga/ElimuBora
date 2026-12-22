"""ElimuBora's own back office: plans and billing of schools, agents and their commissions.

Platform tokens carry scope=platform and never open a school. Agents see only a summary of the schools they
brought in (name, plan, learner count, what was billed): never learner, parent or money records."""
import re
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import STAFF, Ctx, _payload, _user, bearer, mfa_enabled, require, support_allowed
from ..models import (AgentCommission, AgentLead, AgentSchool, AuditLog, Learner, Membership, PlatformInvoice, PlatformPayment, PlatformStkRequest,
                      AgentPayout, ErrorEvent, PlatformUser, SupportSession, Tenant, User, UserMfa)
from ..security import (hash_password, hash_recovery, make_token, new_recovery_codes, new_totp_secret, otpauth_uri,
                        totp_match, verify_password)
from ..services import billing, mpesa, payouts, system, throttle
from ..services.billing import COMMISSION_DAYS, PLANS, active_learners
from ..util import audit, kes, normalize_phone, now
from .account import _check_mfa_code as check_mfa_code
from .auth import SignupIn, create_school

router = APIRouter(prefix="/api/platform", tags=["platform"])
school_router = APIRouter(prefix="/api/subscription", tags=["platform"])


# ----------------------------------------------------------------------------------------------- auth

def needs_mfa(db: Session, user: User, pu: PlatformUser) -> bool:
    """An admin who must still turn on two-step sign-in before the portal opens."""
    s = get_settings()
    return pu.role == "admin" and s.platform_admin_mfa and not s.debug and not mfa_enabled(db, user.id)


def platform_user(*roles: str, setup: bool = False):
    """setup=True: also for an admin who has not turned on two-step sign-in yet (the set-up screen only)."""
    def dep(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)):
        payload = _payload(creds)
        if payload.get("scope") != "platform":
            raise HTTPException(403, "Sign in to the partner portal")
        user = _user(db, payload)
        pu = db.scalar(select(PlatformUser).where(PlatformUser.user_id == user.id, PlatformUser.is_active))
        if pu is None or (roles and pu.role not in roles):
            raise HTTPException(403, "Not allowed")
        if not setup and needs_mfa(db, user, pu):
            raise HTTPException(403, "Turn on two-step sign-in to use the partner portal")
        return db, user, pu
    return dep


class LoginIn(BaseModel):
    identifier: str
    password: str
    code: str | None = Field(None, max_length=20)  # when the account has two-step sign-in on


def _me(db: Session, user: User, pu: PlatformUser) -> dict:
    return {"id": pu.id, "user_id": user.id, "full_name": user.full_name, "phone": user.phone, "role": pu.role,
            "agent_code": pu.agent_code, "commission_pct": pu.commission_pct, "county": pu.county,
            "mfa": mfa_enabled(db, user.id), "mfa_required": needs_mfa(db, user, pu)}


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    ident = body.identifier.strip().lower()
    phone = normalize_phone(ident)
    key = f"platform:{phone or ident}"
    throttle.check(key)
    user = db.scalar(select(User).where(User.phone == phone) if phone else select(User).where(User.email == ident))
    pu = db.scalar(select(PlatformUser).where(PlatformUser.user_id == user.id, PlatformUser.is_active)) \
        if user and user.is_active else None
    if pu is None or not verify_password(body.password, user.password_hash):
        throttle.fail(key)
        raise HTTPException(401, "Wrong phone/email or password")
    if mfa_enabled(db, user.id):
        if not body.code:
            return {"mfa_required": True}
        if not check_mfa_code(db, user.id, body.code):
            db.rollback()
            throttle.fail(key)
            raise HTTPException(401, "Wrong code")
        db.commit()
    throttle.clear(key)
    if user.password_tenant_id is not None:  # a school chose this password, not this person
        raise HTTPException(403, "Use “Forgot password” on the school sign-in page to choose your own password first")
    return {"token": make_token(user, None, timedelta(hours=12), scope="platform"), "me": _me(db, user, pu)}


@router.get("/me")
def me(who=Depends(platform_user(setup=True))):
    db, user, pu = who
    return _me(db, user, pu)


class MfaSetupIn(BaseModel):
    password: str


class MfaCodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=20)


@router.post("/mfa/setup")
def mfa_setup(body: MfaSetupIn, who=Depends(platform_user(setup=True))):
    """Start two-step sign-in for a portal account: the key for the authenticator app. Asks for the password again."""
    db, user, _pu = who
    key = f"platform-mfa:{user.id}"
    throttle.check(key)
    if not verify_password(body.password, user.password_hash):
        throttle.fail(key)
        raise HTTPException(400, "Wrong password")
    mfa = db.scalar(select(UserMfa).where(UserMfa.user_id == user.id).with_for_update())
    if mfa and mfa.enabled_at:
        raise HTTPException(409, "Two-step sign-in is already on")
    if mfa is None:
        mfa = UserMfa(user_id=user.id, secret="", recovery_hashes=[])
        db.add(mfa)
    mfa.secret, mfa.last_step = new_totp_secret(), 0
    db.commit()
    return {"secret": mfa.secret, "otpauth_uri": otpauth_uri(mfa.secret, user.phone or user.email or str(user.id))}


@router.post("/mfa/enable")
def mfa_enable(body: MfaCodeIn, who=Depends(platform_user(setup=True))):
    db, user, pu = who
    key = f"platform-mfa:{user.id}"
    throttle.check(key)
    mfa = db.scalar(select(UserMfa).where(UserMfa.user_id == user.id).with_for_update())
    if mfa is None or not mfa.secret:
        raise HTTPException(409, "Start the set-up first")
    if mfa.enabled_at:
        raise HTTPException(409, "Two-step sign-in is already on")
    step = totp_match(mfa.secret, body.code, mfa.last_step)
    if step is None:
        db.rollback()
        throttle.fail(key)
        raise HTTPException(422, "That code does not match. Check the phone's time is set automatically.")
    throttle.clear(key)
    codes = new_recovery_codes()
    mfa.enabled_at, mfa.last_step = now(), step
    mfa.recovery_hashes = [hash_recovery(user.id, c) for c in codes]
    db.commit()
    return {"recovery_codes": codes, "me": _me(db, user, pu)}


# ----------------------------------------------------------------------------------------------- billing

def _invoice(inv: PlatformInvoice, school: str | None = None) -> dict:
    return {"id": inv.id, "number": inv.number, "tenant_id": inv.tenant_id, "school": school, "period": inv.period,
            "plan": inv.plan, "learners": inv.learners, "rate_cents": inv.rate_cents, "amount_cents": inv.amount_cents,
            "issued_on": inv.issued_on, "due_on": inv.due_on, "status": inv.status, "paid_on": inv.paid_on,
            "reference": inv.reference, "kind": inv.kind, "paid_cents": inv.paid_cents,
            "left_cents": inv.amount_cents - inv.paid_cents if inv.status == "unpaid" else 0, "overdue": inv.status == "unpaid" and inv.due_on < date.today()}


# ----------------------------------------------------------------------------------------------- admin

@router.get("/overview")
def overview(who=Depends(platform_user("admin"))):
    db = who[0]
    tenants = list(db.scalars(select(Tenant)))
    learners = dict(db.execute(select(Learner.tenant_id, func.count()).where(Learner.status == "active")
                               .group_by(Learner.tenant_id)).all())
    year_ago = date.today() - timedelta(days=365)
    paid_by = {tid for (tid,) in db.execute(select(PlatformInvoice.tenant_id).where(
        PlatformInvoice.status == "paid", PlatformInvoice.paid_on >= year_ago).distinct())}
    churned = [t for t in tenants if (t.settings or {}).get("platform_status") == "churned"]
    paying = len(paid_by)
    by_plan = {p: sum(1 for t in tenants if t.plan == p) for p in PLANS}
    unpaid = int(db.scalar(select(func.coalesce(func.sum(PlatformInvoice.amount_cents - PlatformInvoice.paid_cents), 0))
                           .where(PlatformInvoice.status == "unpaid", PlatformInvoice.kind != billing.YEAR)) or 0)
    collected = int(db.scalar(select(func.coalesce(func.sum(PlatformInvoice.amount_cents), 0))
                              .where(PlatformInvoice.status == "paid", PlatformInvoice.paid_on >= year_ago)) or 0)
    due_comm = int(db.scalar(select(func.coalesce(func.sum(AgentCommission.amount_cents), 0))
                             .where(AgentCommission.status == "due")) or 0)
    # where schools come from: the first part of each recorded source (agent, facebook, school_site, …)
    def channel(src: str | None) -> str:
        if not src:
            return "direct"
        head = src.split(":", 1)
        return head[1].split("/")[0] if head[0] == "utm" and len(head) > 1 else head[0]
    sources: dict[str, dict] = {}
    for (src,) in db.execute(select(AgentLead.source).where(AgentLead.kind == "school")):
        sources.setdefault(channel(src), {"leads": 0, "schools": 0, "paying": 0})["leads"] += 1
    for t in tenants:
        row = sources.setdefault(channel((t.settings or {}).get("source")), {"leads": 0, "schools": 0, "paying": 0})
        row["schools"] += 1
        row["paying"] += t.id in paid_by
    # long unpaid: a person calls them (billing never suspends a school by itself)
    cfg = get_settings()
    late = date.today() - timedelta(days=cfg.grace_days + cfg.followup_after_locked_days)
    late_ids = set(db.scalars(select(PlatformInvoice.tenant_id).where(PlatformInvoice.status == "unpaid",
                                                                      PlatformInvoice.due_on <= late).distinct()))
    to_call = []
    for t in tenants:
        if t.id in late_ids and (t.settings or {}).get("platform_status") not in ("suspended", "churned"):
            st = billing.state(db, t)
            to_call.append({"id": t.id, "name": t.name, "slug": t.slug, "phone": t.phone,
                            "contacts": billing.billing_contacts(db, t), "unpaid_cents": st["unpaid_cents"],
                            "locked_days": st["locked_days"]})
    to_call.sort(key=lambda r: -r["locked_days"])
    new_leads = int(db.scalar(select(func.count()).select_from(AgentLead).where(
        AgentLead.agent_id.is_(None), AgentLead.status == "prospect", AgentLead.tenant_id.is_(None))) or 0)
    return {"schools": len(tenants), "learners": int(sum(learners.values())), "paying_schools": paying,
            "new_leads": new_leads, "to_call": to_call,
            "sources": sorted(({"channel": k, **v} for k, v in sources.items()), key=lambda r: (-r["schools"], -r["leads"])),
            "by_plan": by_plan, "churned": len(churned),
            "churn_pct": round(100 * len(churned) / (paying + len(churned)), 1) if paying + len(churned) else 0.0,
            "unmatched_payments": int(db.scalar(select(func.count()).select_from(PlatformPayment)
                                                .where(PlatformPayment.tenant_id.is_(None))) or 0),
            "unpaid_cents": unpaid, "collected_12m_cents": collected, "commissions_due_cents": due_comm,
            "gate": {"paying_target": 20, "churn_target_pct": 2.0},
            "agents": int(db.scalar(select(func.count()).where(PlatformUser.role == "agent",
                                                               PlatformUser.is_active)) or 0)}


@router.get("/system")
def system_overview(request: Request, who=Depends(platform_user("admin"))):
    """Is the service healthy: configuration, worker, backups, errors, file space."""
    return system.overview(who[0], getattr(request.app.state, "rls", "unknown"))


@router.get("/errors")
def list_errors(resolved: bool = False, who=Depends(platform_user("admin"))):
    db = who[0]
    rows = db.scalars(select(ErrorEvent).where(ErrorEvent.resolved_at.is_not(None) if resolved
                                               else ErrorEvent.resolved_at.is_(None))
                      .order_by(ErrorEvent.last_seen.desc()).limit(100)).all()
    names = dict(db.execute(select(Tenant.id, Tenant.name).where(
        Tenant.id.in_({e.school_id for e in rows if e.school_id} or [0]))).all())
    return [{"id": e.id, "code": e.fingerprint[:8].upper(), "source": e.source, "kind": e.kind, "message": e.message,
             "place": e.place, "trace": e.trace, "count": e.count, "school": names.get(e.school_id),
             "release": e.release, "first_seen": e.first_seen, "last_seen": e.last_seen,
             "resolved_at": e.resolved_at} for e in rows]


@router.post("/errors/{error_id}/resolve")
def resolve_error(error_id: int, who=Depends(platform_user("admin"))):
    """Mark as dealt with. If it happens again it reopens and alerts again."""
    db = who[0]
    e = db.get(ErrorEvent, error_id)
    if e is None:
        raise HTTPException(404, "Error not found")
    e.resolved_at = now()
    db.commit()
    return {"ok": True}


@router.get("/schools")
def schools(who=Depends(platform_user("admin"))):
    db = who[0]
    learners = dict(db.execute(select(Learner.tenant_id, func.count()).where(Learner.status == "active")
                               .group_by(Learner.tenant_id)).all())
    agents = {a.tenant_id: a for a in db.scalars(select(AgentSchool))}
    codes = {p.id: p.agent_code for p in db.scalars(select(PlatformUser))}
    out = []
    for t in db.scalars(select(Tenant).order_by(Tenant.created_at.desc())):
        a = agents.get(t.id)
        n = int(learners.get(t.id, 0))
        st = billing.state(db, t)
        out.append({"id": t.id, "name": t.name, "slug": t.slug, "county": t.county, "kind": t.kind, "plan": t.plan,
                    "status": (t.settings or {}).get("platform_status", "active"), "learners": n,
                    "term_value_cents": n * PLANS.get(t.plan, PLANS["core"])["rate_cents"],
                    "billing_status": st["status"], "trial_ends_on": st["trial_ends_on"], "locked_days": st["locked_days"],
                    "staff_blocked": st["staff_blocked"],
                    "pending_plan": t.pending_plan, "storage_limit_mb": t.storage_limit_mb, "unpaid_cents": st["unpaid_cents"], "agent": codes.get(a.agent_id) if a else None,
                    "annual_discount_pct": (t.settings or {}).get("annual_discount_pct"),
                    "default_discount_pct": get_settings().annual_discount_pct,
                    "paid_ahead": ((t.settings or {}).get("prepaid") or {}).get("terms_left", 0),
                    "source": (t.settings or {}).get("source"), "signed_on": a.signed_on if a else t.created_at.date(), "created_at": t.created_at})
    return out


class SchoolPatch(BaseModel):
    plan: str | None = Field(None, pattern="^(free|core|complete)$")
    status: str | None = Field(None, pattern="^(active|suspended|churned)$")
    storage_limit_mb: int | None = Field(None, ge=0, le=2_000_000)  # null: back to the plan's figure
    trial_ends_on: date | None = None  # extend a trial, or send null / a past date to end it
    annual_discount_pct: int | None = Field(None, ge=0, le=50)  # off for a year paid ahead; null: the default


@router.patch("/schools/{tenant_id}")
def update_school(tenant_id: int, body: SchoolPatch, who=Depends(platform_user("admin"))):
    db, user, _pu = who
    t = db.get(Tenant, tenant_id)
    if t is None:
        raise HTTPException(404, "School not found")
    if body.plan:
        t.plan, t.pending_plan = body.plan, None
    if "trial_ends_on" in body.model_fields_set:
        t.trial_ends_on = body.trial_ends_on
    if "storage_limit_mb" in body.model_fields_set:
        t.storage_limit_mb = body.storage_limit_mb
    if "annual_discount_pct" in body.model_fields_set:
        t.settings = {**(t.settings or {}), "annual_discount_pct": body.annual_discount_pct}
    if body.status:
        t.settings = {**(t.settings or {}), "platform_status": body.status}
    audit(db, t.id, user.id, "platform.school_updated", "tenant", t.id, **body.model_dump(mode="json", exclude_unset=True))
    db.commit()
    return {"id": t.id, "plan": t.plan, "trial_ends_on": t.trial_ends_on, "status": (t.settings or {}).get("platform_status", "active")}


# ----------------------------------------------------------------------------------------------- super admin
# Avinaya runs every school from here: open a school with its head, see its staff, add an administrator, help
# someone locked out, switch an account off. Every action is written to the school's activity log as platform.*

SCHOOL_ADMIN_ROLES = ("director", "principal", "deputy", "bursar")


def _school(db: Session, tenant_id: int) -> Tenant:
    t = db.get(Tenant, tenant_id)
    if t is None:
        raise HTTPException(404, "School not found")
    return t


def _temp_password() -> str:
    """Read out over the phone, so no letters that look alike. The person chooses their own after confirming
    their phone, because the account is marked as having a password someone else chose."""
    import secrets
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))


class NewSchoolIn(BaseModel):
    school_name: str = Field(min_length=3, max_length=200)
    kind: str = Field("private", pattern="^(private|public)$")
    levels: list[str] = ["pre_primary", "primary", "junior"]
    county: str | None = Field(None, max_length=80)
    plan: str = Field("core", pattern="^(free|core|complete)$")
    head_name: str = Field(min_length=2, max_length=120)
    head_phone: str
    head_email: str | None = Field(None, max_length=200)


@router.post("/schools")
def open_school(body: NewSchoolIn, who=Depends(platform_user("admin"))):
    """Open a school on behalf of its head. Returns a one-time password to give them by phone."""
    db, user, _pu = who
    temp = _temp_password()
    existing = db.scalar(select(User).where(User.phone == normalize_phone(body.head_phone)))
    head, _m, tenant = create_school(db, SignupIn(
        school_name=body.school_name, kind=body.kind, levels=body.levels, county=body.county, full_name=body.head_name,
        phone=body.head_phone, email=body.head_email, password=temp, plan=body.plan), trusted=True)
    audit(db, tenant.id, user.id, "platform.school_opened", "tenant", tenant.id, by=user.full_name, head=head.phone)
    db.commit()
    keeps = bool(existing is not None and existing.password_hash)  # create_school leaves an existing password alone
    return {"id": tenant.id, "name": tenant.name, "slug": tenant.slug, "head_phone": head.phone,
            "temp_password": None if keeps else temp, "own_password": keeps}


@router.get("/schools/{tenant_id}")
def school_detail(tenant_id: int, who=Depends(platform_user("admin"))):
    db = who[0]
    t = _school(db, tenant_id)
    st = billing.state(db, t)
    rows = db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                      .where(Membership.tenant_id == t.id, Membership.role.in_(STAFF))
                      .order_by(Membership.is_active.desc(), Membership.role, User.full_name)).all()
    mfa_on = {uid for (uid,) in db.execute(select(UserMfa.user_id).where(
        UserMfa.user_id.in_([u.id for _m, u in rows] or [0]), UserMfa.enabled_at.is_not(None)))}
    platform_ids = {uid for (uid,) in db.execute(select(PlatformUser.user_id))}
    staff = [{"membership_id": m.id, "user_id": u.id, "name": u.full_name, "phone": u.phone, "email": u.email,
              "role": m.role, "active": m.is_active and u.is_active, "two_step": u.id in mfa_on,
              "must_choose_password": u.password_tenant_id is not None, "avinaya": u.id in platform_ids} for m, u in rows]
    log = db.execute(select(AuditLog, User.full_name).outerjoin(User, User.id == AuditLog.user_id)
                     .where(AuditLog.tenant_id == t.id).order_by(AuditLog.at.desc()).limit(30)).all()
    return {"id": t.id, "name": t.name, "slug": t.slug, "county": t.county, "kind": t.kind, "plan": t.plan,
            "phone": t.phone, "email": t.email, "paybill": t.mpesa_shortcode, "created_at": t.created_at,
            "status": (t.settings or {}).get("platform_status", "active"), "billing": st,
            "learners": int(db.scalar(select(func.count()).where(Learner.tenant_id == t.id, Learner.status == "active")) or 0),
            "staff": staff, "support_allowed": support_allowed(t),
            "credit_cents": _credit(db, t.id), "year": _year(db, t),
            "annual_discount_pct": (t.settings or {}).get("annual_discount_pct"),
            "support": [_support_out(ss, name) for ss, name in db.execute(
                select(SupportSession, User.full_name).join(User, User.id == SupportSession.user_id)
                .where(SupportSession.tenant_id == t.id).order_by(SupportSession.id.desc()).limit(10)).all()],
            "activity": [{"at": a.at, "action": a.action, "by": name, "data": a.data} for a, name in log]}


def _credit(db: Session, tenant_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(PlatformPayment.unapplied_cents), 0))
                         .where(PlatformPayment.tenant_id == tenant_id, PlatformPayment.unapplied_cents > 0)) or 0)


def _support_out(ss: SupportSession, name: str | None) -> dict:
    live = ss.ended_at is None and ss.ends_at > now()
    return {"id": ss.id, "by": name, "reason": ss.reason, "started_at": ss.started_at, "ends_at": ss.ends_at,
            "ended_at": ss.ended_at, "ended_by": ss.ended_by, "live": live, "pages": ss.pages or []}


class SupportIn(BaseModel):
    reason: str = Field(min_length=5, max_length=300)
    minutes: int = Field(30, ge=5, le=120)


@router.post("/schools/{tenant_id}/support")
def start_support(tenant_id: int, body: SupportIn, who=Depends(platform_user("admin"))):
    """Look at the school's screens to help it: read-only, for at most two hours. The school sees who, why,
    when and which pages under Settings, can end it, and can switch support access off."""
    db, user, _pu = who
    t = _school(db, tenant_id)
    if not support_allowed(t):
        raise HTTPException(403, "This school has switched off support access. Ask its director to switch it on "
                                 "under Settings.")
    for old in db.scalars(select(SupportSession).where(SupportSession.tenant_id == t.id,
                                                       SupportSession.user_id == user.id,
                                                       SupportSession.ended_at.is_(None))).all():
        old.ended_at, old.ended_by = min(now(), old.ends_at), old.ended_by or "avinaya"
    ss = SupportSession(tenant_id=t.id, user_id=user.id, reason=body.reason.strip(),
                        ends_at=now() + timedelta(minutes=body.minutes), pages=[])
    db.add(ss)
    db.flush()
    audit(db, t.id, user.id, "platform.support_started", "support_session", ss.id, by=user.full_name,
          reason=ss.reason, minutes=body.minutes)
    db.commit()
    return {"id": ss.id, "ends_at": ss.ends_at, "school": t.name,
            "token": make_token(user, None, timedelta(minutes=body.minutes), scope="support", amr="support",
                                sid=ss.id)}


@router.post("/support/{session_id}/end")
def end_support(session_id: int, who=Depends(platform_user("admin"))):
    db, user, _pu = who
    ss = db.get(SupportSession, session_id)
    if ss is None:
        raise HTTPException(404, "Support session not found")
    if ss.ended_at is None:
        ss.ended_at, ss.ended_by = min(now(), ss.ends_at), "avinaya"
        audit(db, ss.tenant_id, user.id, "platform.support_ended", "support_session", ss.id, by=user.full_name,
              pages=len(ss.pages or []))
        db.commit()
    return {"ok": True}


class RefundIn(BaseModel):
    amount_cents: int = Field(gt=0)
    reference: str = Field(min_length=3, max_length=60)  # the M-Pesa or bank reference of the money sent back
    note: str | None = Field(None, max_length=200)


@router.post("/schools/{tenant_id}/refund")
def refund_credit(tenant_id: int, body: RefundIn, who=Depends(platform_user("admin"))):
    """Write down money Avinaya sent back to a school out of its credit (sent by M-Pesa or bank first). Takes
    the credit from the newest payments, so the oldest stay as they were applied."""
    db, user, _pu = who
    t = _school(db, tenant_id)
    if db.scalar(select(PlatformPayment.id).where(PlatformPayment.reference == body.reference.strip())):
        raise HTTPException(409, "That reference is already recorded")
    payments = db.scalars(select(PlatformPayment).where(PlatformPayment.tenant_id == t.id,
                                                        PlatformPayment.unapplied_cents > 0)
                          .order_by(PlatformPayment.id.desc()).with_for_update()).all()
    credit = sum(p.unapplied_cents for p in payments)
    if body.amount_cents > credit:
        raise HTTPException(409, f"The school has only {kes(credit)} credit")
    left = body.amount_cents
    for p in payments:
        take = min(left, p.unapplied_cents)
        p.unapplied_cents -= take
        left -= take
        if not left:
            break
    db.add(PlatformPayment(tenant_id=t.id, amount_cents=-body.amount_cents, unapplied_cents=0, method="refund",
                           reference=body.reference.strip(), recorded_by=user.id,
                           payer_name=(body.note or "").strip() or None))
    audit(db, t.id, user.id, "platform.credit_refunded", "tenant", t.id, by=user.full_name,
          amount=kes(body.amount_cents), reference=body.reference.strip())
    db.commit()
    return {"refunded_cents": body.amount_cents, "credit_cents": credit - body.amount_cents}


class SchoolAdminIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    phone: str
    email: str | None = Field(None, max_length=200)
    role: str = Field("principal", pattern="^(director|principal|deputy|bursar)$")


@router.post("/schools/{tenant_id}/admins")
def add_school_admin(tenant_id: int, body: SchoolAdminIn, who=Depends(platform_user("admin"))):
    """Give a school a director, principal, deputy or bursar. A new person gets a one-time password."""
    db, user, _pu = who
    t = _school(db, tenant_id)
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Enter a valid Kenyan phone number")
    person = db.scalar(select(User).where(User.phone == phone))
    temp = None
    if person is None:
        temp = _temp_password()
        person = User(full_name=body.full_name.strip(), phone=phone, email=(body.email or "").strip().lower() or None,
                      password_hash=hash_password(temp), password_tenant_id=t.id)
        db.add(person)
        db.flush()
    elif not person.password_hash:  # a parent so far: give them a first password for this school
        temp = _temp_password()
        person.password_hash, person.password_tenant_id = hash_password(temp), t.id
    m = db.scalar(select(Membership).where(Membership.user_id == person.id, Membership.tenant_id == t.id,
                                           Membership.role == body.role))
    if m is not None and m.is_active:
        raise HTTPException(409, f"{person.full_name} is already {body.role} of {t.name}")
    if m is None:
        m = Membership(user_id=person.id, tenant_id=t.id, role=body.role)
        db.add(m)
    m.is_active = True
    db.flush()
    audit(db, t.id, user.id, "platform.admin_added", "user", person.id, role=body.role, by=user.full_name)
    db.commit()
    return {"membership_id": m.id, "user_id": person.id, "name": person.full_name, "phone": person.phone,
            "role": m.role, "temp_password": temp}


def _membership(db: Session, tenant_id: int, membership_id: int) -> tuple[Membership, User]:
    m = db.get(Membership, membership_id)
    if m is None or m.tenant_id != tenant_id or m.role not in STAFF:
        raise HTTPException(404, "Staff member not found")
    return m, db.get(User, m.user_id)


@router.post("/schools/{tenant_id}/staff/{membership_id}/reset-password")
def reset_staff_password(tenant_id: int, membership_id: int, who=Depends(platform_user("admin"))):
    """For someone locked out: a one-time password, read to them by phone. They are signed out everywhere and
    must confirm their phone and choose their own password at the next sign-in."""
    db, user, _pu = who
    m, person = _membership(db, tenant_id, membership_id)
    if db.scalar(select(PlatformUser.id).where(PlatformUser.user_id == person.id)):
        raise HTTPException(403, "This is an Avinaya account: reset it on the server with python -m app.manage")
    if mfa_enabled(db, person.id):
        raise HTTPException(409, "This person uses two-step sign-in: they can reset with “Forgot password” and "
                                 "their authenticator, or use a recovery code")
    temp = _temp_password()
    person.password_hash, person.password_tenant_id = hash_password(temp), tenant_id
    person.session_version = User.session_version + 1
    throttle.clear(f"login:{person.phone}")
    audit(db, tenant_id, user.id, "platform.password_reset", "user", person.id, by=user.full_name)
    db.commit()
    return {"name": person.full_name, "phone": person.phone, "temp_password": temp}


class ActiveIn(BaseModel):
    active: bool


@router.post("/schools/{tenant_id}/staff/{membership_id}/active")
def set_staff_active(tenant_id: int, membership_id: int, body: ActiveIn, who=Depends(platform_user("admin"))):
    """Switch a staff account in this school off (it is signed out at once) or back on."""
    db, user, _pu = who
    m, person = _membership(db, tenant_id, membership_id)
    if not body.active and m.role == "director":
        others = db.scalar(select(func.count()).where(Membership.tenant_id == tenant_id, Membership.role == "director",
                                                       Membership.is_active, Membership.id != m.id))
        if not others:
            raise HTTPException(409, "This is the school's only director: add another director first")
    m.is_active = body.active
    if not body.active:
        person.session_version = User.session_version + 1
    audit(db, tenant_id, user.id, "platform.staff_" + ("activated" if body.active else "deactivated"),
          "membership", m.id, by=user.full_name)
    db.commit()
    return {"membership_id": m.id, "active": m.is_active}


@router.get("/activity")
def activity(who=Depends(platform_user("admin"))):
    """What Avinaya's people did across all schools, newest first."""
    db = who[0]
    rows = db.execute(select(AuditLog, User.full_name, Tenant.name).outerjoin(User, User.id == AuditLog.user_id)
                      .join(Tenant, Tenant.id == AuditLog.tenant_id)
                      .where(AuditLog.action.like("platform.%")).order_by(AuditLog.at.desc()).limit(200)).all()
    return [{"at": a.at, "action": a.action, "by": by, "school": school, "school_id": a.tenant_id, "data": a.data}
            for a, by, school in rows]


@router.get("/team")
def team(who=Depends(platform_user("admin"))):
    """Avinaya's platform admins. Added and removed on the server only (python -m app.manage)."""
    db = who[0]
    rows = db.execute(select(PlatformUser, User).join(User, User.id == PlatformUser.user_id)
                      .where(PlatformUser.role == "admin").order_by(PlatformUser.is_active.desc(), User.full_name)).all()
    return [{"name": u.full_name, "phone": u.phone, "active": pu.is_active, "two_step": mfa_enabled(db, u.id),
             "since": pu.created_at} for pu, u in rows]


@router.post("/invoices/generate")
def generate_invoices(who=Depends(platform_user("admin"))):
    """Bill every paying school for its current period and send due reminders, now instead of waiting for the
    worker's hourly run. Safe to run twice."""
    return billing.sweep(who[0])


@router.get("/invoices")
def list_invoices(status: str | None = None, who=Depends(platform_user("admin"))):
    db = who[0]
    q = select(PlatformInvoice, Tenant.name).join(Tenant, Tenant.id == PlatformInvoice.tenant_id)
    if status:
        q = q.where(PlatformInvoice.status == status)
    return [_invoice(i, n) for i, n in db.execute(q.order_by(PlatformInvoice.issued_on.desc(),
                                                             PlatformInvoice.id.desc()).limit(500))]


class PaidIn(BaseModel):
    reference: str | None = Field(None, max_length=60)
    paid_on: date | None = None


@router.post("/invoices/{invoice_id}/paid")
def invoice_paid(invoice_id: int, body: PaidIn, who=Depends(platform_user("admin"))):
    db, user, _pu = who
    inv = db.get(PlatformInvoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    if inv.status != "unpaid":
        raise HTTPException(409, f"Invoice is {inv.status}")
    ref = (body.reference or "").strip() or None
    _new_reference(db, ref)
    paid_on = body.paid_on or date.today()
    billing.record_payment(db, inv.tenant_id, inv.amount_cents - inv.paid_cents, "manual", reference=ref,
                           received_at=datetime.combine(paid_on, time(12), tzinfo=mpesa.EAT), recorded_by=user.id,
                           invoice=inv)
    c = db.scalar(select(AgentCommission).where(AgentCommission.invoice_id == inv.id))
    audit(db, inv.tenant_id, user.id, "platform.invoice_paid", "platform_invoice", inv.id, ref=body.reference)
    db.commit()
    return {"invoice": _invoice(inv), "commission_cents": c.amount_cents if c else 0}


@router.post("/invoices/{invoice_id}/void")
def invoice_void(invoice_id: int, who=Depends(platform_user("admin"))):
    db = who[0]
    inv = db.get(PlatformInvoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    billing.void_invoice(db, inv)
    audit(db, inv.tenant_id, who[1].id, "platform.invoice_voided", "platform_invoice", inv.id)
    db.commit()
    return _invoice(inv)


def _new_reference(db: Session, ref: str | None) -> None:
    if ref and db.scalar(select(PlatformPayment.id).where(PlatformPayment.reference == ref)):
        raise HTTPException(409, f"Payment {ref} is already recorded")


def _payment(p: PlatformPayment, school: str | None = None) -> dict:
    return {"id": p.id, "tenant_id": p.tenant_id, "school": school, "amount_cents": p.amount_cents,
            "unapplied_cents": p.unapplied_cents, "method": p.method, "reference": p.reference, "phone": p.phone,
            "bill_ref": p.bill_ref, "payer_name": p.payer_name, "received_at": p.received_at}


@router.get("/payments")
def list_payments(unmatched: bool = False, who=Depends(platform_user("admin"))):
    db = who[0]
    q = select(PlatformPayment, Tenant.name).outerjoin(Tenant, Tenant.id == PlatformPayment.tenant_id)
    if unmatched:
        q = q.where(PlatformPayment.tenant_id.is_(None))
    return [_payment(p, n) for p, n in db.execute(q.order_by(PlatformPayment.tenant_id.is_not(None),
                                                             PlatformPayment.id.desc()).limit(500))]


class PlatformPaymentIn(BaseModel):
    tenant_id: int
    amount_cents: int = Field(ge=100)
    method: str = Field("bank", pattern="^(bank|mpesa|manual)$")
    reference: str | None = Field(None, max_length=60)


@router.post("/payments")
def add_payment(body: PlatformPaymentIn, who=Depends(platform_user("admin"))):
    """Record money received outside the paybill, of any amount: oldest invoices first, the rest is credit."""
    db, user, _pu = who
    t = db.get(Tenant, body.tenant_id)
    if t is None:
        raise HTTPException(404, "School not found")
    ref = (body.reference or "").strip() or None
    _new_reference(db, ref)
    p = billing.record_payment(db, t.id, body.amount_cents, body.method, reference=ref, recorded_by=user.id)
    audit(db, t.id, user.id, "platform.payment_recorded", "platform_payment", p.id, amount=body.amount_cents, ref=ref)
    db.commit()
    return _payment(p, t.name)


class AssignIn(BaseModel):
    tenant_id: int


@router.post("/payments/{payment_id}/assign")
def assign_payment(payment_id: int, body: AssignIn, who=Depends(platform_user("admin"))):
    db, user, _pu = who
    p = db.scalar(select(PlatformPayment).where(PlatformPayment.id == payment_id).with_for_update())
    t = db.get(Tenant, body.tenant_id)
    if p is None or t is None:
        raise HTTPException(404, "Payment or school not found")
    billing.assign_payment(db, p, t.id)
    audit(db, t.id, user.id, "platform.payment_assigned", "platform_payment", p.id)
    db.commit()
    return _payment(p, t.name)


@router.post("/register-urls")
def register_urls(who=Depends(platform_user("admin"))):
    """Tell Safaricom where to report payments to ElimuBora's own paybill."""
    s = get_settings()
    if s.mpesa_env == "simulate":
        return {"simulated": True, "confirmation_url": mpesa.callback_url("c2b/confirmation").split("?")[0]}
    return mpesa.register_c2b_urls(s.platform_paybill)


class AgentIn(BaseModel):
    full_name: str = Field(min_length=2)
    phone: str
    password: str = Field(min_length=8)
    county: str | None = None
    commission_pct: float = Field(12.5, ge=10, le=15)  # the plan: 10-15% of first-year revenue


@router.get("/agents")
def list_agents(who=Depends(platform_user("admin"))):
    db = who[0]
    out = []
    for pu, u in db.execute(select(PlatformUser, User).join(User, User.id == PlatformUser.user_id)
                            .where(PlatformUser.role == "agent").order_by(User.full_name)):
        schools_n = db.scalar(select(func.count()).where(AgentSchool.agent_id == pu.id)) or 0
        due = db.scalar(select(func.coalesce(func.sum(AgentCommission.amount_cents), 0)).where(
            AgentCommission.agent_id == pu.id, AgentCommission.status == "due")) or 0
        paid = db.scalar(select(func.coalesce(func.sum(AgentCommission.amount_cents), 0)).where(
            AgentCommission.agent_id == pu.id, AgentCommission.status == "paid")) or 0
        leads = db.scalar(select(func.count()).where(AgentLead.agent_id == pu.id)) or 0
        out.append({**_me(db, u, pu), "is_active": pu.is_active, "schools": int(schools_n), "leads": int(leads),
                    "due_cents": int(due), "paid_cents": int(paid)})
    return out


@router.post("/agents")
def add_agent(body: AgentIn, who=Depends(platform_user("admin"))):
    db = who[0]
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Enter a valid Kenyan phone number")
    user = db.scalar(select(User).where(User.phone == phone))
    if user is None:
        user = User(full_name=body.full_name, phone=phone, password_hash=hash_password(body.password))
        db.add(user)
        db.flush()
    if db.scalar(select(PlatformUser.id).where(PlatformUser.user_id == user.id)):
        raise HTTPException(409, "That person is already on the platform")
    base = re.sub(r"[^A-Z]", "", body.full_name.upper())[:4] or "AGNT"
    n = int(db.scalar(select(func.count()).select_from(PlatformUser)) or 0) + 1
    code = f"{base}{n:03d}"
    while db.scalar(select(PlatformUser.id).where(PlatformUser.agent_code == code)):
        n += 1
        code = f"{base}{n:03d}"
    pu = PlatformUser(user_id=user.id, role="agent", agent_code=code, commission_pct=body.commission_pct,
                      county=body.county)
    db.add(pu)
    db.commit()
    return _me(db, user, pu)


class AgentPatch(BaseModel):
    commission_pct: float | None = Field(None, ge=10, le=15)
    is_active: bool | None = None
    county: str | None = None


@router.patch("/agents/{agent_id}")
def update_agent(agent_id: int, body: AgentPatch, who=Depends(platform_user("admin"))):
    db = who[0]
    pu = db.get(PlatformUser, agent_id)
    if pu is None or pu.role != "agent":
        raise HTTPException(404, "Agent not found")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(pu, k, v)
    db.commit()
    return {"id": pu.id, "commission_pct": pu.commission_pct, "is_active": pu.is_active, "county": pu.county}


def _commission(c: AgentCommission, school: str, number: str, agent: str | None = None, payout=None) -> dict:
    return {"id": c.id, "agent_id": c.agent_id, "agent": agent, "school": school, "invoice": number,
            "amount_cents": c.amount_cents, "status": c.status, "paid_on": c.paid_on, "created_at": c.created_at,
            "payout": payouts.agent_payout_out(payout) if payout else None}


def _latest_payouts(db: Session, ids) -> dict:
    out = {}
    for p in db.scalars(select(AgentPayout).where(AgentPayout.commission_id.in_(list(ids) or [0]))
                        .order_by(AgentPayout.id)):
        out[p.commission_id] = p  # the newest one wins
    return out


@router.get("/commissions")
def list_commissions(status: str | None = None, who=Depends(platform_user("admin"))):
    db = who[0]
    q = (select(AgentCommission, Tenant.name, PlatformInvoice.number, PlatformUser.agent_code)
         .join(Tenant, Tenant.id == AgentCommission.tenant_id)
         .join(PlatformInvoice, PlatformInvoice.id == AgentCommission.invoice_id)
         .join(PlatformUser, PlatformUser.id == AgentCommission.agent_id))
    if status:
        q = q.where(AgentCommission.status == status)
    rows = db.execute(q.order_by(AgentCommission.id.desc())).all()
    last = _latest_payouts(db, [c.id for c, *_ in rows])
    return [_commission(c, s, n, a, last.get(c.id)) for c, s, n, a in rows]


@router.post("/commissions/{commission_id}/paid")
def commission_paid(commission_id: int, who=Depends(platform_user("admin"))):
    db = who[0]
    c = db.get(AgentCommission, commission_id)
    if c is None:
        raise HTTPException(404, "Commission not found")
    if c.status == "paid":
        raise HTTPException(409, "Already paid")
    c.status, c.paid_on = "paid", date.today()
    db.commit()
    return {"id": c.id, "status": c.status, "paid_on": c.paid_on}


@router.post("/commissions/{commission_id}/pay-mpesa")
def commission_pay_mpesa(commission_id: int, who=Depends(platform_user("admin"))):
    """Send the commission to the agent's phone from Avinaya's M-Pesa B2C account."""
    db, user, _ = who
    try:
        p = payouts.pay_commission(db, commission_id, user.id)
    except payouts.PayoutError as exc:
        db.rollback()
        raise HTTPException(409, str(exc))
    return payouts.agent_payout_out(p)  # the payout row records who sent it and when (not a school's log)


class SettleIn(BaseModel):
    outcome: str = Field(pattern="^(paid|failed)$")
    receipt: str | None = Field(None, max_length=30)


@router.post("/agent-payouts/{payout_id}/settle")
def settle_agent_payout(payout_id: int, body: SettleIn, who=Depends(platform_user("admin"))):
    """For a payout whose result never came: someone checked Avinaya's M-Pesa statement."""
    db, user, _ = who
    p = db.get(AgentPayout, payout_id, with_for_update=True)
    if p is None:
        raise HTTPException(404, "Payout not found")
    try:
        payouts.resolve_agent(db, p, body.outcome, (body.receipt or "").strip().upper() or None)
    except payouts.PayoutError as exc:
        raise HTTPException(409, str(exc))
    db.commit()
    return payouts.agent_payout_out(p)


# ----------------------------------------------------------------------------------------------- agent

@router.get("/agent/schools")
def agent_schools(who=Depends(platform_user("agent"))):
    db, _u, pu = who
    out = []
    for link, t in db.execute(select(AgentSchool, Tenant).join(Tenant, Tenant.id == AgentSchool.tenant_id)
                              .where(AgentSchool.agent_id == pu.id).order_by(AgentSchool.signed_on.desc())):
        billed = db.scalar(select(func.coalesce(func.sum(PlatformInvoice.amount_cents), 0)).where(
            PlatformInvoice.tenant_id == t.id, PlatformInvoice.status != "void")) or 0
        earned = db.scalar(select(func.coalesce(func.sum(AgentCommission.amount_cents), 0)).where(
            AgentCommission.tenant_id == t.id, AgentCommission.agent_id == pu.id)) or 0
        ends = link.signed_on + timedelta(days=COMMISSION_DAYS)
        out.append({"tenant_id": t.id, "name": t.name, "county": t.county, "plan": t.plan,
                    "learners": active_learners(db, t.id), "signed_on": link.signed_on, "commission_ends": ends,
                    "earning": ends >= date.today(), "billed_cents": int(billed), "earned_cents": int(earned),
                    "status": (t.settings or {}).get("platform_status", "active")})
    return out


@router.get("/agent/commissions")
def agent_commissions(who=Depends(platform_user("agent"))):
    db, _u, pu = who
    rows = db.execute(select(AgentCommission, Tenant.name, PlatformInvoice.number)
                      .join(Tenant, Tenant.id == AgentCommission.tenant_id)
                      .join(PlatformInvoice, PlatformInvoice.id == AgentCommission.invoice_id)
                      .where(AgentCommission.agent_id == pu.id).order_by(AgentCommission.id.desc())).all()
    items = [_commission(c, s, n) for c, s, n in rows]
    return {"items": items, "due_cents": sum(i["amount_cents"] for i in items if i["status"] == "due"),
            "paid_cents": sum(i["amount_cents"] for i in items if i["status"] == "paid")}


LEAD_STATUSES = "^(prospect|demo|pilot|signed|lost)$"


class LeadIn(BaseModel):
    school_name: str = Field(min_length=3, max_length=200)
    contact_name: str | None = None
    phone: str | None = None
    county: str | None = None
    learners_estimate: int | None = Field(None, ge=0)
    status: str = Field("prospect", pattern=LEAD_STATUSES)
    notes: str | None = None


def _lead(x: AgentLead, agent: str | None = None) -> dict:
    return {"id": x.id, "kind": x.kind, "school_name": x.school_name, "contact_name": x.contact_name, "phone": x.phone,
            "county": x.county, "learners_estimate": x.learners_estimate, "status": x.status, "notes": x.notes,
            "message": x.message, "source": x.source, "agent_id": x.agent_id, "agent": agent,
            "tenant_id": x.tenant_id, "created_at": x.created_at, "updated_at": x.updated_at,
            "term_value_cents": (x.learners_estimate or 0) * PLANS["core"]["rate_cents"]}


# ---- every lead, for Avinaya: the website's demo and agent forms, and what each agent is working on

@router.get("/leads")
def all_leads(who=Depends(platform_user("admin"))):
    db, _u, _pu = who
    names = dict(db.execute(select(PlatformUser.id, User.full_name).join(User, User.id == PlatformUser.user_id)).all())
    rows = db.scalars(select(AgentLead).order_by(AgentLead.agent_id.is_not(None), AgentLead.updated_at.desc())
                      .limit(1000)).all()
    return [_lead(x, names.get(x.agent_id)) for x in rows]


class LeadPatch(BaseModel):
    status: str | None = Field(None, pattern=LEAD_STATUSES)
    notes: str | None = None
    agent_id: int | None = None
    unassign: bool = False


@router.patch("/leads/{lead_id}")
def patch_lead(lead_id: int, body: LeadPatch, who=Depends(platform_user("admin"))):
    """Change the stage or notes, or hand the lead to an agent (who is told by SMS)."""
    from ..services import messaging
    db, _u, _pu = who
    x = db.get(AgentLead, lead_id)
    if x is None:
        raise HTTPException(404, "Lead not found")
    if body.status:
        x.status = body.status
    if body.notes is not None:
        x.notes = body.notes
    if body.unassign:
        x.agent_id = None
    elif body.agent_id is not None and body.agent_id != x.agent_id:
        if x.kind != "school":
            raise HTTPException(422, "Only a school can be handed to an agent")
        agent = db.get(PlatformUser, body.agent_id)
        if agent is None or agent.role != "agent" or not agent.is_active:
            raise HTTPException(422, "Choose an active agent")
        x.agent_id = agent.id
        phone = db.scalar(select(User.phone).where(User.id == agent.user_id))
        size = f", {x.learners_estimate} learners" if x.learners_estimate else ""
        messaging.send(db, None, phone, f"ElimuBora: a new school for you: {x.school_name}{size}"
                       f"{', ' + x.county if x.county else ''}. Call {x.contact_name or 'them'} on {x.phone}. "
                       "It is in your leads in the partner portal.", kind="alert")
    x.updated_at = now()
    db.commit()
    names = dict(db.execute(select(PlatformUser.id, User.full_name).join(User, User.id == PlatformUser.user_id)).all())
    return _lead(x, names.get(x.agent_id))


@router.get("/agent/leads")
def list_leads(who=Depends(platform_user("agent"))):
    db, _u, pu = who
    return [_lead(x) for x in db.scalars(select(AgentLead).where(AgentLead.agent_id == pu.id)
                                         .order_by(AgentLead.updated_at.desc()))]


@router.post("/agent/leads")
def add_lead(body: LeadIn, who=Depends(platform_user("agent"))):
    db, _u, pu = who
    x = AgentLead(agent_id=pu.id, **body.model_dump())
    x.phone = normalize_phone(body.phone) if body.phone else None
    db.add(x)
    db.commit()
    return _lead(x)


@router.patch("/agent/leads/{lead_id}")
def update_lead(lead_id: int, body: LeadIn, who=Depends(platform_user("agent"))):
    db, _u, pu = who
    x = db.get(AgentLead, lead_id)
    if x is None or x.agent_id != pu.id:
        raise HTTPException(404, "Lead not found")
    for k, v in body.model_dump().items():
        setattr(x, k, v)
    x.phone = normalize_phone(body.phone) if body.phone else None
    x.updated_at = now()
    db.commit()
    return _lead(x)


@router.post("/agent/signup")
def agent_signup(body: SignupIn, who=Depends(platform_user("agent"))):
    """Sign a school up on its behalf. The director gets their login by SMS and can reset the password by OTP."""
    from ..services import messaging
    db, _u, pu = who
    user, _m, tenant = create_school(db, body, agent=pu)
    messaging.send(db, tenant.id, user.phone, f"Welcome to ElimuBora, {user.full_name.split()[0]}. {tenant.name} is "
                   f"set up. Sign in with {user.phone} and the password your agent gave you, then change it.",
                   kind="welcome")
    db.commit()
    return {"tenant_id": tenant.id, "name": tenant.name, "slug": tenant.slug, "plan": tenant.plan}


# ----------------------------------------------------------------------------------------------- school side

def _plan_out(code: str) -> dict:
    return {"code": code, **PLANS[code], "rate": kes(PLANS[code]["rate_cents"])}


@school_router.get("")
def subscription(ctx: Ctx = Depends(require("director", "principal", "bursar"))):
    t = ctx.tenant
    n = active_learners(ctx.db, t.id)
    invs = ctx.db.scalars(select(PlatformInvoice).where(PlatformInvoice.tenant_id == t.id)
                          .order_by(PlatformInvoice.issued_on.desc())).all()
    plan = PLANS.get(t.plan, PLANS["core"])
    return {"plan": _plan_out(t.plan if t.plan in PLANS else "core"), "plans": [_plan_out(p) for p in PLANS],
            "learners": n, "term_estimate_cents": n * plan["rate_cents"],
            "status": (t.settings or {}).get("platform_status", "active"),
            "billing": ctx.billing, "credit_cents": int(ctx.db.scalar(
                select(func.coalesce(func.sum(PlatformPayment.unapplied_cents), 0))
                .where(PlatformPayment.tenant_id == t.id)) or 0),
            "payments": [_payment(p) for p in ctx.db.scalars(select(PlatformPayment).where(
                PlatformPayment.tenant_id == t.id).order_by(PlatformPayment.id.desc()).limit(50))],
            "simulated": get_settings().mpesa_env == "simulate",
            "paybill": get_settings().platform_paybill, "account": t.slug,
            "invoices": [_invoice(i) for i in invs],
            "unpaid_cents": ctx.billing["unpaid_cents"], "year": _year(ctx.db, t)}


def _year(db: Session, t: Tenant) -> dict:
    offer = billing.open_year_offer(db, t.id)
    return {"quote": billing.year_quote(db, t), "offer": _invoice(offer) if offer else None,
            "paid_ahead": (t.settings or {}).get("prepaid") or None, "pct": billing.annual_pct(t)}


@school_router.post("/year")
def pay_a_year(ctx: Ctx = Depends(require("director"))):
    """Pay three terms at once, at the annual discount: makes (or returns) the offer invoice to pay."""
    inv = billing.offer_year(ctx.db, ctx.tenant)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "subscription.year_offered", "platform_invoice", inv.id,
          amount_cents=inv.amount_cents)
    ctx.db.commit()
    return _invoice(inv)


class PlanIn(BaseModel):
    plan: str = Field(pattern="^(free|core|complete)$")


@school_router.post("/plan")
def change_plan(body: PlanIn, ctx: Ctx = Depends(require("director"))):
    """Upgrades apply at once (this term's difference is billed now); a downgrade waits for the next term when
    this one is already billed at the higher price."""
    old = ctx.tenant.plan
    r = billing.change_plan(ctx.db, ctx.tenant, body.plan)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "subscription.plan_changed", "tenant", ctx.tenant_id,
          old=old, new=body.plan, takes_effect=r["takes_effect"])
    ctx.db.commit()
    return {"plan": _plan_out(body.plan), "takes_effect": r["takes_effect"],
            "invoice": _invoice(r["invoice"]) if r["invoice"] else None}


class PayIn(BaseModel):
    phone: str
    amount_cents: int | None = Field(None, ge=100)  # default: everything owed
    invoice_id: int | None = None  # pay this invoice first, e.g. a year-ahead offer


@school_router.post("/pay")
def pay(body: PayIn, ctx: Ctx = Depends(require("director", "principal", "bursar"))):
    """Send an M-Pesa prompt to pay ElimuBora."""
    inv = None
    if body.invoice_id is not None:
        inv = ctx.db.get(PlatformInvoice, body.invoice_id)
        if inv is None or inv.tenant_id != ctx.tenant_id or inv.status != "unpaid":
            raise HTTPException(404, "No unpaid invoice with that number")
    amount = body.amount_cents or (inv.amount_cents - inv.paid_cents if inv else ctx.billing["unpaid_cents"])
    if amount <= 0:
        raise HTTPException(409, "Nothing is owed")
    req = billing.start_stk(ctx.db, ctx.tenant, body.phone, amount, ctx.user.id, inv.id if inv else None)
    ctx.db.commit()
    return {"checkout_request_id": req.checkout_request_id, "status": req.status, "amount_cents": req.amount_cents,
            "simulated": get_settings().mpesa_env == "simulate"}


def _stk(ctx: Ctx, checkout_id: str) -> PlatformStkRequest:
    req = ctx.db.scalar(select(PlatformStkRequest).where(PlatformStkRequest.checkout_request_id == checkout_id,
                                                         PlatformStkRequest.tenant_id == ctx.tenant_id))
    if req is None:
        raise HTTPException(404, "Unknown request")
    return req


@school_router.get("/pay/{checkout_id}")
def pay_status(checkout_id: str, ctx: Ctx = Depends(require("director", "principal", "bursar"))):
    req = _stk(ctx, checkout_id)
    return {"status": req.status, "result_desc": req.result_desc}


@school_router.post("/pay/{checkout_id}/simulate")
def simulate_pay(checkout_id: str, success: bool = True,
                 ctx: Ctx = Depends(require("director", "principal", "bursar"))):
    """Stand-in for entering the PIN (mpesa_env=simulate only). Runs the real callback handler."""
    if get_settings().mpesa_env != "simulate":
        raise HTTPException(404, "Not available")
    req = _stk(ctx, checkout_id)
    mpesa.handle_stk_callback(ctx.db, mpesa.simulated_stk_callback(req, success))
    ctx.db.commit()
    return {"status": req.status, "result_desc": req.result_desc}
