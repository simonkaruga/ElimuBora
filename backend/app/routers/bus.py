"""Bus check-in: who got on, who got off, who did not turn up; and a message to the parent each time."""
import math
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from ..deps import ADMIN, STAFF, Ctx, require
from ..models import BusCheck, BusTrip, Learner, LearnerRoute, Route, RouteStop
from ..services import messaging
from ..services.mpesa import EAT
from ..util import audit, now

router = APIRouter(prefix="/api/ops/bus", tags=["bus"])
DIRECTION = r"^(morning|evening)$"
# what a parent can be told about, and what is on until the school changes it: one SMS a trip, plus the worrying case
TEXTS = {"morning_boarded": "Got on the bus in the morning", "morning_dropped": "Arrived at school",
         "evening_boarded": "Got on the bus home", "evening_dropped": "Got off at their stop",
         "missed": "Was expected but not on the bus"}
DEFAULT_TEXTS = ["morning_boarded", "evening_dropped", "missed"]
STALE = timedelta(minutes=60)  # a check synced later than this is recorded but not texted


def today() -> date:
    return datetime.now(EAT).date()


def _texts(ctx: Ctx) -> list[str]:
    return (ctx.tenant.settings or {}).get("bus_texts", DEFAULT_TEXTS)


@router.get("/settings")
def get_settings_(ctx: Ctx = Depends(require(*STAFF))):
    on = _texts(ctx)
    return [{"key": k, "label": v, "on": k in on} for k, v in TEXTS.items()]


class SettingsIn(BaseModel):
    texts: list[str]


@router.put("/settings")
def save_settings(body: SettingsIn, ctx: Ctx = Depends(require(*ADMIN, "deputy", "bursar"))):
    if set(body.texts) - set(TEXTS):
        raise HTTPException(422, "Unknown message")
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "bus_texts": [k for k in TEXTS if k in body.texts]}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "bus.settings", "tenant", ctx.tenant_id, texts=body.texts)
    ctx.db.commit()
    return get_settings_(ctx)


# ================================================================== reading

def _expected(ctx: Ctx, route_id: int, direction: str) -> list[tuple[LearnerRoute, Learner]]:
    return ctx.db.execute(select(LearnerRoute, Learner).join(Learner, Learner.id == LearnerRoute.learner_id).where(
        LearnerRoute.route_id == route_id, Learner.status == "active",
        LearnerRoute.direction.in_(("both", direction)))).all()


def _state(c: BusCheck | None) -> str:
    if c is None:
        return "waiting"
    return "dropped" if c.dropped_at else "boarded" if c.boarded_at else "missed" if c.missed_at else "waiting"


def _trip(ctx: Ctx, route_id: int, day: date, direction: str) -> BusTrip | None:
    return ctx.db.scalar(select(BusTrip).where(BusTrip.route_id == route_id, BusTrip.day == day,
                                               BusTrip.direction == direction))


def _checks(ctx: Ctx, trip: BusTrip | None) -> dict[int, BusCheck]:
    return {c.learner_id: c for c in ctx.db.scalars(select(BusCheck).where(BusCheck.trip_id == trip.id))} \
        if trip else {}


@router.get("")
def day_overview(day: date | None = None, ctx: Ctx = Depends(require(*STAFF))):
    day = day or today()
    out = []
    for r in ctx.db.scalars(select(Route).where(Route.tenant_id == ctx.tenant_id, Route.is_active)
                            .order_by(Route.name)):
        trips = {}
        for direction in ("morning", "evening"):
            trip = _trip(ctx, r.id, day, direction)
            checks = _checks(ctx, trip)
            expected = {l.id for _, l in _expected(ctx, r.id, direction)}
            states = [_state(checks.get(i)) for i in expected | set(checks)]
            trips[direction] = {"expected": len(expected), "finished_at": trip.finished_at if trip else None,
                                **{k: states.count(k) for k in ("waiting", "boarded", "dropped", "missed")}}
        out.append({"route_id": r.id, "route": r.name, "vehicle": r.vehicle.reg_no if r.vehicle else None, **trips})
    return {"day": day, "routes": out}


