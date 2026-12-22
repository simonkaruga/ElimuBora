"""The signed-in person's own security: two-step sign-in, password change and reset, school-wide MFA rule."""
import hmac
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import MFA_ROLES, STAFF, Ctx, _user, get_ctx, get_user, mfa_enabled, require
from ..models import OtpCode, User, UserMfa
from ..security import (decode_token, hash_otp, hash_password, hash_recovery, make_token, new_otp, new_recovery_codes,
                        new_totp_secret, otpauth_uri, totp_match, verify_password)
from ..services import messaging, throttle
from ..util import audit, normalize_phone, now
from .auth import _lifetime, _membership_out, _session

router = APIRouter(prefix="/api/auth", tags=["account"])
MIN_PASSWORD = 8


def _check_mfa_code(db: Session, user_id: int, code: str) -> bool:
    """An authenticator code or an unused recovery code. Recovery codes are used up. Wrong codes count per
    account per day wherever they are entered (sign-in, password reset, the partner portal), raising 429."""
    day_key = f"mfa-day:{user_id}"
    throttle.check(day_key)
    if not _mfa_code_ok(db, user_id, code):
        throttle.fail_code(day_key)
        return False
    return True


def _mfa_code_ok(db: Session, user_id: int, code: str) -> bool:
    mfa = db.scalar(select(UserMfa).where(UserMfa.user_id == user_id, UserMfa.enabled_at.is_not(None))
                    .with_for_update())
    if mfa is None:
        return False
    step = totp_match(mfa.secret, code, mfa.last_step)
    if step is not None:
        mfa.last_step = step
        return True
    h = hash_recovery(user_id, code)
    if h in (mfa.recovery_hashes or []):
        mfa.recovery_hashes = [x for x in mfa.recovery_hashes if x != h]
        return True
    return False


def _strong(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise HTTPException(422, f"Use at least {MIN_PASSWORD} characters")
    if password.lower() in ("password", "password1", "12345678", "123456789", "qwertyui", "elimubora"):
        raise HTTPException(422, "That password is too easy to guess")


# ---------------------------------------------------------------- finishing a two-step sign-in

class MfaVerifyIn(BaseModel):
    mfa_token: str
    code: str = Field(min_length=6, max_length=20)


@router.post("/mfa/verify")
def mfa_verify(body: MfaVerifyIn, db: Session = Depends(get_db)):
    try:
        payload = decode_token(body.mfa_token)
    except Exception:
        raise HTTPException(401, "That sign-in took too long. Start again.")
    if payload.get("scope") != "mfa":
        raise HTTPException(401, "Start the sign-in again")
    user = _user(db, payload)
    key = f"mfa:{user.id}"
    throttle.check(key)
    if not _check_mfa_code(db, user.id, body.code):
        db.rollback()
        throttle.fail(key, limit=5)
        raise HTTPException(401, "Wrong code")
    throttle.clear(key)
    db.commit()
    return _session(user, [m for m in user.memberships if m.is_active], "mfa")


# ---------------------------------------------------------------- setting it up

class PasswordIn(BaseModel):
    password: str


@router.get("/security")
def security(ctx: Ctx = Depends(get_ctx)):
    mfa = ctx.db.scalar(select(UserMfa).where(UserMfa.user_id == ctx.user.id))
    return {"mfa_enabled": bool(mfa and mfa.enabled_at), "enabled_at": mfa.enabled_at if mfa else None,
            "recovery_codes_left": len(mfa.recovery_hashes or []) if mfa and mfa.enabled_at else 0,
            "has_password": bool(ctx.user.password_hash),
            "phone_confirmed": ctx.user.password_tenant_id is None, "signed_in_with": ctx.amr,
            "can_use_mfa": ctx.role in STAFF,
            "school_requires_mfa": bool((ctx.tenant.settings or {}).get("require_mfa")),
            "required_for_me": ctx.role in MFA_ROLES and bool((ctx.tenant.settings or {}).get("require_mfa"))}


@router.post("/mfa/setup")
def mfa_setup(body: PasswordIn, ctx: Ctx = Depends(get_ctx)):
    """Start two-step sign-in: returns the key for the authenticator app. Needs the password again, so a
    borrowed, signed-in phone cannot lock its owner out."""
    if ctx.role not in STAFF:
        raise HTTPException(403, "Two-step sign-in is for staff accounts")
    if not verify_password(body.password, ctx.user.password_hash):
        raise HTTPException(400, "Wrong password")  # not 401: they are signed in, only this answer is wrong
    if ctx.user.password_tenant_id is not None:
        raise HTTPException(409, "Confirm your phone first")
    mfa = ctx.db.scalar(select(UserMfa).where(UserMfa.user_id == ctx.user.id))
    if mfa and mfa.enabled_at:
        raise HTTPException(409, "Two-step sign-in is already on")
    if mfa is None:
        mfa = UserMfa(user_id=ctx.user.id, secret="", recovery_hashes=[])
        ctx.db.add(mfa)
    mfa.secret, mfa.last_step = new_totp_secret(), 0
    ctx.db.commit()
    account = ctx.user.phone or ctx.user.email or str(ctx.user.id)
    return {"secret": mfa.secret, "otpauth_uri": otpauth_uri(mfa.secret, account)}


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=20)


