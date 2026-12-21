"""Timetable: the school day, rooms, who teaches what to which class, the generator, hand edits and publishing."""
import time
from collections import defaultdict
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session, selectinload

from ..deps import ACADEMIC, ADMIN, STAFF, Ctx, require
from ..models import (LEVELS, BellSchedule, BlockChoice, Grade, Learner, LessonBlock, LessonBlockClass,
                      LessonBlockOption, Membership, Room, Stream, Subject, TeacherLimit, TeachingLoad, Timetable,
                      TimetableLesson, User)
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


def _blocks(db: Session, tenant_id: int) -> list[LessonBlock]:
    return list(db.scalars(select(LessonBlock).where(LessonBlock.tenant_id == tenant_id).order_by(LessonBlock.id)
                           .options(selectinload(LessonBlock.classes), selectinload(LessonBlock.options))))


@dataclass
class Need:
    """What has to be timetabled: a class's subject, or a block of classes taught at the same time."""
    key: int  # teaching load id, or minus the block id
    streams: tuple[int, ...]
    options: list  # [(subject_id, teacher_id, room_id, option id or None)]
    lessons: int
    doubles: int
    block: LessonBlock | None = None


def _needs(db: Session, tenant_id: int) -> list[Need]:
    return [Need(x.id, (x.stream_id,), [(x.subject_id, x.teacher_id, x.room_id, None)], x.lessons, x.doubles)
            for x in _loads(db, tenant_id)] + \
           [Need(-b.id, tuple(c.stream_id for c in b.classes),
                 [(o.subject_id, o.teacher_id, o.room_id, o.id) for o in b.options], b.lessons, b.doubles, b)
            for b in _blocks(db, tenant_id) if b.classes and b.options]


def _rows(n: Need, tenant_id: int) -> list[TimetableLesson]:
    """One lesson row for every class and option, not yet placed."""
    return [TimetableLesson(tenant_id=tenant_id, stream_id=sid, subject_id=subj, teacher_id=who, room_id=room,
                            locked=False, block_id=n.block.id if n.block else None,
                            block_name=n.block.name if n.block else None, option=k, option_id=oid)
            for sid in n.streams for k, (subj, who, room, oid) in enumerate(n.options)]


def _shared_bell(n: Need, bell_of: dict) -> dict | None:
    """The lesson times of the need's classes, when they all keep the same ones."""
    first = bell_of.get(n.streams[0])
    return first if all(bell_of.get(s) is first for s in n.streams) else None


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
            "blocks": [block_out(db, b) for b in _blocks(db, t)],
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


def block_out(db: Session, b: LessonBlock) -> dict:
    chosen = dict(db.execute(select(BlockChoice.option_id, func.count()).join(
        Learner, Learner.id == BlockChoice.learner_id).where(BlockChoice.block_id == b.id, Learner.status == "active",
                                                             Learner.stream_id.in_([c.stream_id for c in b.classes]))
        .group_by(BlockChoice.option_id)).all())
    return {"id": b.id, "name": b.name, "lessons": b.lessons, "doubles": b.doubles,
            "stream_ids": [c.stream_id for c in b.classes],
            "options": [{"id": o.id, "subject_id": o.subject_id, "teacher_id": o.teacher_id, "room_id": o.room_id,
                         "learners": chosen.get(o.id, 0)} for o in b.options]}


class OptionIn(BaseModel):
    id: int | None = None  # keeps the learners who chose it
    subject_id: int
    teacher_id: int | None = None
    room_id: int | None = None


class BlockIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    stream_ids: list[int] = Field(min_length=1, max_length=30)
    options: list[OptionIn] = Field(min_length=1, max_length=15)
    lessons: int = Field(ge=1, le=20)
    doubles: int = Field(0, ge=0, le=10)