def _trip_out(ctx: Ctx, r: Route, day: date, direction: str) -> dict:
    trip = _trip(ctx, r.id, day, direction)
    checks = _checks(ctx, trip)
    stops = {s.id: s for s in r.stops}
    rows = [(l, stops.get(lr.stop_id), True) for lr, l in _expected(ctx, r.id, direction)]
    known = {l.id for l, _, _ in rows}
    extra = [i for i in checks if i not in known]  # someone else who rode along
    rows += [(l, None, False) for l in ctx.db.scalars(select(Learner).where(Learner.id.in_(extra or [0])))]
    # pick-up order in the morning; the reverse on the way home
    sign = 1 if direction == "morning" else -1
    rows.sort(key=lambda x: (x[1] is None, sign * (x[1].sequence if x[1] else 0), x[0].first_name, x[0].id))
    return {"route_id": r.id, "route": r.name, "day": day, "direction": direction,
            "vehicle": r.vehicle.reg_no if r.vehicle else None, "driver": r.vehicle.driver_name if r.vehicle else None,
            "capacity": r.vehicle.capacity if r.vehicle else None,
            "finished_at": trip.finished_at if trip else None, "live": live(trip),
            "learners": [{"id": l.id, "name": l.full_name, "admission_no": l.admission_no,
                          "grade": l.grade.name if l.grade else None, "stream": l.stream.name if l.stream else None,
                          "stop": s.name if s else None, "pickup_time": s.pickup_time if s else None,
                          "expected": expected, "state": _state(c := checks.get(l.id)),
                          "boarded_at": c.boarded_at if c else None, "dropped_at": c.dropped_at if c else None}
                         for l, s, expected in rows]}


@router.get("/{route_id}/{direction}")
def trip_list(route_id: int, direction: str, day: date | None = None, ctx: Ctx = Depends(require(*STAFF))):
    if direction not in ("morning", "evening"):
        raise HTTPException(404, "Morning or evening")
    return _trip_out(ctx, ctx.get(Route, route_id), day or today(), direction)


# ================================================================== checking in

def _open_trip(ctx: Ctx, r: Route, day: date, direction: str) -> BusTrip:
    """The trip, started if this is its first check, and locked so two phones do not trip over each other."""
    if not today() - timedelta(days=7) <= day <= today():
        raise HTTPException(422, "Check-in is for today (or the last week, when a phone was offline)")
    ctx.db.execute(insert(BusTrip).values(tenant_id=ctx.tenant_id, route_id=r.id, day=day, direction=direction,
                                          vehicle=r.vehicle.reg_no if r.vehicle else None, created_at=now())
                   .on_conflict_do_nothing())
    return ctx.db.scalar(select(BusTrip).where(BusTrip.route_id == r.id, BusTrip.day == day,
                                               BusTrip.direction == direction).with_for_update())


def _tell(ctx: Ctx, trip: BusTrip, r: Route, c: BusCheck, l: Learner, event: str, at: datetime) -> bool:
    key = event if event == "missed" else f"{trip.direction}_{event}"
    if key not in _texts(ctx) or event in c.texted or trip.day != today() or now() - at > STALE:
        return False
    bus = f"the {r.name} bus" + (f" ({trip.vehicle})" if trip.vehicle else "")
    clock = f"{at.astimezone(EAT):%H:%M}"
    phone = ctx.tenant.phone or ""
    phone = "0" + phone[3:] if phone.startswith("254") else phone
    ring = f" Call {phone} if this is a surprise." if phone else ""
    body = {"morning_boarded": f"{l.first_name} got on {bus} at {clock}.",
            "morning_dropped": f"{l.first_name} arrived at school on {bus} at {clock}.",
            "evening_boarded": f"{l.first_name} got on {bus} home at {clock}.",
            "evening_dropped": f"{l.first_name} got off {bus}{f' at {c.stop}' if c.stop else ''} at {clock}.",
            "missed": f"{l.first_name} was not on {bus} this {trip.direction}.{ring}"}[key]
    if not _send(ctx, l, body):
        return False
    c.texted = [*c.texted, event]
    return True


def _send(ctx: Ctx, l: Learner, body: str) -> bool:
    ok = False
    for phone in messaging.guardian_phones(ctx.db, l.id, primary_only=True):
        msg = messaging.send(ctx.db, ctx.tenant_id, phone, f"{ctx.tenant.name}: {body}", kind="bus", learner_id=l.id)
        ok = ok or bool(msg and msg.status == "sent")
    return ok


class CheckIn(BaseModel):
    route_id: int
    direction: str = Field(pattern=DIRECTION)
    day: date
    learner_id: int
    event: str = Field(pattern="^(boarded|dropped|missed|undo)$")
    at: AwareDatetime | None = None  # when it happened, if the phone was offline


