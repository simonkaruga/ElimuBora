from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import Membership, Tenant, User
from .security import decode_token

bearer = HTTPBearer(auto_error=False)

ADMIN = ("director", "principal")
FINANCE = ("director", "principal", "bursar")
ACADEMIC = ("director", "principal", "deputy", "teacher")
STAFF = ("director", "principal", "deputy", "bursar", "teacher", "staff")


@dataclass
class Ctx:
    """Who is asking and in which school. Every school-owned query filters on ctx.tenant_id."""

    db: Session
    user: User
    membership: Membership
    tenant: Tenant

    @property
    def tenant_id(self) -> int:
        return self.tenant.id

    @property
    def role(self) -> str:
        return self.membership.role

    def get(self, model, obj_id: int):
        """Fetch a row by id inside this school, or 404. Never leaks another school's row."""
        obj = self.db.get(model, obj_id)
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
    return user


def get_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    """The signed-in user, before a school is chosen."""
    return _user(db, _payload(creds))


def get_ctx(creds: HTTPAuthorizationCredentials | None = Depends(bearer),
            db: Session = Depends(get_db)) -> Ctx:
    payload = _payload(creds)
    user = _user(db, payload)
    mid = payload.get("mid") if not payload.get("scope") else None
    membership = db.execute(
        select(Membership).where(Membership.id == mid, Membership.user_id == user.id, Membership.is_active)
    ).scalar_one_or_none() if mid else None
    if membership is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Choose a school first")
    return Ctx(db=db, user=user, membership=membership, tenant=membership.tenant)


def require(*roles: str):
    def checker(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        if ctx.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Needs role: {', '.join(roles)}")
        return ctx

    return checker
