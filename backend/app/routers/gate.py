"""Fingerprint, face and card scanners, and the gate page.

Three ways scans arrive:
- ZKTeco-type scanners push them over their "ADMS" protocol to /iclock/..., known by their serial number;
- card readers and other systems post them to /api/gate/punch with the key the school was shown once;
- the gate page in the browser (a USB card reader types the card number, or the guard types an admission
  number), which keeps working offline and sends the scans when the connection returns.
Scanners are part of the Complete plan (operations)."""
import ipaddress
import secrets
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db, set_tenant
from ..deps import ADMIN, STAFF, Ctx, require
from ..models import GateDevice, GateScan, GateTag, Learner, LearnerPhoto, StaffProfile, Tenant
from ..services import billing, gate, throttle
from ..services.mpesa import EAT
from ..util import audit, now

router = APIRouter(prefix="/api/gate", tags=["scanners"])
iclock = APIRouter(prefix="/iclock", tags=["scanners"], include_in_schema=False)

OFFICE = (*ADMIN, "deputy")
KINDS = "^(zkteco|reader)$"
DIRECTIONS = "^(in|out|auto)$"
MAX_BACK = timedelta(days=7)  # a scanner offline for longer than this sends nothing that counts


def _ip(request: Request) -> str:
    return request.client.host if request.client else "-"


def _open(db: Session, d: GateDevice, ip: str) -> Tenant:
    """The device's school, if the device may send scans now."""
    t = db.get(Tenant, d.tenant_id)
    if not d.is_active or (t.settings or {}).get("suspended"):
        raise HTTPException(403, "This scanner is switched off")
    if d.allowed_ip and d.allowed_ip != ip:
        raise HTTPException(403, "Scans from this address are not accepted for this scanner")
    st = billing.state(db, t)
    if "operations" not in st["features"] or st["read_only"]:
        raise HTTPException(402, "Scanners need the Complete plan, paid up")
    set_tenant(db, t.id)
    if not d.allowed_ip and d.last_ip and d.last_ip != ip[:45]:
        # a scanner open to any address heard from a new one: the school's line changed, or someone copied the
        # serial number. Kept in the audit log, so the office can see it and lock the scanner to its address.
        audit(db, t.id, None, "gate.device_new_address", "gate_device", d.id, before=d.last_ip, now=ip[:45])
    d.last_seen_at, d.last_ip = now(), ip[:45]
    return t


def _when(at: datetime) -> datetime:
    if at > now() + timedelta(minutes=10) or at < now() - MAX_BACK:
        raise HTTPException(422, "The scan's time is wrong: check the scanner's clock")
    return at


# ================================================================== ZKTeco ADMS (the scanner calls these)

def _device_by_serial(db: Session, sn: str, ip: str) -> GateDevice:
    throttle.check(f"iclock-ip:{ip}")
    d = db.scalar(select(GateDevice).where(GateDevice.serial_no == sn.strip().upper(), GateDevice.kind == "zkteco"))
    if d is None:
        throttle.fail(f"iclock-ip:{ip}", limit=20)
        raise HTTPException(404, "Unknown scanner")
    return d


@iclock.get("/cdata", response_class=PlainTextResponse)
def zk_hello(SN: str, request: Request, db: Session = Depends(get_db)):  # noqa: N803 (the scanner's name)
    d = _device_by_serial(db, SN, _ip(request))
    _open(db, d, _ip(request))
    db.commit()
    return (f"GET OPTION FROM: {SN}\nATTLOGStamp=None\nOPERLOGStamp=9999\nATTPHOTOStamp=None\nErrorDelay=30\n"
            "Delay=10\nTransTimes=00:00;14:05\nTransInterval=1\nTransFlag=TransData AttLog\nTimeZone=3\n"
            "Realtime=1\nEncrypt=None\n")


