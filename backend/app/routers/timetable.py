"""Timetable: the school day, rooms, who teaches what to which class, the generator, hand edits and publishing."""
import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..deps import ACADEMIC, ADMIN, STAFF, Ctx, require
from ..models import (LEVELS, BellSchedule, Grade, Learner, Membership, Room, Stream, Subject, TeacherLimit,
                      TeachingLoad, Timetable, TimetableLesson, User)
from ..services import jobs
from ..services import timetable as tt
from ..util import audit
from .lms import me_learner
from .parent import my_learner_ids

router = APIRouter(prefix="/api/timetable", tags=["timetable"])
MANAGE = (*ADMIN, "deputy")
HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


# ================================================================== shared lookups

def _streams(db: Session, tenant_id: int) -> list[dict]:
    return [{"id": s.id, "label": f"{g.name} {s.name}", "grade_id": g.id, "grade": g.name, "level": g.level}
            for s, g in db.execute(select(Stream, Grade).join(Grade, Grade.id == Stream.grade_id)
                                   .where(Grade.tenant_id == tenant_id).order_by(Grade.order, Stream.name))]


def _teachers(db: Session, tenant_id: int) -> dict[int, str]:
    return dict(db.execute(select(User.id, User.full_name).join(Membership, Membership.user_id == User.id)
                           .where(Membership.tenant_id == tenant_id, Membership.is_active,
                                  Membership.role.in_(ACADEMIC)).order_by(User.full_name)).all())


def _bells(db: Session, tenant_id: int) -> list[dict]:
    return [{"name": b.name, "levels": b.levels.split(","), "days": b.days, "periods": b.periods}
            for b in db.scalars(select(BellSchedule).where(BellSchedule.tenant_id == tenant_id)
                                .order_by(BellSchedule.id))]


def _bell_for(bells: list[dict], level: str) -> dict | None:
    return next((b for b in bells if level in b["levels"]), None)


def _lesson_periods(bell: dict) -> int:
    return sum(1 for p in bell["periods"] if not p.get("break"))


def load_out(x: TeachingLoad) -> dict:
    return {"id": x.id, "stream_id": x.stream_id, "subject_id": x.subject_id, "teacher_id": x.teacher_id,
            "room_id": x.room_id, "lessons": x.lessons, "doubles": x.doubles}


def _loads(db: Session, tenant_id: int) -> list[TeachingLoad]:
    return list(db.scalars(select(TeachingLoad).where(TeachingLoad.tenant_id == tenant_id).order_by(TeachingLoad.id)))


def _limits(db: Session, tenant_id: int) -> dict[int, TeacherLimit]:
    return {x.user_id: x for x in db.scalars(select(TeacherLimit).where(TeacherLimit.tenant_id == tenant_id))}


def _blocked(limit: TeacherLimit | None) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for x in (limit.unavailable if limit else []):
        out[x["day"]] |= tt.span(tt.minutes(x["start"]), tt.minutes(x["end"]))
    return out


# ================================================================== setting up

@router.get("/setup")
def setup(ctx: Ctx = Depends(require(*MANAGE))):
    db, t = ctx.db, ctx.tenant_id
    limits = _limits(db, t)
    return {"bells": _bells(db, t), "presets": tt.PRESETS, "streams": _streams(db, t),
            "rooms": [{"id": r.id, "name": r.name} for r in
                      db.scalars(select(Room).where(Room.tenant_id == t).order_by(Room.name))],
            "loads": [load_out(x) for x in _loads(db, t)],
            "teachers": [{"id": i, "name": n, "max_per_day": limits[i].max_per_day if i in limits else None,
                          "unavailable": limits[i].unavailable if i in limits else []}
                         for i, n in _teachers(db, t).items()]}


