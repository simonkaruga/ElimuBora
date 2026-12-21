"""Errors that happen in the browser, sent by the app itself."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import _payload, _user, bearer
from ..models import Membership
from ..services import errors, throttle

router = APIRouter(prefix="/api/errors", tags=["errors"])


class BrowserError(BaseModel):
    kind: str = Field(max_length=200)
    message: str = Field("", max_length=1000)
    page: str = Field("", max_length=500)
    stack: str = Field("", max_length=8000)


@router.post("/browser")
def browser_error(body: BrowserError, creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                  db: Session = Depends(get_db)):
    """Anyone signed in, on any plan. Only code locations are kept from the stack, never its message line."""
    payload = _payload(creds)
    user = _user(db, payload)
    key = f"errors:{user.id}"
    try:
        throttle.check(key)
    except HTTPException:
        return {"ok": True, "code": None}
    throttle.fail(key, limit=30)  # at most 30 in 15 minutes from one person
    m = db.get(Membership, payload["mid"]) if payload.get("mid") else None
    frames = [ln.strip() for ln in body.stack.split("\n") if ln.strip().startswith("at ") or "@http" in ln][:20]
    code = errors.store("browser", errors.mask(body.kind), errors.mask(body.message), errors.mask_path(body.page),
                        errors.mask_frames(frames), frames[0].split("(")[0] if frames else "",
                        m.tenant_id if m else None)
    return {"ok": True, "code": code}
