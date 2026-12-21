from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import SessionLocal, get_db, set_tenant
from .services import billing
from .models import Membership, PlatformUser, SupportSession, Tenant, User, UserMfa
from .security import decode_token

bearer = HTTPBearer(auto_error=False)

ADMIN = ("director", "principal")
FINANCE = ("director", "principal", "bursar")
ACADEMIC = ("director", "principal", "deputy", "teacher")
STAFF = ("director", "principal", "deputy", "bursar", "teacher", "staff")
# A child's marks, report cards and quiz results: the people who teach and lead. Not the gate, kitchen or drivers.
RESULTS = ("director", "principal", "deputy", "teacher")
# Searching learners by scores and balances, and early warnings: RESULTS plus the bursar (who owes what).
INSIGHT = (*RESULTS, "bursar")
MFA_ROLES = ("director", "principal", "bursar")  # who a school can require two-step sign-in for


def allowed_roles(amr: str | None) -> tuple[str, ...]:
    """Which roles a sign-in method may open. An SMS code proves the phone, not the person: parents only.
    Tokens from before this rule carry no amr and are treated the same way, so staff sign in again once."""
    if amr in ("pwd", "mfa"):
        return (*STAFF, "parent")
    if amr == "pin":
        return ("learner",)
    return ("parent",)


def mfa_enabled(db: Session, user_id: int) -> bool:
    return db.scalar(select(UserMfa.id).where(UserMfa.user_id == user_id, UserMfa.enabled_at.is_not(None))) \
        is not None


def can_open(user: User, m: Membership, amr: str | None) -> bool:
    """Whether this sign-in may use a membership. A password chosen before anyone proved they hold the phone
    (User.password_tenant_id) opens staff roles in the school that set it, and nothing else."""
    if m.role not in allowed_roles(amr):
        return False
    return amr not in ("pwd", "mfa") or user.password_tenant_id is None or \
        (m.tenant_id == user.password_tenant_id and m.role in STAFF)


def check_sign_in(db: Session, user: User, m: Membership, amr: str | None) -> None:
    """Refuse a membership the sign-in method cannot open. Raises 403."""
    if m.role not in allowed_roles(amr):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign in with your password to use this role")
    if not can_open(user, m, amr):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Confirm your phone under My account first")
    if m.role in STAFF and amr != "mfa" and mfa_enabled(db, user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Two-step sign-in is on for this account; sign in again")


@dataclass
class Ctx:
    """Who is asking and in which school. Every school-owned query filters on ctx.tenant_id."""

    db: Session
    user: User
    membership: Membership
    tenant: Tenant
    amr: str | None = None
    background: bool = False  # running inside the job worker
    job_id: int | None = None  # which job, when in the background
    billing: dict | None = None  # the school's standing with ElimuBora (services.billing.state)
    support: object | None = None  # the SupportSession, when an Avinaya admin is looking in

    @property
    def tenant_id(self) -> int:
        return self.tenant.id

    @property
    def role(self) -> str:
        return self.membership.role

    def get(self, model, obj_id: int, lock: bool = False):
        """Fetch a row by id inside this school, or 404. Never leaks another school's row.
        lock: hold the row until commit and read it afresh. Use it before checking a status and then acting on it,
        so a double click or two people at once cannot both pass the check."""
        obj = self.db.get(model, obj_id, with_for_update={"of": model} if lock else None, populate_existing=lock)
        if obj is None or getattr(obj, "tenant_id", None) != self.tenant_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"{model.__name__} not found")
        return obj


def _payload(creds: HTTPAuthorizationCredentials | None) -> dict:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    try:
        return decode_token(creds.credentials)
    except Exception:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired, sign in again")


def _user(db: Session, payload: dict) -> User:
    user = db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account disabled")
    if payload.get("sv", 0) != user.session_version:  # signed out everywhere, or the password changed since
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "You were signed out. Sign in again")
    return user