def _save_block(ctx: Ctx, b: LessonBlock, body: BlockIn) -> dict:
    db, t = ctx.db, ctx.tenant_id
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Name the block")
    if len(set(body.stream_ids)) != len(body.stream_ids):
        raise HTTPException(422, "A class is listed twice")
    if len(body.stream_ids) == 1 and len(body.options) == 1:
        raise HTTPException(422, "One class with one subject is an ordinary lesson. Add another class or option")
    if body.doubles * 2 > body.lessons:
        raise HTTPException(422, f"{body.doubles} double lessons need at least {body.doubles * 2} lessons")
    level = {s["id"]: s["level"] for s in _streams(db, t)}
    if any(s not in level for s in body.stream_ids):
        raise HTTPException(404, "Class not found")
    bells = _bells(db, t)
    if bells and len({id(_bell_for(bells, level[s])) for s in body.stream_ids}) > 1:
        raise HTTPException(422, "These classes keep different lesson times, so they cannot be taught together")
    teachers = _teachers(db, t)
    for what, ids in (("teacher", [o.teacher_id for o in body.options if o.teacher_id]),
                      ("room", [o.room_id for o in body.options if o.room_id])):
        if len(set(ids)) != len(ids):
            raise HTTPException(422, f"The options run at the same time, so each needs its own {what}")
    have = {o.id: o for o in b.options}
    keep = []
    for k, o in enumerate(body.options):
        ctx.get(Subject, o.subject_id)
        if o.teacher_id and o.teacher_id not in teachers:
            raise HTTPException(422, "Choose teachers at this school")
        if o.room_id:
            ctx.get(Room, o.room_id)
        if o.id is not None and o.id not in have:
            raise HTTPException(422, "That option belongs to another block")
        row = have.pop(o.id, None) or LessonBlockOption(tenant_id=t)
        if row.id and row.subject_id != o.subject_id:
            # a different subject: the learners did not choose this one
            db.execute(delete(BlockChoice).where(BlockChoice.option_id == row.id))
        row.position, row.subject_id, row.teacher_id, row.room_id = k, o.subject_id, o.teacher_id, o.room_id
        keep.append(row)
    was = {c.stream_id: c for c in b.classes}
    b.name, b.lessons, b.doubles, b.options = name, body.lessons, body.doubles, keep
    b.classes = [was.get(s) or LessonBlockClass(tenant_id=t, stream_id=s) for s in body.stream_ids]
    db.add(b)
    db.flush()
    audit(db, t, ctx.user.id, "timetable.block_saved", "lesson_block", b.id, name=name)
    db.commit()
    return block_out(db, b)


@router.post("/blocks")
def add_block(body: BlockIn, ctx: Ctx = Depends(require(*MANAGE))):
    """Classes taught together: a joint lesson (one option) or an option block (several)."""
    return _save_block(ctx, LessonBlock(tenant_id=ctx.tenant_id), body)


@router.put("/blocks/{block_id}")
def save_block(block_id: int, body: BlockIn, ctx: Ctx = Depends(require(*MANAGE))):
    return _save_block(ctx, ctx.get(LessonBlock, block_id), body)


@router.delete("/blocks/{block_id}")
def delete_block(block_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    """Timetables already made keep their lessons; new ones leave the block out."""
    b = ctx.get(LessonBlock, block_id)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "timetable.block_deleted", "lesson_block", b.id, name=b.name)
    ctx.db.delete(b)
    ctx.db.commit()
    return {"ok": True}


def _block_learners(db: Session, b: LessonBlock) -> list[Learner]:
    return list(db.scalars(select(Learner).where(Learner.tenant_id == b.tenant_id, Learner.status == "active",
                                                 Learner.stream_id.in_([c.stream_id for c in b.classes]))
                           .order_by(Learner.first_name, Learner.last_name)))