class PeriodIn(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    start: str = Field(pattern=HHMM)
    end: str = Field(pattern=HHMM)
    is_break: bool = Field(False, alias="break")


class BellIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    levels: list[str] = Field(min_length=1)
    days: int = Field(5, ge=1, le=6)
    periods: list[PeriodIn] = Field(min_length=1, max_length=20)


@router.put("/bells")
def save_bells(body: list[BellIn], ctx: Ctx = Depends(require(*MANAGE))):
    """Replace the school's bell schedules. Timetables already made keep the bells they were made with."""
    seen: set[str] = set()
    for b in body:
        for lv in b.levels:
            if lv not in LEVELS:
                raise HTTPException(422, f"Unknown level {lv}")
            if lv in seen:
                raise HTTPException(422, f"{lv.replace('_', ' ')} is in two schedules")
            seen.add(lv)
        prev = None
        for p in b.periods:
            if tt.minutes(p.end) <= tt.minutes(p.start):
                raise HTTPException(422, f"{b.name}: {p.name} ends before it starts")
            if prev and tt.minutes(p.start) < tt.minutes(prev.end):
                raise HTTPException(422, f"{b.name}: {p.name} starts before {prev.name} ends")
            prev = p
        if all(p.is_break for p in b.periods):
            raise HTTPException(422, f"{b.name} has no lessons")
    ctx.db.execute(delete(BellSchedule).where(BellSchedule.tenant_id == ctx.tenant_id))
    for b in body:
        ctx.db.add(BellSchedule(tenant_id=ctx.tenant_id, name=b.name, levels=",".join(b.levels), days=b.days,
                                periods=[p.model_dump(by_alias=True) for p in b.periods]))
    ctx.db.commit()
    return _bells(ctx.db, ctx.tenant_id)


class RoomIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


@router.post("/rooms")
def add_room(body: RoomIn, ctx: Ctx = Depends(require(*MANAGE))):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Name the room")
    if ctx.db.scalar(select(Room.id).where(Room.tenant_id == ctx.tenant_id, func.lower(Room.name) == name.lower())):
        raise HTTPException(409, "That room is already there")
    r = Room(tenant_id=ctx.tenant_id, name=name)
    ctx.db.add(r)
    ctx.db.commit()
    return {"id": r.id, "name": r.name}


@router.delete("/rooms/{room_id}")
def delete_room(room_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    ctx.db.delete(ctx.get(Room, room_id))
    ctx.db.commit()
    return {"ok": True}


class LoadIn(BaseModel):
    subject_id: int
    teacher_id: int | None = None
    room_id: int | None = None
    lessons: int = Field(ge=1, le=20)
    doubles: int = Field(0, ge=0, le=10)


@router.get("/loads/usual/{stream_id}")
def usual_loads(stream_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    """The usual lessons a week for this grade, for the subjects the school has. A starting point to edit."""
    g = ctx.db.get(Grade, ctx.get(Stream, stream_id).grade_id)
    want = tt.usual_for(g.level, g.name)
    subj = {s.code: s.id for s in ctx.db.scalars(select(Subject).where(Subject.tenant_id == ctx.tenant_id))}
    return [{"subject_id": subj[c], "lessons": n, "doubles": 0, "teacher_id": None, "room_id": None}
            for c, n in want.items() if c in subj]


@router.put("/loads/{stream_id}")
def save_loads(stream_id: int, body: list[LoadIn], ctx: Ctx = Depends(require(*MANAGE))):
    """Replace what one class takes each week."""
    ctx.get(Stream, stream_id)
    teachers = _teachers(ctx.db, ctx.tenant_id)
    if len({x.subject_id for x in body}) != len(body):
        raise HTTPException(422, "A subject is listed twice")
    for x in body:
        name = ctx.get(Subject, x.subject_id).name
        if x.teacher_id and x.teacher_id not in teachers:
            raise HTTPException(422, f"{name}: choose a teacher at this school")
        if x.room_id:
            ctx.get(Room, x.room_id)
        if x.doubles * 2 > x.lessons:
            raise HTTPException(422, f"{name}: {x.doubles} double lessons need at least {x.doubles * 2} lessons")
    ctx.db.execute(delete(TeachingLoad).where(TeachingLoad.stream_id == stream_id,
                                              TeachingLoad.tenant_id == ctx.tenant_id))
    rows = [TeachingLoad(tenant_id=ctx.tenant_id, stream_id=stream_id, **x.model_dump()) for x in body]
    ctx.db.add_all(rows)
    ctx.db.commit()
    return [load_out(x) for x in rows]


class OffIn(BaseModel):
    day: int = Field(ge=0, le=5)
    start: str = Field("00:00", pattern=HHMM)
    end: str = Field("23:59", pattern=HHMM)


class LimitIn(BaseModel):
    max_per_day: int | None = Field(None, ge=1, le=15)
    unavailable: list[OffIn] = []


@router.put("/teachers/{user_id}")
def save_limit(user_id: int, body: LimitIn, ctx: Ctx = Depends(require(*MANAGE))):
    if user_id not in _teachers(ctx.db, ctx.tenant_id):
        raise HTTPException(404, "Teacher not found")
    if any(tt.minutes(x.end) <= tt.minutes(x.start) for x in body.unavailable):
        raise HTTPException(422, "The time away ends before it starts")
    row = _limits(ctx.db, ctx.tenant_id).get(user_id)
    if row is None:
        row = TeacherLimit(tenant_id=ctx.tenant_id, user_id=user_id)
        ctx.db.add(row)
    row.max_per_day = body.max_per_day
    row.unavailable = [x.model_dump() for x in body.unavailable]
    ctx.db.commit()
    return {"id": user_id, "max_per_day": row.max_per_day, "unavailable": row.unavailable}


@router.get("/check")
def check(ctx: Ctx = Depends(require(*MANAGE))):
    """What will stop a full timetable, in plain words, before anyone waits for the generator."""
    db, t = ctx.db, ctx.tenant_id
    bells, streams, loads = _bells(db, t), _streams(db, t), _loads(db, t)
    teachers, limits = _teachers(db, t), _limits(db, t)
    by_stream, by_teacher, by_room = defaultdict(list), defaultdict(list), defaultdict(list)
    for x in loads:
        by_stream[x.stream_id].append(x)
        if x.teacher_id:
            by_teacher[x.teacher_id].append(x)
        if x.room_id:
            by_room[x.room_id].append(x)
    bell_of = {s["id"]: _bell_for(bells, s["level"]) for s in streams}
    out: list[dict] = []

    def say(level: str, text: str) -> None:
        out.append({"level": level, "text": text})

    if not bells:
        say("error", "Set the school day first: lesson times and breaks.")
    for s in streams:
        mine = by_stream[s["id"]]
        if not mine:
            continue
        b = bell_of[s["id"]]
        if b is None:
            if bells:
                say("error", f"{s['label']}: no school day is set for {s['level'].replace('_', ' ')} classes.")
            continue
        want, have = sum(x.lessons for x in mine), _lesson_periods(b) * b["days"]
        if want > have:
            say("error", f"{s['label']} has {want} lessons a week but only {have} periods.")
        elif want < have:
            say("info", f"{s['label']} will have {have - want} free period{'s' if have - want > 1 else ''} a week.")
        bare = sum(1 for x in mine if not x.teacher_id)
        if bare:
            say("warn", f"{s['label']}: {bare} subject{'s have' if bare > 1 else ' has'} no teacher yet.")
    empty = [s["label"] for s in streams if not by_stream[s["id"]]]
    if empty:
        say("warn", f"No lessons entered yet for {', '.join(empty[:6])}"
                    f"{f' and {len(empty) - 6} more' if len(empty) > 6 else ''}.")
    for tid, mine in by_teacher.items():
        want = sum(x.lessons for x in mine)
        name = teachers.get(tid)
        if name is None:
            say("error", f"{db.get(User, tid).full_name} still has {want} lessons but no longer teaches here.")
            continue
        limit = limits.get(tid)
        off, cap = _blocked(limit), limit.max_per_day if limit else None
        used = [b for b in {id(bell_of[x.stream_id]): bell_of[x.stream_id] for x in mine}.values() if b]
        have = 0
        for d in range(6):
            free = max((sum(1 for p in b["periods"] if not p.get("break") and not tt.period_mask(p) & off.get(d, 0))
                        for b in used if d < b["days"]), default=0)
            have += min(free, cap) if cap else free
        if used and want > have:
            say("error", f"{name} has {want} lessons a week but is free for {have}.")
    for rid, mine in by_room.items():
        want = sum(x.lessons for x in mine)
        have = max((_lesson_periods(b) * b["days"] for b in (bell_of[x.stream_id] for x in mine) if b), default=0)
        if have and want > have:
            say("error", f"{db.get(Room, rid).name} is needed for {want} lessons a week but has {have} periods.")
    rank = {"error": 0, "warn": 1, "info": 2}
    return {"problems": sorted(out, key=lambda x: rank[x["level"]]), "lessons": sum(x.lessons for x in loads),
            "can_generate": bool(bells and loads)}


# ================================================================== generating

class GenerateIn(BaseModel):
    name: str = Field("Timetable", min_length=1, max_length=120)
    keep_locked_from: int | None = None  # another timetable whose locked lessons stay where they are


def _keep(db: Session, old: Timetable, loads: list[TeachingLoad], bell_of: dict, limits: dict) -> tuple[dict, int]:
    """Locked lessons of `old` that still make sense: {load id: [(day, period)]} and how many had to be let go."""
    by_key = {(x.stream_id, x.subject_id): x for x in loads}
    level = {s["id"]: s["level"] for s in _streams(db, old.tenant_id)}
    kept: dict[int, list[tuple[int, int]]] = defaultdict(list)
    busy: dict[tuple, int] = defaultdict(int)
    dropped = 0
    for x in db.scalars(select(TimetableLesson).where(TimetableLesson.timetable_id == old.id, TimetableLesson.locked)
                        .order_by(TimetableLesson.day, TimetableLesson.period)):
        load = by_key.get((x.stream_id, x.subject_id))
        bell, was = bell_of.get(x.stream_id), _bell_for(old.bells, level.get(x.stream_id, ""))
        now_p = None
        if load and bell and was and x.day < bell["days"] and x.period < len(was["periods"]):
            start = was["periods"][x.period]["start"]  # the bells may have changed: match by start time
            now_p = next((i for i, p in enumerate(bell["periods"]) if p["start"] == start and not p.get("break")), None)
        if now_p is None or len(kept[load.id]) >= load.lessons:
            dropped += 1
            continue
        m = tt.period_mask(bell["periods"][now_p])
        keys = [("s", x.stream_id, x.day)] + ([("t", load.teacher_id, x.day)] if load.teacher_id else []) \
            + ([("r", load.room_id, x.day)] if load.room_id else [])
        off = _blocked(limits.get(load.teacher_id)).get(x.day, 0)
        if m & off or any(busy[k] & m for k in keys):
            dropped += 1
            continue
        for k in keys:
            busy[k] |= m
        kept[load.id].append((x.day, now_p))
    return kept, dropped


@router.post("/generate")
def generate(body: GenerateIn, ctx: Ctx = Depends(require(*MANAGE))):
    db, t = ctx.db, ctx.tenant_id
    bells, loads = _bells(db, t), _loads(db, t)
    old = ctx.get(Timetable, body.keep_locked_from) if body.keep_locked_from else None
    if not bells:
        raise HTTPException(422, "Set the school day first: lesson times and breaks")
    if not loads:
        raise HTTPException(422, "Enter what each class takes first")
    queued = jobs.maybe_queue(ctx, "timetable.generate", body, sum(x.lessons for x in loads))
    if queued:
        return queued
    level = {s["id"]: s["level"] for s in _streams(db, t)}
    bell_of = {sid: b for sid in level if (b := _bell_for(bells, level[sid]))}
    limits = _limits(db, t)
    active = _teachers(db, t)
    kept, dropped = _keep(db, old, loads, bell_of, limits) if old else ({}, 0)
    units: list[tt.Unit] = []
    for x in loads:
        bell = bell_of.get(x.stream_id)
        if bell is None:
            continue  # shown under missing
        who = x.teacher_id if x.teacher_id in active else None

        def unit(size=1, fixed=None, x=x, who=who):
            return tt.Unit(cls=x.stream_id, load=x.id, teacher=who, room=x.room_id, size=size, fixed=fixed)

        locks = kept.get(x.id, [])
        units += [unit(fixed=f) for f in locks]
        pairs = tt.starts(bell["periods"], 2)
        have = sum(1 for d, p in locks if p in pairs and (d, p + 1) in locks)
        left = x.lessons - len(locks)
        doubles = min(max(0, x.doubles - have), left // 2)
        units += [unit(size=2) for _ in range(doubles)] + [unit() for _ in range(left - 2 * doubles)]
    t0 = time.monotonic()
    placed = tt.solve(tt.Problem(
        bells=bell_of, units=units, blocked={i: _blocked(x) for i, x in limits.items()},
        max_per_day={i: x.max_per_day for i, x in limits.items() if x.max_per_day}))
    table = Timetable(tenant_id=t, name=body.name.strip() or "Timetable", bells=bells, created_by=ctx.user.id)
    db.add(table)
    db.flush()
    subject_of = {x.id: x.subject_id for x in loads}
    for i, (day, period) in placed.items():
        u = units[i]
        for k in range(u.size):
            db.add(TimetableLesson(tenant_id=t, timetable_id=table.id, stream_id=u.cls, subject_id=subject_of[u.load],
                                   teacher_id=u.teacher, room_id=u.room, day=day, period=period + k,
                                   locked=u.fixed is not None))
    db.flush()
    audit(db, t, ctx.user.id, "timetable.generated", "timetable", table.id, name=table.name)
    db.commit()
    missing = _missing(db, table)
    return {"id": table.id, "name": table.name, "lessons": sum(x.lessons for x in loads),
            "placed": sum(units[i].size for i in placed), "missing": missing, "locks_dropped": dropped,
            "seconds": round(time.monotonic() - t0, 1)}


def _missing(db: Session, table: Timetable) -> list[dict]:
    """Lessons the classes should have (as entered now) that are not in this timetable."""
    have = dict(((s, b), n) for s, b, n in db.execute(
        select(TimetableLesson.stream_id, TimetableLesson.subject_id, func.count())
        .where(TimetableLesson.timetable_id == table.id)
        .group_by(TimetableLesson.stream_id, TimetableLesson.subject_id)))
    out = []
    for x in _loads(db, table.tenant_id):
        n = x.lessons - have.get((x.stream_id, x.subject_id), 0)
        if n > 0:
            out.append({"stream_id": x.stream_id, "subject_id": x.subject_id, "teacher_id": x.teacher_id,
                        "room_id": x.room_id, "lessons": n})
    return out


# ================================================================== reading

def lesson_out(x: TimetableLesson) -> dict:
    return {"id": x.id, "stream_id": x.stream_id, "subject_id": x.subject_id, "teacher_id": x.teacher_id,
            "room_id": x.room_id, "day": x.day, "period": x.period, "locked": x.locked}


def _table_out(db: Session, table: Timetable, stream_id: int | None = None) -> dict:
    """The timetable with the names it needs; one class only when stream_id is given."""
    q = select(TimetableLesson).where(TimetableLesson.timetable_id == table.id)
    if stream_id:
        q = q.where(TimetableLesson.stream_id == stream_id)
    lessons = [lesson_out(x) for x in db.scalars(q.order_by(TimetableLesson.day, TimetableLesson.period))]
    tids = {x["teacher_id"] for x in lessons if x["teacher_id"]}
    sids = {x["subject_id"] for x in lessons}
    rids = {x["room_id"] for x in lessons if x["room_id"]}
    return {"id": table.id, "name": table.name, "is_published": table.is_published, "bells": table.bells,
            "created_at": table.created_at,
            "streams": [s for s in _streams(db, table.tenant_id) if not stream_id or s["id"] == stream_id],
            "subjects": {s.id: {"code": s.code, "name": s.name} for s in
                         db.scalars(select(Subject).where(Subject.id.in_(sids or {0})))},
            "teachers": dict(db.execute(select(User.id, User.full_name).where(User.id.in_(tids or {0}))).all()),
            "rooms": dict(db.execute(select(Room.id, Room.name).where(Room.id.in_(rids or {0}))).all()),
            "lessons": lessons}


def _published(db: Session, tenant_id: int) -> Timetable | None:
    return db.scalar(select(Timetable).where(Timetable.tenant_id == tenant_id, Timetable.is_published))


@router.get("/current")
def current(ctx: Ctx = Depends(require(*STAFF))):
    table = _published(ctx.db, ctx.tenant_id)
    return {"timetable": _table_out(ctx.db, table) if table else None}


def _for_learner(ctx: Ctx, l: Learner) -> dict:
    table = _published(ctx.db, ctx.tenant_id)
    return {"timetable": _table_out(ctx.db, table, l.stream_id) if table and l.stream_id else None}


@router.get("/my")
def my_timetable(ctx: Ctx = Depends(require("learner"))):
    return _for_learner(ctx, me_learner(ctx))


@router.get("/child/{learner_id}")
def child_timetable(learner_id: int, ctx: Ctx = Depends(require("parent"))):
    if learner_id not in my_learner_ids(ctx):
        raise HTTPException(404, "Learner not found")
    return _for_learner(ctx, ctx.get(Learner, learner_id))


@router.get("")
def list_timetables(ctx: Ctx = Depends(require(*MANAGE))):
    counts = dict(ctx.db.execute(select(TimetableLesson.timetable_id, func.count())
                                 .where(TimetableLesson.tenant_id == ctx.tenant_id)
                                 .group_by(TimetableLesson.timetable_id)).all())
    return [{"id": x.id, "name": x.name, "is_published": x.is_published, "created_at": x.created_at,
             "lessons": counts.get(x.id, 0)}
            for x in ctx.db.scalars(select(Timetable).where(Timetable.tenant_id == ctx.tenant_id)
                                    .order_by(Timetable.id.desc()))]


@router.get("/{timetable_id}")
def get_timetable(timetable_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    table = ctx.get(Timetable, timetable_id)
    return {**_table_out(ctx.db, table), "missing": _missing(ctx.db, table)}


# ================================================================== changing by hand

def _edit(ctx: Ctx, timetable_id: int) -> Timetable:
    """The timetable, locked so two people cannot put one teacher in two places at the same moment."""
    table = ctx.get(Timetable, timetable_id)
    ctx.db.scalar(select(Timetable.id).where(Timetable.id == table.id).with_for_update())
    return table


class Board:
    """All lessons of a timetable with their clock times, to test a placement against."""

    def __init__(self, db: Session, table: Timetable):
        self.streams = {s["id"]: s for s in _streams(db, table.tenant_id)}
        self.bells, self.db = table.bells, db
        self.lessons = list(db.scalars(select(TimetableLesson).where(TimetableLesson.timetable_id == table.id)))
        self.names = _teachers(db, table.tenant_id)
        self.limits = _limits(db, table.tenant_id)

    def bell(self, stream_id: int) -> dict | None:
        return _bell_for(self.bells, self.streams[stream_id]["level"])

    def mask(self, stream_id: int, period: int) -> int:
        return tt.period_mask(self.bell(stream_id)["periods"][period])

    def slot(self, stream_id: int, day: int, period: int) -> None:
        b = self.bell(stream_id)
        if b is None or day >= b["days"] or not 0 <= period < len(b["periods"]) or b["periods"][period].get("break"):
            raise HTTPException(422, "That is not a lesson period for this class")

    def at(self, stream_id: int, day: int, period: int) -> TimetableLesson | None:
        return next((x for x in self.lessons if (x.stream_id, x.day, x.period) == (stream_id, day, period)), None)

    def clash(self, stream_id: int, teacher_id: int | None, room_id: int | None, day: int, period: int,
              ignore: set[int]) -> str | None:
        m = self.mask(stream_id, period)
        for x in self.lessons:
            if x.id in ignore or x.day != day or not self.mask(x.stream_id, x.period) & m:
                continue
            if teacher_id and x.teacher_id == teacher_id:
                return f"{self.names.get(teacher_id, 'The teacher')} is teaching {self.streams[x.stream_id]['label']}"
            if room_id and x.room_id == room_id:
                return f"{self.db.get(Room, room_id).name} is in use by {self.streams[x.stream_id]['label']}"
        return None

    def caution(self, stream_id: int, teacher_id: int | None, day: int, period: int, ignore: set[int]) -> str | None:
        """Allowed by hand, but worth saying."""
        limit = self.limits.get(teacher_id)
        if not limit:
            return None
        name = self.names.get(teacher_id, "The teacher")
        if self.mask(stream_id, period) & _blocked(limit).get(day, 0):
            return f"{name} is marked as away then"
        n = sum(1 for x in self.lessons if x.teacher_id == teacher_id and x.day == day and x.id not in ignore) + 1
        if limit.max_per_day and n > limit.max_per_day:
            return f"{name} would have {n} lessons that day (limit {limit.max_per_day})"
        return None


def _try(board: Board, x, day: int, period: int) -> dict:
    """Can lesson x go to this slot? Swaps with the class's own lesson there, if any. x may be a lesson not yet
    placed (id None, no day): then the slot must be empty."""
    other = board.at(x.stream_id, day, period)
    if other is not None and other.id == x.id:
        return {"state": "here"}
    if other is not None and x.id is None:
        return {"state": "no", "why": "The class has a lesson then"}
    if other is not None and (other.subject_id, other.teacher_id, other.room_id) == (x.subject_id, x.teacher_id,
                                                                                       x.room_id):
        return {"state": "no", "why": "The same lesson is already there"}
    if other is not None and other.locked:
        return {"state": "no", "why": "The lesson there is locked"}
    ignore = {i for i in (x.id, other.id if other else None) if i}
    why = board.clash(x.stream_id, x.teacher_id, x.room_id, day, period, ignore)
    if why is None and other is not None:
        why = board.clash(x.stream_id, other.teacher_id, other.room_id, x.day, x.period, ignore)
    if why:
        return {"state": "no", "why": why}
    note = board.caution(x.stream_id, x.teacher_id, day, period, ignore)
    if note is None and other is not None:
        note = board.caution(x.stream_id, other.teacher_id, x.day, x.period, ignore)
    return {"state": "swap" if other else "free", **({"note": note} if note else {})}


def _options(board: Board, x) -> list[dict]:
    b = board.bell(x.stream_id)
    return [{"day": d, "period": p, **_try(board, x, d, p)}
            for d in range(b["days"]) for p in tt.starts(b["periods"], 1)] if b else []


@router.get("/{timetable_id}/lessons/{lesson_id}/options")
def move_options(timetable_id: int, lesson_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    """For every period of the class: can this lesson go there, would it swap, or why not."""
    board = Board(ctx.db, ctx.get(Timetable, timetable_id))
    x = next((x for x in board.lessons if x.id == lesson_id), None)
    if x is None:
        raise HTTPException(404, "Lesson not found")
    return _options(board, x)


@router.get("/{timetable_id}/options")
def place_options(timetable_id: int, stream_id: int, subject_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    """The same, for a lesson that is not in the timetable yet."""
    board = Board(ctx.db, ctx.get(Timetable, timetable_id))
    return _options(board, _new_lesson(ctx, stream_id, subject_id))


def _new_lesson(ctx: Ctx, stream_id: int, subject_id: int) -> TimetableLesson:
    ctx.get(Stream, stream_id)
    ctx.get(Subject, subject_id)
    load = ctx.db.scalar(select(TeachingLoad).where(TeachingLoad.stream_id == stream_id,
                                                    TeachingLoad.subject_id == subject_id))
    return TimetableLesson(tenant_id=ctx.tenant_id, stream_id=stream_id, subject_id=subject_id,
                           teacher_id=load.teacher_id if load else None, room_id=load.room_id if load else None)


class PlaceIn(BaseModel):
    stream_id: int
    subject_id: int
    day: int = Field(ge=0, le=5)
    period: int = Field(ge=0, le=30)


@router.post("/{timetable_id}/lessons")
def place_lesson(timetable_id: int, body: PlaceIn, ctx: Ctx = Depends(require(*MANAGE))):
    table = _edit(ctx, timetable_id)
    board = Board(ctx.db, table)
    x = _new_lesson(ctx, body.stream_id, body.subject_id)
    board.slot(x.stream_id, body.day, body.period)
    r = _try(board, x, body.day, body.period)
    if r["state"] == "no":
        raise HTTPException(409, r["why"])
    x.timetable_id, x.day, x.period = table.id, body.day, body.period
    ctx.db.add(x)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "timetable.lesson_added", "timetable", table.id, **body.model_dump())
    ctx.db.commit()
    return {**lesson_out(x), "note": r.get("note")}


class LessonPatch(BaseModel):
    day: int | None = Field(None, ge=0, le=5)
    period: int | None = Field(None, ge=0, le=30)
    locked: bool | None = None
    teacher_id: int | None = None
    room_id: int | None = None


@router.patch("/{timetable_id}/lessons/{lesson_id}")
def change_lesson(timetable_id: int, lesson_id: int, body: LessonPatch, ctx: Ctx = Depends(require(*MANAGE))):
    """Move (swapping with the lesson already there), lock, or change the teacher or room of one lesson."""
    table = _edit(ctx, timetable_id)
    board = Board(ctx.db, table)
    x = next((x for x in board.lessons if x.id == lesson_id), None)
    if x is None:
        raise HTTPException(404, "Lesson not found")
    sent, note = body.model_dump(exclude_unset=True), None
    if "teacher_id" in sent or "room_id" in sent:
        who, room = sent.get("teacher_id", x.teacher_id), sent.get("room_id", x.room_id)
        if "teacher_id" in sent and who and who not in board.names:
            raise HTTPException(422, "Choose a teacher at this school")
        if room:
            ctx.get(Room, room)
        why = board.clash(x.stream_id, who, room, x.day, x.period, {x.id})
        if why:
            raise HTTPException(409, why)
        x.teacher_id, x.room_id = who, room
        note = board.caution(x.stream_id, who, x.day, x.period, {x.id})
    if body.day is not None and body.period is not None:
        board.slot(x.stream_id, body.day, body.period)
        r = _try(board, x, body.day, body.period)
        if r["state"] == "no":
            raise HTTPException(409, r["why"])
        other = board.at(x.stream_id, body.day, body.period)
        if other is not None and other.id != x.id:
            other.day, other.period = x.day, x.period
        x.day, x.period = body.day, body.period
        note = r.get("note")
    if body.locked is not None:
        x.locked = body.locked
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "timetable.lesson_changed", "timetable", table.id, lesson_id=x.id, **sent)
    ctx.db.commit()
    return {**lesson_out(x), "note": note}


@router.delete("/{timetable_id}/lessons/{lesson_id}")
def remove_lesson(timetable_id: int, lesson_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    table = _edit(ctx, timetable_id)
    x = ctx.get(TimetableLesson, lesson_id)
    if x.timetable_id != table.id:
        raise HTTPException(404, "Lesson not found")
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "timetable.lesson_removed", "timetable", table.id, **lesson_out(x))
    ctx.db.delete(x)
    ctx.db.commit()
    return {"ok": True}


@router.post("/{timetable_id}/publish")
def publish(timetable_id: int, publish: bool = True, ctx: Ctx = Depends(require(*MANAGE))):
    """One timetable is live at a time: staff, learners and parents see that one."""
    table = _edit(ctx, timetable_id)
    if publish:
        live = _published(ctx.db, ctx.tenant_id)
        if live and live.id != table.id:
            live.is_published = False
            ctx.db.flush()
    table.is_published = publish
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "timetable.published" if publish else "timetable.hidden",
          "timetable", table.id, name=table.name)
    ctx.db.commit()
    return {"is_published": table.is_published}


@router.delete("/{timetable_id}")
def delete_timetable(timetable_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    table = ctx.get(Timetable, timetable_id)
    if table.is_published:
        raise HTTPException(409, "This timetable is live. Publish another one, or hide it, before deleting it.")
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "timetable.deleted", "timetable", table.id, name=table.name)
    ctx.db.delete(table)
    ctx.db.commit()
    return {"ok": True}
