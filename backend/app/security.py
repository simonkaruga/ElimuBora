import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import datetime, timedelta, timezone

import jwt
from passlib.context import CryptContext

from .config import get_settings

pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd.hash(password)


def verify_password(password: str, hashed: str | None) -> bool:
    return bool(hashed) and pwd.verify(password, hashed)


def make_token(user, membership_id: int | None, lifetime: timedelta, scope: str | None = None,
               amr: str | None = None) -> str:
    """The token carries the user's session_version (sv): raising that number signs out every device.
    amr says how the person proved who they are: pwd, mfa (password + authenticator), otp (SMS code), pin
    (learner). deps.allowed_roles() decides which roles each may open."""
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user.id), "sv": user.session_version or 0, "mid": membership_id, "iat": now, "exp": now + lifetime}
    if scope:  # e.g. "platform", "pick", "mfa": such a token never opens a school by itself
        payload["scope"] = scope
    if amr:
        payload["amr"] = amr
    return jwt.encode(payload, get_settings().secret_key, algorithm="HS256")


def decode_token(token: str) -> dict:
    return jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])


def new_otp() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_otp(phone: str, code: str) -> str:
    return hmac.new(get_settings().secret_key.encode(), f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- authenticator app codes (TOTP, RFC 6238)
TOTP_STEP = 30


def secret_matches(given: str | None, configured: str | None) -> bool:
    """Constant-time check of a shared secret from a callback address. An unset or short configured secret
    matches nothing, so a forgotten setting fails closed instead of opening the callback to anyone."""
    configured = configured or ""
    if len(configured) < 12:
        return False
    return hmac.compare_digest((given or "").encode(), configured.encode())


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _hotp(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[off:off + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_now(secret: str, at: float | None = None) -> str:
    return _hotp(secret, int((at if at is not None else time.time()) // TOTP_STEP))


def totp_match(secret: str, code: str, last_step: int, at: float | None = None) -> int | None:
    """The time step the code belongs to (one step of clock drift either way), or None. A step at or before
    last_step is refused, so a code seen over someone's shoulder cannot be replayed."""
    code = "".join(ch for ch in code if ch.isdigit())
    if len(code) != 6:
        return None
    now_step = int((at if at is not None else time.time()) // TOTP_STEP)
    for step in (now_step, now_step - 1, now_step + 1):
        if step > last_step and hmac.compare_digest(_hotp(secret, step), code):
            return step
    return None


def otpauth_uri(secret: str, account: str, issuer: str = "ElimuBora") -> str:
    from urllib.parse import quote
    return f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"


def new_recovery_codes(n: int = 10) -> list[str]:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return ["-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(2)) for _ in range(n)]


def hash_recovery(user_id: int, code: str) -> str:
    return hash_otp(f"recovery:{user_id}", code.strip().lower().replace(" ", ""))