@router.get("/blocks/{block_id}/learners")
def block_learners(block_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    """Who takes which option."""
    b = ctx.get(LessonBlock, block_id)
    chosen = dict(ctx.db.execute(select(BlockChoice.learner_id, BlockChoice.option_id)
                                 .where(BlockChoice.block_id == b.id)).all())
    return [{"id": l.id, "name": l.full_name, "admission_no": l.admission_no, "stream_id": l.stream_id,
             "option_id": chosen.get(l.id)} for l in _block_learners(ctx.db, b)]


class ChoicesIn(BaseModel):
    choices: dict[int, int | None]  # learner id -> option id; null clears it


@router.put("/blocks/{block_id}/learners")
def save_choices(block_id: int, body: ChoicesIn, ctx: Ctx = Depends(require(*MANAGE))):
    b = ctx.get(LessonBlock, block_id)
    ctx.db.scalar(select(LessonBlock.id).where(LessonBlock.id == b.id).with_for_update())
    options, learners = {o.id for o in b.options}, {l.id for l in _block_learners(ctx.db, b)}
    have = {c.learner_id: c for c in ctx.db.scalars(select(BlockChoice).where(BlockChoice.block_id == b.id))}
    for lid, oid in body.choices.items():
        if lid not in learners or (oid is not None and oid not in options):
            raise HTTPException(422, "That learner or option is not in this block")
        row = have.get(lid)
        if oid is None:
            if row:
                ctx.db.delete(row)
        elif row:
            row.option_id = oid
        else:
            ctx.db.add(BlockChoice(tenant_id=ctx.tenant_id, block_id=b.id, learner_id=lid, option_id=oid))
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "timetable.choices_saved", "lesson_block", b.id,
          learners=len(body.choices))
    ctx.db.commit()
    return block_out(ctx.db, b)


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
    bells, streams, needs = _bells(db, t), _streams(db, t), _needs(db, t)
    teachers, limits = _teachers(db, t), _limits(db, t)
    by_stream, by_teacher, by_room = defaultdict(list), defaultdict(list), defaultdict(list)
    for x in needs:
        for sid in x.streams:
            by_stream[sid].append(x)
        for _subj, who, room, _oid in x.options:
            if who:
                by_teacher[who].append(x)
            if room:
                by_room[room].append(x)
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
        bare = sum(1 for x in mine for o in x.options if not o[1])
        if bare:
            say("warn", f"{s['label']}: {bare} subject{'s have' if bare > 1 else ' has'} no teacher yet.")
    for x in needs:
        if bells and x.block and _shared_bell(x, bell_of) is None:
            say("error", f"{x.block.name}: its classes keep different lesson times, so it cannot be placed.")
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
        used = [b for b in {id(b): b for x in mine for b in [bell_of[x.streams[0]]]}.values() if b]
        have = 0
        for d in range(6):
            free = max((sum(1 for p in b["periods"] if not p.get("break") and not tt.period_mask(p) & off.get(d, 0))
                        for b in used if d < b["days"]), default=0)
            have += min(free, cap) if cap else free
        if used and want > have:
            say("error", f"{name} has {want} lessons a week but is free for {have}.")
    for rid, mine in by_room.items():
        want = sum(x.lessons for x in mine)
        have = max((_lesson_periods(b) * b["days"] for b in (bell_of[x.streams[0]] for x in mine) if b), default=0)
        if have and want > have:
            say("error", f"{db.get(Room, rid).name} is needed for {want} lessons a week but has {have} periods.")
    rank = {"error": 0, "warn": 1, "info": 2}
    return {"problems": sorted(out, key=lambda x: rank[x["level"]]), "lessons": sum(x.lessons for x in needs),
            "can_generate": bool(bells and needs)}


# ================================================================== generating

class GenerateIn(BaseModel):
    name: str = Field("Timetable", min_length=1, max_length=120)
    keep_locked_from: int | None = None  # another timetable whose locked lessons stay where they are