@iclock.post("/cdata", response_class=PlainTextResponse)
async def zk_data(SN: str, request: Request, table: str = "", db: Session = Depends(get_db)):  # noqa: N803
    raw = (await request.body())[:512_000].decode("utf-8", "replace")
    d = _device_by_serial(db, SN, _ip(request))
    t = _open(db, d, _ip(request))
    if table.upper() != "ATTLOG":  # the scanner's own logs, photos and user lists: not needed
        db.commit()
        return "OK"
    n = 0
    for line in raw.splitlines():
        got = gate.parse_zk(line)
        if not got or not (now() - MAX_BACK <= got[1] <= now() + timedelta(minutes=10)):
            continue
        _, new = gate.record(db, t, got[0], got[1], got[2], device=d)
        n += new
    db.commit()
    return f"OK: {n}"


@iclock.get("/getrequest", response_class=PlainTextResponse)
def zk_poll(SN: str, request: Request, db: Session = Depends(get_db)):  # noqa: N803
    d = _device_by_serial(db, SN, _ip(request))
    _open(db, d, _ip(request))
    db.commit()
    return "OK"


@iclock.post("/devicecmd", response_class=PlainTextResponse)
def zk_cmd_result(SN: str, request: Request, db: Session = Depends(get_db)):  # noqa: N803
    _device_by_serial(db, SN, _ip(request))
    return "OK"


# ================================================================== card readers and other systems

