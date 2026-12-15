import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AuditLog, Counter


def normalize_phone(raw: str | None) -> str | None:
    """Return a Kenyan number as 2547XXXXXXXX / 2541XXXXXXXX, or None if it is not one."""
    if not raw:
        return None
    digits = re.sub(r"\D", "", str(raw))
    if digits.startswith("254") and len(digits) == 12:
        return digits
    if digits.startswith("0") and len(digits) == 10:
        return "254" + digits[1:]
    if len(digits) == 9 and digits[0] in "71":
        return "254" + digits
    return None


def normalize_ref(raw: str | None) -> str:
    """Normalise an account reference the way parents mistype it: 'adm 0123', '123/2024', 'ADM-123'."""
    if not raw:
        return ""
    s = re.sub(r"[^A-Za-z0-9]", "", str(raw)).upper()
    s = re.sub(r"^(ADM|ADMNO|ADMISSION|NO)", "", s)
    return s.lstrip("0") or s


def next_number(db: Session, tenant_id: int, key: str) -> int:
    row = db.execute(
        select(Counter).where(Counter.tenant_id == tenant_id, Counter.key == key).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        row = Counter(tenant_id=tenant_id, key=key, value=0)
        db.add(row)
        db.flush()
    row.value += 1
    db.flush()
    return row.value


def audit(db: Session, tenant_id: int, user_id: int | None, action: str, entity: str,
          entity_id: int | None = None, **data) -> None:
    db.add(AuditLog(tenant_id=tenant_id, user_id=user_id, action=action, entity=entity,
                    entity_id=entity_id, data=jsonable(data)))


def jsonable(value):
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def now() -> datetime:
    return datetime.now(timezone.utc)


def kes(cents: int) -> str:
    return f"KES {cents / 100:,.0f}" if cents % 100 == 0 else f"KES {cents / 100:,.2f}"