def _keep(db: Session, old: Timetable, needs: list[Need], bell_of: dict, limits: dict) -> tuple[dict, int]:
    """Locked lessons of `old` that still make sense: {need key: [(day, period)]} and how many had to be let go."""
    by_key: dict = {(x.streams[0], x.options[0][0]): x for x in needs if not x.block}
    by_key |= {x.key: x for x in needs if x.block}
    level = {s["id"]: s["level"] for s in _streams(db, old.tenant_id)}
    kept: dict[int, list[tuple[int, int]]] = defaultdict(list)
    busy: dict[tuple, int] = defaultdict(int)
    dropped, seen = 0, set()
    for x in db.scalars(select(TimetableLesson).where(TimetableLesson.timetable_id == old.id, TimetableLesson.locked)
                        .order_by(TimetableLesson.day, TimetableLesson.period, TimetableLesson.id)):
        key = -x.block_id if x.block_id else (x.stream_id, x.subject_id)
        if (key, x.day, x.period) in seen:
            continue  # another row of a block already dealt with
        seen.add((key, x.day, x.period))
        need = by_key.get(key)
        bell = _shared_bell(need, bell_of) if need else None
        was = _bell_for(old.bells, level.get(x.stream_id, ""))
        now_p = None
        if need and bell and was and x.day < bell["days"] and x.period < len(was["periods"]):
            start = was["periods"][x.period]["start"]  # the bells may have changed: match by start time
            now_p = next((i for i, p in enumerate(bell["periods"]) if p["start"] == start and not p.get("break")), None)
        if now_p is None or len(kept[need.key]) >= need.lessons:
            dropped += 1
            continue
        m = tt.period_mask(bell["periods"][now_p])
        keys = [("s", s, x.day) for s in need.streams] + [("t", o[1], x.day) for o in need.options if o[1]] \
            + [("r", o[2], x.day) for o in need.options if o[2]]
        off = any(_blocked(limits.get(o[1])).get(x.day, 0) & m for o in need.options if o[1])
        if off or any(busy[k] & m for k in keys):
            dropped += 1
            continue
        for k in keys:
            busy[k] |= m
        kept[need.key].append((x.day, now_p))
    return kept, dropped


@router.post("/generate")
def generate(body: GenerateIn, ctx: Ctx = Depends(require(*MANAGE))):
    db, t = ctx.db, ctx.tenant_id
    bells, needs = _bells(db, t), _needs(db, t)
    old = ctx.get(Timetable, body.keep_locked_from) if body.keep_locked_from else None
    if not bells:
        raise HTTPException(422, "Set the school day first: lesson times and breaks")
    if not needs:
        raise HTTPException(422, "Enter what each class takes first")
    queued = jobs.maybe_queue(ctx, "timetable.generate", body, sum(x.lessons for x in needs))
    if queued:
        return queued
    level = {s["id"]: s["level"] for s in _streams(db, t)}
    bell_of = {sid: b for sid in level if (b := _bell_for(bells, level[sid]))}
    limits = _limits(db, t)
    active = _teachers(db, t)
    kept, dropped = _keep(db, old, needs, bell_of, limits) if old else ({}, 0)
    units: list[tt.Unit] = []
    for x in needs:
        bell = _shared_bell(x, bell_of)
        if bell is None:
            continue  # shown under missing
        x.options = [(subj, who if who in active else None, room, oid) for subj, who, room, oid in x.options]
        who = tuple(o[1] for o in x.options if o[1])
        rooms = tuple(o[2] for o in x.options if o[2])

        def unit(size=1, fixed=None, x=x, who=who, rooms=rooms):
            return tt.Unit(classes=x.streams, load=x.key, teachers=who, rooms=rooms, size=size, fixed=fixed)

        locks = kept.get(x.key, [])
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
    need_of = {x.key: x for x in needs}
    for i, (day, period) in placed.items():
        u = units[i]
        for k in range(u.size):
            for row in _rows(need_of[u.load], t):
                row.timetable_id, row.day, row.period, row.locked = table.id, day, period + k, u.fixed is not None
                db.add(row)
    db.flush()
    audit(db, t, ctx.user.id, "timetable.generated", "timetable", table.id, name=table.name)
    db.commit()
    missing = _missing(db, table)
    return {"id": table.id, "name": table.name, "lessons": sum(x.lessons for x in needs),
            "placed": sum(units[i].size for i in placed), "missing": missing, "locks_dropped": dropped,
            "seconds": round(time.monotonic() - t0, 1)}