class Punch(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    at: AwareDatetime
    method: str = Field("card", pattern="^(fingerprint|face|card|pin|other)$")


class PunchIn(BaseModel):
    punches: list[Punch] = Field(min_length=1, max_length=500)


@router.post("/punch")
def punch(body: PunchIn, request: Request, x_device_key: str = Header(default=""), db: Session = Depends(get_db)):
    """For a card reader or another attendance system: send scans with the scanner's key in X-Device-Key."""
    ip = _ip(request)
    throttle.check(f"gate-key-ip:{ip}")
    d = db.scalar(select(GateDevice).where(GateDevice.key_hash == gate.key_hash(x_device_key))) if x_device_key else None
    if d is None:
        throttle.fail(f"gate-key-ip:{ip}", limit=20)
        raise HTTPException(401, "Unknown scanner key")
    t = _open(db, d, ip)
    saved = 0
    for p in body.punches:
        if not (now() - MAX_BACK <= p.at <= now() + timedelta(minutes=10)):
            continue
        _, new = gate.record(db, t, p.code, p.at, p.method, device=d)
        saved += new
    db.commit()
    return {"saved": saved, "received": len(body.punches)}


# ================================================================== the gate page

class ScanIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    direction: str = Field("auto", pattern=DIRECTIONS)
    at: AwareDatetime | None = None  # when it happened, if the page was offline
    typed: bool = False


def _person(db: Session, scan: GateScan) -> dict:
    if scan.learner_id:
        l = db.get(Learner, scan.learner_id)
        grade = f"{l.grade.name}{f' {l.stream.name}' if l.stream else ''}" if l.grade else None
        photo = db.scalar(select(LearnerPhoto.id).where(LearnerPhoto.learner_id == l.id)) is not None
        return {"kind": "learner", "id": l.id, "name": l.full_name, "number": l.admission_no, "detail": grade,
                "boarder": l.is_boarder, "has_photo": photo}
    if scan.staff_id:
        s = db.get(StaffProfile, scan.staff_id)
        return {"kind": "staff", "id": s.id, "name": s.full_name, "number": s.staff_no, "detail": s.job_title}
    return {"kind": None, "name": None, "number": scan.code}


@router.post("/scan")
def scan(body: ScanIn, ctx: Ctx = Depends(require(*STAFF))):
    at = _when(body.at) if body.at else now()
    code = gate.clean(body.code)
    if not code:
        raise HTTPException(422, "Scan a card or type a number")
    learner, staff = gate.who(ctx.db, ctx.tenant_id, code)
    if not (learner or staff):
        raise HTTPException(404, f"{code} is not linked to anyone. Link it under Scanners & cards.")
    s, new = gate.record(ctx.db, ctx.tenant, code, at, "typed" if body.typed else "card", direction=body.direction,
                         scanned_by=ctx.user.id)
    ctx.db.commit()
    return {"direction": s.direction, "at": s.at, "repeat": not new, **_person(ctx.db, s)}


# ================================================================== the office

def _day(day: date | None) -> tuple[date, datetime, datetime]:
    day = day or now().astimezone(EAT).date()
    start = datetime.combine(day, time(0), EAT)
    return day, start, start + timedelta(days=1)


@router.get("/log")
def log(day: date | None = None, who: str = "all", ctx: Ctx = Depends(require(*STAFF))):
    """Scans on a day, newest first, with the IDs that matched nobody."""
    day, start, end = _day(day)
    q = select(GateScan).where(GateScan.tenant_id == ctx.tenant_id, GateScan.at >= start, GateScan.at < end)
    if who == "learners":
        q = q.where(GateScan.learner_id.is_not(None))
    elif who == "staff":
        q = q.where(GateScan.staff_id.is_not(None))
    elif who == "unknown":
        q = q.where(GateScan.learner_id.is_(None), GateScan.staff_id.is_(None))
    scans = ctx.db.scalars(q.order_by(GateScan.at.desc()).limit(1000)).all()
    devices = dict(ctx.db.execute(select(GateDevice.id, GateDevice.name).where(GateDevice.tenant_id == ctx.tenant_id)).all())
    rows = [{"id": s.id, "at": s.at, "direction": s.direction, "method": s.method,
             "device": devices.get(s.device_id) or ("Gate page" if s.scanned_by else None), **_person(ctx.db, s)}
            for s in scans]
    inside = {r["id"]: r for r in reversed(rows) if r["kind"] == "learner"}  # each learner's last scan
    return {"day": day, "scans": rows,
            "learners_in": sum(1 for r in inside.values() if r["direction"] == "in"),
            "unknown": sorted({r["number"] for r in rows if not r["kind"]})}


@router.get("/staff-report")
def staff_report(start: date, end: date, ctx: Ctx = Depends(require(*OFFICE, "bursar"))):
    """First in and last out for each member of staff on each day."""
    if end < start or (end - start).days > 62:
        raise HTTPException(422, "Choose up to two months")
    a, b = _day(start)[1], _day(end)[2]
    rows = ctx.db.execute(select(GateScan.staff_id, GateScan.at, GateScan.direction).where(
        GateScan.tenant_id == ctx.tenant_id, GateScan.staff_id.is_not(None), GateScan.at >= a, GateScan.at < b)
        .order_by(GateScan.at)).all()
    days: dict[tuple[int, date], dict] = {}
    for sid, at, direction in rows:
        local = at.astimezone(EAT)
        d = days.setdefault((sid, local.date()), {"first_in": None, "last_out": None})
        if direction == "in" and d["first_in"] is None:
            d["first_in"] = f"{local:%H:%M}"
        if direction == "out":
            d["last_out"] = f"{local:%H:%M}"
    staff = {s.id: s for s in ctx.db.scalars(select(StaffProfile).where(StaffProfile.tenant_id == ctx.tenant_id))}
    late = gate.settings(ctx.tenant)["late_after"]
    out = []
    for (sid, d), v in sorted(days.items(), key=lambda x: (x[0][1], staff[x[0][0]].full_name if x[0][0] in staff else "")):
        s = staff.get(sid)
        out.append({"staff_id": sid, "name": s.full_name if s else "—", "staff_no": s.staff_no if s else None,
                    "day": d, **v, "late": bool(late and v["first_in"] and v["first_in"] > late)})
    return out


class SettingsIn(BaseModel):
    late_after: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    tell_parents: str = Field("off", pattern="^(off|app|sms)$")


@router.get("/settings")
def get_settings_(ctx: Ctx = Depends(require(*STAFF))):
    return gate.settings(ctx.tenant)


@router.put("/settings")
def put_settings(body: SettingsIn, ctx: Ctx = Depends(require(*OFFICE))):
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "gate": body.model_dump()}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "gate.settings", "tenant", ctx.tenant_id, **body.model_dump())
    ctx.db.commit()
    return gate.settings(ctx.tenant)


