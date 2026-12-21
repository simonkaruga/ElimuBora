"""Scans from fingerprint, face and card scanners, and from the gate page: who it was, in or out, and what follows.

A learner's first scan in on a school day marks them present (late after the school's time, if set), unless a
teacher has already marked the register: the teacher's mark stands. Parents can be told when their child arrives
and leaves. Staff scans make the clock-in report."""
import hashlib
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import AttendanceRecord, GateDevice, GateScan, GateTag, Learner, StaffProfile, Tenant
from ..util import now
from . import messaging, push
from .mpesa import EAT

TEXT_WITHIN = timedelta(minutes=30)  # a scan sent in late (a scanner back online) does not text parents hours later
METHODS = {"0": "pin", "1": "fingerprint", "2": "card", "4": "card", "15": "face"}  # ZKTeco verify modes


def clean(code: str) -> str:
    return "".join(code.split()).upper()[:40]


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def settings(t: Tenant) -> dict:
    s = (t.settings or {}).get("gate") or {}
    return {"late_after": s.get("late_after") or None, "tell_parents": s.get("tell_parents") or "off"}


def who(db: Session, tenant_id: int, code: str) -> tuple[Learner | None, StaffProfile | None]:
    """The person a card or scanner ID belongs to: a linked tag first, then an admission or staff number."""
    tag = db.scalar(select(GateTag).where(GateTag.tenant_id == tenant_id, GateTag.code == code))
    if tag:
        return (db.get(Learner, tag.learner_id) if tag.learner_id else None,
                db.get(StaffProfile, tag.staff_id) if tag.staff_id else None)
    learners = db.scalars(select(Learner).where(Learner.tenant_id == tenant_id, Learner.status == "active",
                                                func.upper(Learner.admission_no) == code)).all()
    staff = db.scalars(select(StaffProfile).where(StaffProfile.tenant_id == tenant_id,
                                                  func.upper(StaffProfile.staff_no) == code)).all()
    if len(learners) + len(staff) != 1:  # nobody, or the same number for two people: the office links a tag
        return None, None
    return (learners[0] if learners else None), (staff[0] if staff else None)


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0), EAT)
    return start, start + timedelta(days=1)


def _earlier(db: Session, tenant_id: int, l: Learner | None, s: StaffProfile | None, at: datetime) -> GateScan | None:
    start, _ = _day_bounds(at.astimezone(EAT).date())
    q = select(GateScan).where(GateScan.tenant_id == tenant_id, GateScan.at >= start, GateScan.at < at)
    q = q.where(GateScan.learner_id == l.id) if l else q.where(GateScan.staff_id == s.id)
    return db.scalar(q.order_by(GateScan.at.desc()).limit(1))


def record(db: Session, t: Tenant, code: str, at: datetime, method: str = "other", device: GateDevice | None = None,
           direction: str = "auto", scanned_by: int | None = None) -> tuple[GateScan, bool]:
    """Save one scan and do what follows. Returns the scan and whether it is new (a repeat changes nothing)."""
    code = clean(code)
    l, s = who(db, t.id, code)
    if direction == "auto":
        direction = device.direction if device and device.direction != "auto" else "auto"
    last = _earlier(db, t.id, l, s, at) if (l or s) else None
    if direction == "auto":
        direction = "out" if last and last.direction == "in" else "in"
    scan = GateScan(tenant_id=t.id, device_id=device.id if device else None, code=code, at=at, direction=direction,
                    method=method, learner_id=l.id if l else None, staff_id=s.id if s else None,
                    scanned_by=scanned_by)
    try:
        with db.begin_nested():
            db.add(scan)
    except IntegrityError:  # sent before
        old = db.scalar(select(GateScan).where(GateScan.tenant_id == t.id, GateScan.code == code, GateScan.at == at))
        return old, False
    if l:
        first_of_kind = not _earlier_same(db, t.id, l, at, direction)
        if direction == "in":
            _mark_present(db, t, l, at)
        if first_of_kind:
            _tell(db, t, l, direction, at)
    return scan, True


def _earlier_same(db: Session, tenant_id: int, l: Learner, at: datetime, direction: str) -> bool:
    start, _ = _day_bounds(at.astimezone(EAT).date())
    return db.scalar(select(GateScan.id).where(GateScan.tenant_id == tenant_id, GateScan.learner_id == l.id,
                                               GateScan.direction == direction, GateScan.at >= start,
                                               GateScan.at < at).limit(1)) is not None


def _mark_present(db: Session, t: Tenant, l: Learner, at: datetime) -> None:
    local = at.astimezone(EAT)
    rec = db.scalar(select(AttendanceRecord).where(AttendanceRecord.learner_id == l.id,
                                                   AttendanceRecord.day == local.date()))
    if rec is not None:
        return  # already marked, by a teacher or an earlier scan
    late = settings(t)["late_after"]
    status = "late" if late and f"{local:%H:%M}" > late else "present"
    db.add(AttendanceRecord(tenant_id=t.id, learner_id=l.id, stream_id=l.stream_id, day=local.date(), status=status,
                            note=f"Scanned in at {local:%H:%M}"))


def _tell(db: Session, t: Tenant, l: Learner, direction: str, at: datetime) -> None:
    how = settings(t)["tell_parents"]
    if how == "off" or at.astimezone(EAT).date() != now().astimezone(EAT).date() or now() - at > TEXT_WITHIN:
        return
    clock = f"{at.astimezone(EAT):%H:%M}"
    body = f"{l.first_name} arrived at school at {clock}." if direction == "in" else \
        f"{l.first_name} left school at {clock}."
    push.to_guardians(db, [l.id], t.name, body, "gate", {"learner_id": l.id})
    if how == "sms":
        for phone in messaging.guardian_phones(db, l.id, primary_only=True):
            messaging.send(db, t.id, phone, f"{t.name}: {body}", kind="gate", learner_id=l.id)


def parse_zk(line: str) -> tuple[str, datetime, str] | None:
    """One line of a ZKTeco attendance log: ID, local time, status, verify mode, ... separated by tabs."""
    parts = line.split("\t")
    if len(parts) < 2 or not parts[0].strip():
        return None
    try:
        at = datetime.strptime(parts[1].strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=EAT)
    except ValueError:
        return None
    method = METHODS.get(parts[3].strip(), "other") if len(parts) > 3 else "other"
    return clean(parts[0]), at, method
