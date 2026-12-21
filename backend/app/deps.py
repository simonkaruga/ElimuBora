from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db, set_tenant
from .services import billing
from .models import Membership, Tenant, User, UserMfa
from .security import decode_token

bearer = HTTPBearer(auto_error=False)

ADMIN = ("director", "principal")
FINANCE = ("director", "principal", "bursar")
ACADEMIC = ("director", "principal", "deputy", "teacher")
STAFF = ("director", "principal", "deputy", "bursar", "teacher", "staff")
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


def get_ctx(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer),
            db: Session = Depends(get_db)) -> Ctx:
    payload = _payload(creds)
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


def require(*roles: str):
    def checker(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        if ctx.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Needs role: {', '.join(roles)}")
        return ctx

    return checker