@router.post("/mfa/enable")
def mfa_enable(body: CodeIn, ctx: Ctx = Depends(get_ctx)):
    mfa = ctx.db.scalar(select(UserMfa).where(UserMfa.user_id == ctx.user.id).with_for_update())
    if mfa is None or not mfa.secret:
        raise HTTPException(409, "Start the set-up first")
    if mfa.enabled_at:
        raise HTTPException(409, "Two-step sign-in is already on")
    step = totp_match(mfa.secret, body.code, mfa.last_step)
    if step is None:
        raise HTTPException(422, "That code does not match. Check the phone's time is set automatically.")
    codes = new_recovery_codes()
    mfa.enabled_at, mfa.last_step = now(), step
    mfa.recovery_hashes = [hash_recovery(ctx.user.id, c) for c in codes]
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "account.mfa_enabled", "user", ctx.user.id)
    ctx.db.commit()
    # this session continues as a two-step one; other tokens of this user now need the second step
    token = make_token(ctx.user, ctx.membership.id, _lifetime(ctx.role), amr="mfa")
    return {"recovery_codes": codes, "token": token, "active": _membership_out(ctx.membership)}


class DisableIn(BaseModel):
    password: str
    code: str = Field(min_length=6, max_length=20)


@router.post("/mfa/disable")
def mfa_disable(body: DisableIn, ctx: Ctx = Depends(get_ctx)):
    if (ctx.tenant.settings or {}).get("require_mfa") and ctx.role in MFA_ROLES:
        raise HTTPException(409, "Your school requires two-step sign-in for your role")
    if not verify_password(body.password, ctx.user.password_hash):
        raise HTTPException(400, "Wrong password")
    if not _check_mfa_code(ctx.db, ctx.user.id, body.code):
        raise HTTPException(400, "Wrong code")
    ctx.db.delete(ctx.db.scalar(select(UserMfa).where(UserMfa.user_id == ctx.user.id)))
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "account.mfa_disabled", "user", ctx.user.id)
    ctx.db.commit()
    return {"mfa_enabled": False}


@router.post("/mfa/recovery-codes")
def new_codes(body: CodeIn, ctx: Ctx = Depends(get_ctx)):
    if not _check_mfa_code(ctx.db, ctx.user.id, body.code):
        raise HTTPException(400, "Wrong code")
    codes = new_recovery_codes()
    mfa = ctx.db.scalar(select(UserMfa).where(UserMfa.user_id == ctx.user.id))
    mfa.recovery_hashes = [hash_recovery(ctx.user.id, c) for c in codes]
    ctx.db.commit()
    return {"recovery_codes": codes}