def _missing(db: Session, table: Timetable) -> list[dict]:
    """Lessons the classes should have (as entered now) that are not in this timetable."""
    of = TimetableLesson.timetable_id == table.id
    have = {(s, b): n for s, b, n in db.execute(
        select(TimetableLesson.stream_id, TimetableLesson.subject_id, func.count())
        .where(of, TimetableLesson.block_id.is_(None))
        .group_by(TimetableLesson.stream_id, TimetableLesson.subject_id))}
    for b, _d, _p in db.execute(select(TimetableLesson.block_id, TimetableLesson.day, TimetableLesson.period)
                                .where(of, TimetableLesson.block_id.is_not(None)).distinct()):
        have[-b] = have.get(-b, 0) + 1
    out = []
    for x in _needs(db, table.tenant_id):
        n = x.lessons - have.get(x.key if x.block else (x.streams[0], x.options[0][0]), 0)
        if n > 0:
            out.append({"stream_ids": list(x.streams), "stream_id": x.streams[0], "lessons": n,
                        "subject_id": None if x.block else x.options[0][0],
                        "block_id": x.block.id if x.block else None, "name": x.block.name if x.block else None})
    return out


# ================================================================== reading

def lesson_out(x: TimetableLesson) -> dict:
    return {"id": x.id, "stream_id": x.stream_id, "subject_id": x.subject_id, "teacher_id": x.teacher_id,
            "room_id": x.room_id, "day": x.day, "period": x.period, "locked": x.locked,
            "block_id": x.block_id, "block_name": x.block_name, "option_id": x.option_id}