# ---------------------------------------------------------------------------------------------- devices

class DeviceIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    kind: str = Field(pattern=KINDS)
    serial_no: str | None = Field(None, max_length=40)
    direction: str = Field("auto", pattern=DIRECTIONS)
    allowed_ip: str | None = Field(None, max_length=45)
    is_active: bool = True


def _device(d: GateDevice) -> dict:
    return {"id": d.id, "name": d.name, "kind": d.kind, "serial_no": d.serial_no, "direction": d.direction,
            "allowed_ip": d.allowed_ip, "is_active": d.is_active, "last_seen_at": d.last_seen_at,
            "last_ip": d.last_ip}


def _check_device(body: DeviceIn) -> tuple[str | None, str | None]:
    sn = (body.serial_no or "").strip().upper() or None
    if body.kind == "zkteco" and not sn:
        raise HTTPException(422, "Give the scanner's serial number (on its label, or under System Info on its screen)")
    ip = (body.allowed_ip or "").strip() or None
    if ip:
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            raise HTTPException(422, "The allowed address is not an IP address")
    return (sn if body.kind == "zkteco" else None), ip


@router.get("/devices")
def devices(ctx: Ctx = Depends(require(*OFFICE))):
    return [_device(d) for d in ctx.db.scalars(select(GateDevice).where(GateDevice.tenant_id == ctx.tenant_id)
                                                .order_by(GateDevice.name))]


@router.post("/devices")
def add_device(body: DeviceIn, ctx: Ctx = Depends(require(*OFFICE))):
    sn, ip = _check_device(body)
    key = secrets.token_urlsafe(24) if body.kind == "reader" else None
    d = GateDevice(tenant_id=ctx.tenant_id, name=body.name.strip(), kind=body.kind, serial_no=sn,
                   key_hash=gate.key_hash(key) if key else None, direction=body.direction, allowed_ip=ip,
                   is_active=body.is_active, created_by=ctx.user.id)
    ctx.db.add(d)
    try:
        ctx.db.flush()
    except IntegrityError:
        ctx.db.rollback()
        raise HTTPException(409, "A scanner with this serial number is already registered. Ask Avinaya if it is "
                                 "not one of yours.")
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "gate.device_add", "gate_device", d.id, kind=d.kind)
    ctx.db.commit()
    return {**_device(d), "key": key}  # the key is shown this once


@router.put("/devices/{device_id}")
def edit_device(device_id: int, body: DeviceIn, ctx: Ctx = Depends(require(*OFFICE))):
    d = ctx.get(GateDevice, device_id)
    if body.kind != d.kind:
        raise HTTPException(422, "A scanner's kind cannot change: add it again instead")
    sn, ip = _check_device(body)
    d.name, d.serial_no, d.direction, d.allowed_ip, d.is_active = body.name.strip(), sn, body.direction, ip, body.is_active
    try:
        ctx.db.flush()
    except IntegrityError:
        ctx.db.rollback()
        raise HTTPException(409, "A scanner with this serial number is already registered")
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "gate.device_edit", "gate_device", d.id)
    ctx.db.commit()
    return _device(d)


@router.post("/devices/{device_id}/new-key")
def new_key(device_id: int, ctx: Ctx = Depends(require(*OFFICE))):
    d = ctx.get(GateDevice, device_id)
    if d.kind != "reader":
        raise HTTPException(422, "Only card readers use a key")
    key = secrets.token_urlsafe(24)
    d.key_hash = gate.key_hash(key)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "gate.device_key", "gate_device", d.id)
    ctx.db.commit()
    return {"key": key}


@router.delete("/devices/{device_id}")
def remove_device(device_id: int, ctx: Ctx = Depends(require(*OFFICE))):
    d = ctx.get(GateDevice, device_id)
    ctx.db.delete(d)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "gate.device_remove", "gate_device", device_id)
    ctx.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------------------------- cards and IDs

class TagIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    learner_id: int | None = None
    staff_id: int | None = None


@router.get("/tags")
def tags(q: str | None = None, ctx: Ctx = Depends(require(*OFFICE, "staff"))):
    rows = ctx.db.execute(select(GateTag, Learner, StaffProfile)
                          .outerjoin(Learner, Learner.id == GateTag.learner_id)
                          .outerjoin(StaffProfile, StaffProfile.id == GateTag.staff_id)
                          .where(GateTag.tenant_id == ctx.tenant_id))
    out = []
    term = (q or "").strip().lower()
    for t, l, s in rows:
        name = l.full_name if l else s.full_name if s else "—"
        number = l.admission_no if l else s.staff_no if s else None
        if term and term not in f"{t.code} {name} {number or ''}".lower():
            continue
        out.append({"id": t.id, "code": t.code, "kind": "learner" if l else "staff", "name": name, "number": number})
    return sorted(out, key=lambda r: r["name"])[:500]


@router.post("/tags")
def add_tag(body: TagIn, ctx: Ctx = Depends(require(*OFFICE, "staff"))):
    if bool(body.learner_id) == bool(body.staff_id):
        raise HTTPException(422, "Link the card to one learner or one member of staff")
    if body.learner_id:
        ctx.get(Learner, body.learner_id)
    else:
        ctx.get(StaffProfile, body.staff_id)
    code = gate.clean(body.code)
    old = ctx.db.scalar(select(GateTag).where(GateTag.tenant_id == ctx.tenant_id, GateTag.code == code))
    if old:
        raise HTTPException(409, f"Card {code} is already linked. Unlink it first.")
    t = GateTag(tenant_id=ctx.tenant_id, code=code, learner_id=body.learner_id, staff_id=body.staff_id,
                created_by=ctx.user.id)
    ctx.db.add(t)
    try:
        ctx.db.flush()
    except IntegrityError:
        ctx.db.rollback()
        raise HTTPException(409, f"Card {code} was just linked by someone else")
    # scans of this card earlier today that matched nobody now count
    _, start, end = _day(None)
    for s in ctx.db.scalars(select(GateScan).where(GateScan.tenant_id == ctx.tenant_id, GateScan.code == code,
                                                   GateScan.learner_id.is_(None), GateScan.staff_id.is_(None),
                                                   GateScan.at >= start, GateScan.at < end)):
        s.learner_id, s.staff_id = body.learner_id, body.staff_id
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "gate.tag_add", "gate_tag", t.id, code=code)
    ctx.db.commit()
    return {"id": t.id, "code": code}


@router.delete("/tags/{tag_id}")
def remove_tag(tag_id: int, ctx: Ctx = Depends(require(*OFFICE, "staff"))):
    t = ctx.get(GateTag, tag_id)
    ctx.db.delete(t)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "gate.tag_remove", "gate_tag", tag_id, code=t.code)
    ctx.db.commit()
    return {"ok": True}


@router.get("/people")
def people(q: str, ctx: Ctx = Depends(require(*OFFICE, "staff"))):
    """Learners and staff matching a name or number, to link a card to."""
    term = f"%{q.strip()}%"
    if len(q.strip()) < 2:
        return []
    ls = ctx.db.scalars(select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.status == "active", or_(
        Learner.admission_no.ilike(term), func.concat(Learner.first_name, " ", Learner.last_name).ilike(term)))
        .limit(15)).all()
    ss = ctx.db.scalars(select(StaffProfile).where(StaffProfile.tenant_id == ctx.tenant_id, or_(
        StaffProfile.full_name.ilike(term), StaffProfile.staff_no.ilike(term))).limit(10)).all()
    return ([{"kind": "learner", "id": l.id, "name": l.full_name, "number": l.admission_no} for l in ls]
            + [{"kind": "staff", "id": s.id, "name": s.full_name, "number": s.staff_no} for s in ss])