# ---------------------------------------------------------------- passwords

class ChangeIn(BaseModel):
    current_password: str
    new_password: str


@router.post("/password/change")
def change_password(body: ChangeIn, ctx: Ctx = Depends(get_ctx)):
    if ctx.user.password_hash and not verify_password(body.current_password, ctx.user.password_hash):
        raise HTTPException(400, "Your current password is wrong")
    _strong(body.new_password)
    ctx.user.password_hash = hash_password(body.new_password)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "account.password_changed", "user", ctx.user.id)
    return _only_this_device(ctx)  # whoever knew the old password is signed out


def _only_this_device(ctx: Ctx) -> dict:
    """End every session of this person and give the device that asked a new one. Commits."""
    ctx.user.session_version = User.session_version + 1
    ctx.db.commit()
    ctx.db.refresh(ctx.user)
    return {"ok": True, "token": make_token(ctx.user, ctx.membership.id, _lifetime(ctx.role), amr=ctx.amr)}


@router.post("/sign-out-everywhere")
def sign_out_everywhere(ctx: Ctx = Depends(get_ctx)):
    """Sign out every other phone and computer (a lost phone, a shared computer), in every school, and in the
    partner portal. Works for staff, parents and learners."""
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "account.signed_out_everywhere", "user", ctx.user.id)
    return _only_this_device(ctx)


@router.post("/phone/request")
def phone_request(user: User = Depends(get_user), db: Session = Depends(get_db)):
    """Text a code to the signed-in person's own phone, to prove they hold it. Not scoped to a school, so the code
    never shows in a school's message log."""
    if user.password_tenant_id is None:
        raise HTTPException(409, "Your phone is already confirmed")
    s, key = get_settings(), f"V{user.phone}"
    if db.scalar(select(func.count(OtpCode.id)).where(OtpCode.phone == key, OtpCode.created_at >= now()
                                                          - timedelta(hours=1))) >= 3:
        raise HTTPException(429, "Too many codes requested. Wait an hour and try again.")
    code = new_otp()
    db.add(OtpCode(phone=key, code_hash=hash_otp(key, code), channels="sms",
                       expires_at=now() + timedelta(seconds=s.otp_ttl_seconds)))
    messaging.send(db, None, user.phone, f"Your ElimuBora code to confirm this phone is {code}. If you did "
                   "not ask for it, do not share it with anyone.", kind="otp")
    db.commit()
    return {"sent": True, **({"debug_code": code} if s.debug else {})}


class PhoneIn(BaseModel):
    code: str


@router.post("/phone/confirm")
def phone_confirm(body: PhoneIn, ctx: Ctx = Depends(get_ctx)):
    """From now on the password also opens this person's other schools and their parent account."""
    key = f"V{ctx.user.phone}"
    otp = ctx.db.scalar(select(OtpCode).where(OtpCode.phone == key, OtpCode.used.is_(False))
                        .order_by(OtpCode.id.desc()).limit(1).with_for_update())
    if otp is None or otp.expires_at < now():
        raise HTTPException(400, "Code expired. Request a new one.")
    if otp.attempts >= 5:
        raise HTTPException(429, "Too many wrong attempts. Request a new code.")
    if otp.code_hash != hash_otp(key, body.code.strip()):
        otp.attempts += 1
        ctx.db.commit()
        raise HTTPException(400, "Wrong code")
    otp.used, ctx.user.password_tenant_id = True, None
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "account.phone_confirmed", "user", ctx.user.id)
    ctx.db.commit()
    return {"ok": True}


def _reset_key(phone: str) -> str:
    return f"R{phone}"  # reset codes live beside sign-in codes but can never be used to sign in


class ResetRequestIn(BaseModel):
    phone: str