def _table_out(db: Session, table: Timetable, stream_id: int | None = None) -> dict:
    """The timetable with the names it needs; one class only when stream_id is given."""
    q = select(TimetableLesson).where(TimetableLesson.timetable_id == table.id)
    if stream_id:
        q = q.where(TimetableLesson.stream_id == stream_id)
    lessons = [lesson_out(x) for x in db.scalars(q.order_by(TimetableLesson.day, TimetableLesson.period,
                                                                 TimetableLesson.stream_id, TimetableLesson.option))]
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
    """The class's week, with only the learner's own subject where they have chosen one in an option block."""
    table = _published(ctx.db, ctx.tenant_id)
    if not table or not l.stream_id:
        return {"timetable": None}
    out = _table_out(ctx.db, table, l.stream_id)
    chosen = dict(ctx.db.execute(select(BlockChoice.block_id, BlockChoice.option_id)
                                 .where(BlockChoice.learner_id == l.id)).all())
    there = {x["option_id"] for x in out["lessons"]}
    # a choice made after this timetable, for an option it does not have, cannot narrow it
    chosen = {b: o for b, o in chosen.items() if o in there}
    out["lessons"] = [x for x in out["lessons"] if chosen.get(x["block_id"], x["option_id"]) == x["option_id"]]
    return {"timetable": out}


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
    piece = func.concat_ws("-", TimetableLesson.day, TimetableLesson.period, case(
        (TimetableLesson.block_id.is_not(None), func.concat("b", TimetableLesson.block_id)),
        else_=func.concat("s", TimetableLesson.stream_id)))  # a block counts once, whatever its size
    counts = dict(ctx.db.execute(select(TimetableLesson.timetable_id, func.count(piece.distinct()))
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

    def at(self, stream_id: int, day: int, period: int) -> list[TimetableLesson]:
        """What the class has then: nothing, one lesson, or every option of a block."""
        return [x for x in self.lessons if (x.stream_id, x.day, x.period) == (stream_id, day, period)]

    def piece(self, x: TimetableLesson) -> list[TimetableLesson]:
        """The rows that move with this one: all classes and options of a block, or just itself."""
        if not x.block_id:
            return [x]
        return [y for y in self.lessons if (y.block_id, y.day, y.period) == (x.block_id, x.day, x.period)]

    def clash(self, rows: list[TimetableLesson], day: int, period: int, ignore: set[int]) -> str | None:
        """Would these rows put a teacher or room in two places at that time?"""
        m = self.mask(rows[0].stream_id, period)
        who, rooms = {x.teacher_id for x in rows} - {None}, {x.room_id for x in rows} - {None}
        for x in self.lessons:
            if x.id in ignore or x.day != day or not self.mask(x.stream_id, x.period) & m:
                continue
            if x.teacher_id in who:
                return f"{self.names.get(x.teacher_id, 'The teacher')} is teaching {self.streams[x.stream_id]['label']}"
            if x.room_id in rooms:
                return f"{self.db.get(Room, x.room_id).name} is in use by {self.streams[x.stream_id]['label']}"
        return None

    def caution(self, rows: list[TimetableLesson], day: int, period: int, ignore: set[int]) -> str | None:
        """Allowed by hand, but worth saying."""
        m = self.mask(rows[0].stream_id, period)
        for who in dict.fromkeys(x.teacher_id for x in rows):
            limit = self.limits.get(who)
            if not limit:
                continue
            name = self.names.get(who, "The teacher")
            if m & _blocked(limit).get(day, 0):
                return f"{name} is marked as away then"
            n = len({self.mask(x.stream_id, x.period) for x in self.lessons
                     if x.teacher_id == who and x.day == day and x.id not in ignore}) + 1
            if limit.max_per_day and n > limit.max_per_day:
                return f"{name} would have {n} lessons that day (limit {limit.max_per_day})"
        return None


def _same(a: list[TimetableLesson], b: list[TimetableLesson]) -> bool:
    return {(x.stream_id, x.subject_id, x.teacher_id, x.room_id) for x in a} == \
        {(x.stream_id, x.subject_id, x.teacher_id, x.room_id) for x in b}


def _there(board: Board, rows: list[TimetableLesson], day: int, period: int) -> list[TimetableLesson]:
    """Everything that has to make way for these rows, blocks whole."""
    out: dict[int, TimetableLesson] = {}
    for s in dict.fromkeys(x.stream_id for x in rows):
        for x in board.at(s, day, period):
            out |= {y.id: y for y in board.piece(x)}
    return list(out.values())


def _try(board: Board, rows: list[TimetableLesson], day: int, period: int) -> dict:
    """Can these rows (a lesson, or a whole block) go to this slot? Swaps with what their classes have there.
    Rows may be not yet placed (no id, no day): then the slot must be empty."""
    x = rows[0]
    if x.id is not None and (x.day, x.period) == (day, period):
        return {"state": "here"}
    others = _there(board, rows, day, period)
    mine = {y.stream_id for y in rows}
    if others and x.id is None:
        busy = board.streams[next(y.stream_id for y in others if y.stream_id in mine)]["label"]
        return {"state": "no", "why": f"{busy} has a lesson then" if len(mine) > 1 else "The class has a lesson then"}
    if others and _same(others, rows):
        return {"state": "no", "why": "The same lesson is already there"}
    if any(y.locked for y in others):
        return {"state": "no", "why": "The lesson there is locked"}
    for y in others:  # a block there may bring classes that are busy at the time it would move to
        if y.stream_id not in mine and board.at(y.stream_id, x.day, x.period):
            return {"state": "no", "why": f"{y.block_name} is shared with {board.streams[y.stream_id]['label']}, "
                                          "which has a lesson at the other time"}
    ignore = {y.id for y in [*rows, *others] if y.id}
    why = board.clash(rows, day, period, ignore)
    if why is None and others:
        why = board.clash(others, x.day, x.period, ignore)
    if why:
        return {"state": "no", "why": why}
    note = board.caution(rows, day, period, ignore)
    if note is None and others:
        note = board.caution(others, x.day, x.period, ignore)
    out: dict = {"state": "swap" if others else "free", **({"note": note} if note else {})}
    if others:
        out["with"] = ", ".join(dict.fromkeys(board.streams[y.stream_id]["label"] for y in others))
    return out


def _options(board: Board, rows: list[TimetableLesson]) -> list[dict]:
    b = board.bell(rows[0].stream_id)
    return [{"day": d, "period": p, **_try(board, rows, d, p)}
            for d in range(b["days"]) for p in tt.starts(b["periods"], 1)] if b else []


@router.get("/{timetable_id}/lessons/{lesson_id}/options")
def move_options(timetable_id: int, lesson_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    """For every period of the class: can this lesson go there, would it swap, or why not."""
    board = Board(ctx.db, ctx.get(Timetable, timetable_id))
    x = next((x for x in board.lessons if x.id == lesson_id), None)
    if x is None:
        raise HTTPException(404, "Lesson not found")
    return _options(board, board.piece(x))


@router.get("/{timetable_id}/options")
def place_options(timetable_id: int, stream_id: int | None = None, subject_id: int | None = None,
                  block_id: int | None = None, ctx: Ctx = Depends(require(*MANAGE))):
    """The same, for a lesson or block that is not in the timetable yet."""
    board = Board(ctx.db, ctx.get(Timetable, timetable_id))
    return _options(board, _new_rows(ctx, board, stream_id, subject_id, block_id))


def _new_rows(ctx: Ctx, board: Board, stream_id: int | None, subject_id: int | None,
              block_id: int | None) -> list[TimetableLesson]:
    if block_id:
        ctx.get(LessonBlock, block_id)
        need = next((x for x in _needs(ctx.db, ctx.tenant_id) if x.key == -block_id), None)
        if need is None:
            raise HTTPException(422, "This block has no classes or options")
        if len({id(board.bell(s)) for s in need.streams}) > 1:
            raise HTTPException(422, "The classes of this block keep different lesson times")
        return _rows(need, ctx.tenant_id)
    if not stream_id or not subject_id:
        raise HTTPException(422, "Choose the class and subject, or the block")
    ctx.get(Stream, stream_id)
    ctx.get(Subject, subject_id)
    load = ctx.db.scalar(select(TeachingLoad).where(TeachingLoad.stream_id == stream_id,
                                                    TeachingLoad.subject_id == subject_id))
    return [TimetableLesson(tenant_id=ctx.tenant_id, stream_id=stream_id, subject_id=subject_id, option=0,
                            locked=False, teacher_id=load.teacher_id if load else None,
                            room_id=load.room_id if load else None)]


class PlaceIn(BaseModel):
    stream_id: int | None = None
    subject_id: int | None = None
    block_id: int | None = None
    day: int = Field(ge=0, le=5)
    period: int = Field(ge=0, le=30)


@router.post("/{timetable_id}/lessons")
def place_lesson(timetable_id: int, body: PlaceIn, ctx: Ctx = Depends(require(*MANAGE))):
    table = _edit(ctx, timetable_id)
    board = Board(ctx.db, table)
    rows = _new_rows(ctx, board, body.stream_id, body.subject_id, body.block_id)
    board.slot(rows[0].stream_id, body.day, body.period)
    r = _try(board, rows, body.day, body.period)
    if r["state"] == "no":
        raise HTTPException(409, r["why"])
    for x in rows:
        x.timetable_id, x.day, x.period = table.id, body.day, body.period
    ctx.db.add_all(rows)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "timetable.lesson_added", "timetable", table.id, **body.model_dump())
    ctx.db.commit()
    return {**lesson_out(rows[0]), "note": r.get("note")}


class LessonPatch(BaseModel):
    day: int | None = Field(None, ge=0, le=5)
    period: int | None = Field(None, ge=0, le=30)
    locked: bool | None = None
    teacher_id: int | None = None
    room_id: int | None = None


@router.patch("/{timetable_id}/lessons/{lesson_id}")
def change_lesson(timetable_id: int, lesson_id: int, body: LessonPatch, ctx: Ctx = Depends(require(*MANAGE))):
    """Move (swapping with the lesson already there), lock, or change the teacher or room of one lesson.
    A block moves and locks whole; a new teacher or room goes to the chosen option, for all its classes."""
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
        group = [y for y in board.piece(x) if y.option == x.option]
        ids = {y.id for y in group}
        for y in group:
            y.teacher_id, y.room_id = who, room
        why = board.clash(group, x.day, x.period, ids)  # other options of the block count: they run at the same time
        if why:
            ctx.db.rollback()
            raise HTTPException(409, why)
        note = board.caution(group, x.day, x.period, ids)
    if body.day is not None and body.period is not None:
        board.slot(x.stream_id, body.day, body.period)
        rows = board.piece(x)
        r = _try(board, rows, body.day, body.period)
        if r["state"] == "no":
            ctx.db.rollback()
            raise HTTPException(409, r["why"])
        if r["state"] == "swap":
            for y in _there(board, rows, body.day, body.period):
                y.day, y.period = x.day, x.period
        for y in rows:
            y.day, y.period = body.day, body.period
        note = r.get("note")
    if body.locked is not None:
        for y in board.piece(x):
            y.locked = body.locked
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
    for y in Board(ctx.db, table).piece(x):
        ctx.db.delete(y)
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