def get_payload(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    return _payload(creds)


def get_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    """The signed-in user, before a school is chosen. Platform and half-finished two-step tokens do not count."""
    payload = _payload(creds)
    if payload.get("scope") not in (None, "pick"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    return _user(db, payload)


# Pages a support session never opens: whole-school downloads, and the support log the school keeps on it.
SUPPORT_BLOCKED = ("/api/export", "/api/setup/support", "/api/setup/payout-keys")


def support_allowed(t: Tenant) -> bool:
    """Whether the school lets Avinaya open support sessions (on unless it switched it off)."""
    return (t.settings or {}).get("support_access") is not False


def _note_page(sid: int, path: str) -> None:
    """Add a page to the support session's list, in its own transaction so a read-only request stays one."""
    with SessionLocal() as s:
        ss = s.get(SupportSession, sid, with_for_update=True)
        if ss is not None and len(ss.pages or []) < 200 and (not ss.pages or ss.pages[-1] != path):
            ss.pages = [*(ss.pages or []), path]
            s.commit()


def _support_ctx(request: Request, db: Session, payload: dict) -> Ctx:
    """An Avinaya admin helping a school: read-only, until the session ends, and only while the admin's own
    account is still an active admin. Every page opened is listed for the school to see."""
    from .util import now
    user = _user(db, payload)
    pu = db.scalar(select(PlatformUser).where(PlatformUser.user_id == user.id, PlatformUser.is_active,
                                              PlatformUser.role == "admin"))
    ss = db.get(SupportSession, int(payload.get("sid") or 0))
    if pu is None or ss is None or ss.user_id != user.id or ss.ended_at is not None or ss.ends_at <= now():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This support session has ended")
    tenant = db.get(Tenant, ss.tenant_id)
    if tenant is None or not support_allowed(tenant):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This school has switched off support access")
    if request.method not in ("GET", "HEAD"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "A support session can look but not change anything")
    if request.url.path.startswith(SUPPORT_BLOCKED):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not in a support session")
    _note_page(ss.id, request.url.path)
    # a stand-in membership that is never saved: no tenant relationship, so nothing cascades into the session
    membership = Membership(user_id=user.id, tenant_id=tenant.id, role="principal", is_active=True)
    request.state.school_id = tenant.id
    set_tenant(db, tenant.id)
    standing = billing.enforce(db, tenant, "principal", request.method, request.url.path)
    ctx = Ctx(db=db, user=user, membership=membership, tenant=tenant, amr="support", billing=standing)
    ctx.support = ss
    return ctx


def get_ctx(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer),
            db: Session = Depends(get_db)) -> Ctx:
    payload = _payload(creds)
    if payload.get("scope") == "support":
        return _support_ctx(request, db, payload)
    user = _user(db, payload)
    mid = payload.get("mid") if not payload.get("scope") else None
    membership = db.execute(
        select(Membership).where(Membership.id == mid, Membership.user_id == user.id, Membership.is_active)
    ).scalar_one_or_none() if mid else None
    if membership is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Choose a school first")
    amr = payload.get("amr")
    check_sign_in(db, user, membership, amr)
    tenant = membership.tenant
    if (membership.role in MFA_ROLES and (tenant.settings or {}).get("require_mfa") and amr != "mfa"
            and not request.url.path.startswith("/api/auth/")):
        # the school requires two-step sign-in for this role: only the account pages work until it is set up
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your school requires two-step sign-in. "
                                                       "Set it up under My account first.")
    request.state.school_id = tenant.id  # for the error log
    set_tenant(db, tenant.id)  # row-level security: from here on this session sees only this school
    standing = billing.enforce(db, tenant, membership.role, request.method, request.url.path)  # 402 if not in plan
    return Ctx(db=db, user=user, membership=membership, tenant=tenant, amr=amr, billing=standing)


DUTIES = {
    "nurse": "School nurse: the sick bay and learners' health records",
    "office": "School office: the learner register and the KEMIS export",
}


def has_duty(ctx: "Ctx", duty: str) -> bool:
    """A general staff login holding this duty. Leaders and teachers are checked by role, not by duty."""
    m = ctx.membership
    return ctx.role == "staff" and m is not None and duty in (getattr(m, "duties", None) or [])


HEALTH_READERS = ("director", "principal", "deputy", "teacher")  # teachers: allergies on a trip, a seizure in class


def sees_health(ctx: "Ctx") -> bool:
    """Learners' medical notes: leaders, teachers and the nurse. Not the bursar, the gate, the kitchen or drivers."""
    return ctx.role in HEALTH_READERS or has_duty(ctx, "nurse")


def private(ctx: "Ctx", d: dict) -> dict:
    """Hide health details from roles that do not need them."""
    if "medical_notes" in d and not sees_health(ctx):
        d["medical_notes"] = None
        d["medical_hidden"] = True
    return d


def require_duty(roles: tuple[str, ...], duty: str):
    """These roles, or a staff login the head gave this duty (privacy: not every staff login sees everything)."""
    def checker(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        if ctx.role not in roles and not has_duty(ctx, duty):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Needs role: {', '.join(roles)}, or the {duty} duty")
        return ctx

    return checker


def require(*roles: str):
    def checker(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        if ctx.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Needs role: {', '.join(roles)}")
        return ctx

    return checker