@router.post("/check")
def check(body: CheckIn, ctx: Ctx = Depends(require(*STAFF))):
    """Record one learner. Sending the same check twice (a phone syncing again) changes nothing."""
    r, l = ctx.get(Route, body.route_id), ctx.get(Learner, body.learner_id)
    trip = _open_trip(ctx, r, body.day, body.direction)
    at = min(body.at or now(), now())
    c = ctx.db.scalar(select(BusCheck).where(BusCheck.trip_id == trip.id, BusCheck.learner_id == l.id))
    if c is None:
        lr = ctx.db.scalar(select(LearnerRoute).where(LearnerRoute.learner_id == l.id, LearnerRoute.route_id == r.id))
        c = BusCheck(tenant_id=ctx.tenant_id, trip_id=trip.id, learner_id=l.id, texted=[],
                     stop=next((s.name for s in r.stops if lr and s.id == lr.stop_id), None))
        ctx.db.add(c)
    was, texted = _state(c), False
    c.checked_by = ctx.user.id
    if body.event == "undo":
        if was in c.texted:
            _send(ctx, l, f"Please ignore our last message about {l.first_name} and the bus; it was sent by mistake.")
            c.texted = [e for e in c.texted if e != was]
        if was != "waiting":
            setattr(c, f"{was}_at", None)
    elif body.event == "missed":
        if was in ("boarded", "dropped"):
            raise HTTPException(409, f"{l.first_name} is marked as on the bus. Undo that first.")
        c.missed_at = c.missed_at or at
        texted = was != "missed" and _tell(ctx, trip, r, c, l, "missed", at)
    elif body.event == "boarded":
        if was in ("waiting", "missed"):
            c.boarded_at, c.missed_at = at, None
            texted = _tell(ctx, trip, r, c, l, "boarded", at)
    elif was != "dropped":
        c.dropped_at, c.missed_at = at, None
        texted = _tell(ctx, trip, r, c, l, "dropped", at)
    ctx.db.commit()
    return {"learner_id": l.id, "state": _state(c), "texted": texted, "boarded_at": c.boarded_at,
            "dropped_at": c.dropped_at}


class FinishIn(BaseModel):
    route_id: int
    direction: str = Field(pattern=DIRECTION)
    day: date
    mark_missed: bool = False  # everyone not marked was not on the bus


@router.post("/finish")
def finish(body: FinishIn, ctx: Ctx = Depends(require(*STAFF))):
    """End of the trip. Morning: everyone on board has arrived. Evening: refused while anyone is still on board."""
    r = ctx.get(Route, body.route_id)
    trip = _open_trip(ctx, r, body.day, body.direction)
    checks, at = _checks(ctx, trip), now()
    expected = {l.id: (lr, l) for lr, l in _expected(ctx, r.id, body.direction)}
    waiting = [l for i, (_, l) in expected.items() if _state(checks.get(i)) == "waiting"]
    aboard = [c for c in checks.values() if _state(c) == "boarded"]

    def names(ls: list[Learner]) -> str:
        return ", ".join(l.full_name for l in ls[:5]) + (f" and {len(ls) - 5} more" if len(ls) > 5 else "")

    if body.direction == "evening" and aboard:
        who = list(ctx.db.scalars(select(Learner).where(Learner.id.in_([c.learner_id for c in aboard]))))
        raise HTTPException(409, f"Still on the bus: {names(who)}. Mark where each one got off first.")
    if waiting and not body.mark_missed:
        raise HTTPException(409, f"Not marked yet: {names(waiting)}")
    stops = {s.id: s.name for s in r.stops}
    for l in waiting:
        c = checks.get(l.id)
        if c is None:
            c = BusCheck(tenant_id=ctx.tenant_id, trip_id=trip.id, learner_id=l.id, texted=[],
                         stop=stops.get(expected[l.id][0].stop_id))
            ctx.db.add(c)
        c.missed_at, c.checked_by = at, ctx.user.id
        _tell(ctx, trip, r, c, l, "missed", at)
    for c in aboard:
        c.dropped_at = at
        _tell(ctx, trip, r, c, ctx.db.get(Learner, c.learner_id), "dropped", at)
    trip.finished_at, trip.finished_by = trip.finished_at or at, ctx.user.id
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "bus.finished", "route", r.id, day=body.day.isoformat(),
          direction=body.direction, missed=len(waiting))
    ctx.db.commit()
    return _trip_out(ctx, r, body.day, body.direction)