@router.post("/password/reset/request")
def reset_request(body: ResetRequestIn, db: Session = Depends(get_db)):
    """Send a reset code by SMS to a staff phone. The answer is the same whether or not the number has an
    account, so it cannot be used to find out who works where."""
    s = get_settings()
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Enter a valid Kenyan phone number")
    key = _reset_key(phone)
    recent = db.scalar(select(func.count(OtpCode.id)).where(OtpCode.phone == key,
                                                           OtpCode.created_at >= now() - timedelta(hours=1)))
    if recent >= 3:
        raise HTTPException(429, "Too many reset codes requested. Wait an hour and try again.")
    user = db.scalar(select(User).where(User.phone == phone, User.is_active))
    out = {"sent": True, "expires_in": s.otp_ttl_seconds}
    if user and user.password_hash:
        code = new_otp()
        db.add(OtpCode(phone=key, code_hash=hash_otp(key, code), channels="sms",
                       expires_at=now() + timedelta(seconds=s.otp_ttl_seconds)))
        messaging.send(db, None, phone, f"Your ElimuBora password reset code is {code}. If you did not ask for "
                       "it, ignore this message and tell your school.", kind="otp")
        if s.debug:
            out["debug_code"] = code
    db.commit()
    return out


class ResetIn(BaseModel):
    phone: str
    code: str
    new_password: str
    mfa_code: str | None = None  # needed when two-step sign-in is on, so a SIM swap alone is not enough


@router.post("/password/reset")
def reset_password(body: ResetIn, db: Session = Depends(get_db)):
    phone = normalize_phone(body.phone)
    key = _reset_key(phone or "")
    day_key = f"reset-day:{phone}"  # five wrong tries per code, and no more than a few codes' worth a day
    throttle.check(day_key)
    otp = db.scalar(select(OtpCode).where(OtpCode.phone == key, OtpCode.used.is_(False)).order_by(OtpCode.id.desc()))
    if otp is None or otp.expires_at < now():
        raise HTTPException(400, "Code expired. Request a new one.")
    if otp.attempts >= 5:
        raise HTTPException(429, "Too many wrong attempts. Request a new code.")
    if not hmac.compare_digest(otp.code_hash, hash_otp(key, body.code.strip())):
        otp.attempts += 1
        db.commit()
        throttle.fail_code(day_key)
        raise HTTPException(400, "Wrong code")
    user = db.scalar(select(User).where(User.phone == phone, User.is_active))
    if user is None:
        raise HTTPException(400, "Wrong code")
    if mfa_enabled(db, user.id):
        # asked for only after a good SMS code, so it reveals nothing to someone without the phone
        if not body.mfa_code:
            raise HTTPException(403, "Two-step sign-in is on for this account. Enter the code from your "
                                     "authenticator app (or a recovery code).")
        if not _check_mfa_code(db, user.id, body.mfa_code):
            otp.attempts += 1
            db.commit()
            raise HTTPException(401, "Wrong authenticator code")
    _strong(body.new_password)
    otp.used = True
    # the code proved they hold the phone, so this password is theirs everywhere
    user.password_hash, user.password_tenant_id = hash_password(body.new_password), None
    user.session_version = User.session_version + 1  # a reset ends every open session
    db.commit()
    throttle.clear(f"login:{phone}")
    return {"ok": True}


# ---------------------------------------------------------------- the school's rule

class RuleIn(BaseModel):
    require_mfa: bool


@router.post("/school-security")
def school_security(body: RuleIn, ctx: Ctx = Depends(require("director"))):
    """Require two-step sign-in for directors, principals and bursars. The director must have it on first,
    so they cannot lock themselves out."""
    if body.require_mfa and ctx.amr != "mfa":
        raise HTTPException(409, "Turn on two-step sign-in for your own account first")
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "require_mfa": body.require_mfa}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.mfa_rule", "tenant", ctx.tenant_id, require=body.require_mfa)
    ctx.db.commit()
    return {"require_mfa": body.require_mfa}