class LocationIn(BaseModel):
    route_id: int
    direction: str = Field(pattern=DIRECTION)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    accuracy_m: int | None = Field(None, ge=0, le=100000)


@router.post("/location")
def location(body: LocationIn, ctx: Ctx = Depends(require(*STAFF))):
    """Where the bus is now, from the phone of whoever checks learners in. Only while today's trip runs."""
    r = ctx.get(Route, body.route_id)
    trip = _open_trip(ctx, r, today(), body.direction)
    if trip.finished_at:
        raise HTTPException(409, "This trip is finished")
    trip.last_lat, trip.last_lng = round(body.lat, 5), round(body.lng, 5)
    trip.last_accuracy_m, trip.last_seen_at = body.accuracy_m, now()
    ctx.db.commit()
    return {"ok": True, "seen_at": trip.last_seen_at}


LIVE_FOR = timedelta(minutes=20)  # an older position is not shown: the phone stopped sharing


def live(trip: BusTrip | None) -> dict | None:
    if not trip or trip.finished_at or trip.last_seen_at is None or now() - trip.last_seen_at > LIVE_FOR:
        return None
    return {"direction": trip.direction, "lat": trip.last_lat, "lng": trip.last_lng,
            "accuracy_m": trip.last_accuracy_m, "seen_at": trip.last_seen_at,
            "map_url": f"https://www.openstreetmap.org/?mlat={trip.last_lat}&mlon={trip.last_lng}"
                       f"#map=16/{trip.last_lat}/{trip.last_lng}"}


def km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Distance over the ground (haversine)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def near(r: Route, mine: RouteStop | None, lat: float, lng: float) -> dict | None:
    """The stop the bus is closest to, and how far it is from the child's stop, from the stops' saved places."""
    placed = [s for s in r.stops if s.lat is not None and s.lng is not None]
    if not placed:
        return None
    closest = min(placed, key=lambda s: km(lat, lng, s.lat, s.lng))
    out = {"stop": closest.name, "km_to_stop": round(km(lat, lng, closest.lat, closest.lng), 1),
           "stops": [{"name": s.name, "placed": s.lat is not None, "yours": bool(mine and s.id == mine.id),
                      "here": s.id == closest.id} for s in r.stops]}
    if mine and mine.lat is not None:
        out["km_to_yours"] = round(km(lat, lng, mine.lat, mine.lng), 1)
        out["stops_away"] = abs(mine.sequence - closest.sequence)
    return out


# ================================================================== for parents

def for_parent(ctx: Ctx, l: Learner) -> dict:
    """The learner's route and the last two weeks of trips."""
    lr = ctx.db.scalar(select(LearnerRoute).where(LearnerRoute.learner_id == l.id))
    r = ctx.db.get(Route, lr.route_id) if lr else None
    stop = next((s for s in r.stops if s.id == lr.stop_id), None) if r else None
    rows = ctx.db.execute(select(BusCheck, BusTrip, Route.name).join(BusTrip, BusTrip.id == BusCheck.trip_id)
                          .join(Route, Route.id == BusTrip.route_id)
                          .where(BusCheck.learner_id == l.id, BusTrip.day >= today() - timedelta(days=14),
                                 func.coalesce(BusCheck.boarded_at, BusCheck.dropped_at, BusCheck.missed_at)
                                 .is_not(None))
                          .order_by(BusTrip.day.desc(), BusTrip.direction)).all()
    # the bus's position, only while a trip of the child's own route runs today and the child rides it
    position = None
    if r:
        for direction in ("evening", "morning"):
            if lr.direction in ("both", direction) and (position := live(_trip(ctx, r.id, today(), direction))):
                break
    if position and r:
        position["near"] = near(r, stop, position["lat"], position["lng"])
    return {"live": position, "route": {"name": r.name, "vehicle": r.vehicle.reg_no if r.vehicle else None, "direction": lr.direction,
                      "stop": stop.name if stop else None, "pickup_time": stop.pickup_time if stop else None}
            if r else None,
            "trips": [{"day": t.day, "direction": t.direction, "route": name, "vehicle": t.vehicle, "stop": c.stop,
                       "state": _state(c), "boarded_at": c.boarded_at, "dropped_at": c.dropped_at}
                      for c, t, name in rows]}
