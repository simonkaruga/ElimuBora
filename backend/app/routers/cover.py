"""Cover for absent teachers: who is away on a day, which lessons that leaves open, who is free, and telling them."""
from collections import defaultdict
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select

from ..deps import STAFF, Ctx, require
from ..models import (LeaveRequest, LessonCover, Room, StaffProfile, Subject, TeacherAbsence, Timetable,
                      TimetableLesson, User)
from ..services import messaging
from ..services import timetable as tt
from ..services.mpesa import EAT
from ..util import audit, now
from .timetable import HHMM, MANAGE, _bell_for, _blocked, _limits, _published, _streams, _teachers

router = APIRouter(prefix="/api/timetable", tags=["cover"])
ALL_DAY = ("00:00", "23:59")


def today() -> date:
    return datetime.now(EAT).date()


def _mask(start: str, end: str) -> int:
    return tt.span(tt.minutes(start), tt.minutes(end))


# ================================================================== who is away

def _absences(ctx: Ctx, day: date) -> list[dict]:
    """Entered by hand, and approved leave of staff whose HR record is linked to a login."""
    out = [{"id": a.id, "source": "entered", "user_id": a.user_id, "start": a.start, "end": a.end,
            "start_date": a.start_date, "end_date": a.end_date, "reason": a.reason}
           for a in ctx.db.scalars(select(TeacherAbsence).where(
               TeacherAbsence.tenant_id == ctx.tenant_id, TeacherAbsence.start_date <= day,
               TeacherAbsence.end_date >= day).order_by(TeacherAbsence.id))]
    for r, uid in ctx.db.execute(select(LeaveRequest, StaffProfile.user_id).join(
            StaffProfile, StaffProfile.id == LeaveRequest.staff_id).where(
            LeaveRequest.tenant_id == ctx.tenant_id, LeaveRequest.status == "approved",
            LeaveRequest.start_date <= day, LeaveRequest.end_date >= day, StaffProfile.user_id.is_not(None))):
        out.append({"id": None, "source": "leave", "user_id": uid, "start": None, "end": None,
                    "start_date": r.start_date, "end_date": r.end_date, "reason": "Approved leave"})
    names = dict(ctx.db.execute(select(User.id, User.full_name).where(User.id.in_({x["user_id"] for x in out}
                                                                                  or {0}))).all())
    return sorted(({**x, "name": names[x["user_id"]]} for x in out), key=lambda x: x["name"])


class AbsenceIn(BaseModel):
    user_id: int
    start_date: date
    end_date: date
    start: str | None = Field(None, pattern=HHMM)  # part of the day only
    end: str | None = Field(None, pattern=HHMM)
    reason: str | None = Field(None, max_length=200)

    @model_validator(mode="after")
    def order(self):
        if self.end_date < self.start_date:
            raise ValueError("The absence ends before it starts")
        if (self.end_date - self.start_date).days > 366:
            raise ValueError("That is more than a year")
        if bool(self.start) != bool(self.end):
            raise ValueError("Give both times, or neither for the whole day")
        if self.start and tt.minutes(self.end) <= tt.minutes(self.start):
            raise ValueError("The time away ends before it starts")
        return self


@router.post("/absences")
def add_absence(body: AbsenceIn, ctx: Ctx = Depends(require(*MANAGE))):
    if body.user_id not in _teachers(ctx.db, ctx.tenant_id):
        raise HTTPException(404, "Teacher not found")
    a = TeacherAbsence(tenant_id=ctx.tenant_id, created_by=ctx.user.id, **body.model_dump())
    ctx.db.add(a)
    ctx.db.flush()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "cover.absence_added", "teacher_absence", a.id, teacher_id=a.user_id,
          start_date=a.start_date.isoformat(), end_date=a.end_date.isoformat())
    ctx.db.commit()
    return {"id": a.id}


@router.delete("/absences/{absence_id}")
def remove_absence(absence_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    """The teacher is back. Cover already arranged is listed as no longer needed until someone clears it."""
    a = ctx.get(TeacherAbsence, absence_id)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "cover.absence_removed", "teacher_absence", a.id, teacher_id=a.user_id)
    ctx.db.delete(a)
    ctx.db.commit()
    return {"ok": True}


# ================================================================== the day

class Day:
    """One school day: every teacher's lessons, who is away, and the cover arranged so far."""

    def __init__(self, ctx: Ctx, day: date):
        db, t = ctx.db, ctx.tenant_id
        self.ctx, self.day = ctx, day
        self.table = _published(db, t)
        self.names = _teachers(db, t)
        self.limits = _limits(db, t)
        self.absences = _absences(ctx, day)
        self.away: dict[int, int] = defaultdict(int)
        for a in self.absences:
            self.away[a["user_id"]] |= _mask(a["start"] or ALL_DAY[0], a["end"] or ALL_DAY[1])
        self.teaching: dict[int, list[dict]] = defaultdict(list)  # teacher -> lessons that day, in order
        self.classes_of: dict[int, set] = defaultdict(set)  # teacher -> classes they teach in the week
        self.subjects_of: dict[int, set] = defaultdict(set)
        if self.table:
            self._read()
        self.covers = list(db.scalars(select(LessonCover).where(LessonCover.tenant_id == t, LessonCover.day == day)
                                      .order_by(LessonCover.start, LessonCover.id)))
        self.recent = dict(db.execute(select(LessonCover.cover_id, func.count()).where(
            LessonCover.tenant_id == t, LessonCover.cover_id.is_not(None), LessonCover.day < day,
            LessonCover.day >= day - timedelta(days=30)).group_by(LessonCover.cover_id)).all())

    def _read(self) -> None:
        db, t = self.ctx.db, self.ctx.tenant_id
        streams = {s["id"]: s for s in _streams(db, t)}
        subjects = {s.id: s.name for s in db.scalars(select(Subject).where(Subject.tenant_id == t))}
        rooms = {r.id: r.name for r in db.scalars(select(Room).where(Room.tenant_id == t))}
        found: dict[tuple, dict] = {}
        for x in db.scalars(select(TimetableLesson).where(TimetableLesson.timetable_id == self.table.id,
                                                          TimetableLesson.teacher_id.is_not(None))
                            .order_by(TimetableLesson.day, TimetableLesson.period, TimetableLesson.stream_id)):
            self.classes_of[x.teacher_id].add(x.stream_id)
            self.subjects_of[x.teacher_id].add(x.subject_id)
            if x.day != self.day.weekday():
                continue
            p = _bell_for(self.table.bells, streams[x.stream_id]["level"])["periods"][x.period]
            # a joint lesson is one lesson with several classes
            one = found.setdefault((x.teacher_id, p["start"]), {
                "absent_id": x.teacher_id, "start": p["start"], "end": p["end"], "subject_id": x.subject_id,
                "subject": subjects[x.subject_id], "room": rooms.get(x.room_id), "stream_ids": [], "classes": ""})
            one["stream_ids"].append(x.stream_id)
            one["classes"] = ", ".join(streams[s]["label"] for s in one["stream_ids"])
        for (who, _start), one in sorted(found.items(), key=lambda kv: kv[0][1]):
            self.teaching[who].append(one)

    def open_lessons(self) -> list[dict]:
        """Lessons whose teacher is away then."""
        out = [x for who, m in self.away.items() for x in self.teaching.get(who, [])
               if _mask(x["start"], x["end"]) & m]
        return sorted(out, key=lambda x: (x["start"], x["classes"]))

    def cover_of(self, x: dict) -> LessonCover | None:
        return next((c for c in self.covers if (c.absent_id, c.start) == (x["absent_id"], x["start"])), None)

    def busy(self, who: int, x: dict) -> str | None:
        """Why this teacher cannot take lesson x."""
        m, name = _mask(x["start"], x["end"]), self.names.get(who, "This teacher")
        if self.away.get(who, 0) & m:
            return f"{name} is away then"
        for y in self.teaching.get(who, []):
            if _mask(y["start"], y["end"]) & m:
                return f"{name} is teaching {y['classes']} then"
        for c in self.covers:
            if c.cover_id == who and _mask(c.start, c.end) & m and (c.absent_id, c.start) != (x["absent_id"],
                                                                                             x["start"]):
                return f"{name} is already covering {c.classes} then"
        return None

    def lessons_today(self, who: int) -> int:
        away = self.away.get(who, 0)
        return sum(1 for y in self.teaching.get(who, []) if not _mask(y["start"], y["end"]) & away) \
            + sum(1 for c in self.covers if c.cover_id == who)

    def caution(self, who: int, x: dict) -> str | None:
        limit = self.limits.get(who)
        if not limit:
            return None
        if _blocked(limit).get(self.day.weekday(), 0) & _mask(x["start"], x["end"]):
            return "marked as not available then"
        if limit.max_per_day and self.lessons_today(who) >= limit.max_per_day:
            return f"already at their limit of {limit.max_per_day} lessons"
        return None

    def suggestions(self, x: dict) -> list[dict]:
        """Everyone free, best first: people who teach in this timetable, within their limits, who know the class
        or the subject, with the lightest day and the fewest covers in the last 30 days."""
        out = []
        for who, name in self.names.items():
            if who == x["absent_id"] or self.busy(who, x):
                continue
            knows = bool(self.classes_of[who] & set(x["stream_ids"])) if who in self.classes_of else False
            same = who in self.subjects_of and x["subject_id"] in self.subjects_of[who]
            caution, n, past = self.caution(who, x), self.lessons_today(who), self.recent.get(who, 0)
            why = [w for w, yes in (("teaches this class", knows), ("teaches this subject", same)) if yes]
            why.append(f"{n} lesson{'' if n == 1 else 's'} today")
            if past:
                why.append(f"{past} cover{'' if past == 1 else 's'} in 30 days")
            # the other half of a double lesson, or the same class later in the day
            same_class = any(c.cover_id == who and (c.absent_id, c.classes) == (x["absent_id"], x["classes"])
                             for c in self.covers)
            score = n + 0.7 * past - 2 * knows - 1.5 * same - 3 * same_class
            out.append(((who not in self.classes_of, caution is not None, score, name),
                        {"id": who, "name": name, "why": ", ".join(why), "caution": caution,
                         "auto": who in self.classes_of and caution is None}))
        return [x for _, x in sorted(out, key=lambda o: o[0])]


def cover_out(c: LessonCover, names: dict[int, str]) -> dict:
    return {"id": c.id, "day": c.day, "start": c.start, "end": c.end, "classes": c.classes, "subject": c.subject,
            "room": c.room, "note": c.note, "cover_id": c.cover_id, "cover": names.get(c.cover_id),
            "absent_id": c.absent_id, "absent": names.get(c.absent_id), "notified_at": c.notified_at}


def _names(ctx: Ctx, covers: list[LessonCover]) -> dict[int, str]:
    ids = {c.cover_id for c in covers} | {c.absent_id for c in covers}
    return dict(ctx.db.execute(select(User.id, User.full_name).where(User.id.in_(ids - {None} or {0}))).all())


def _day_out(d: Day) -> dict:
    lessons = d.open_lessons()
    used = {c.id for x in lessons if (c := d.cover_of(x))}
    names = _names(d.ctx, d.covers)
    return {"day": d.day, "weekday": tt.DAYS[d.day.weekday()] if d.day.weekday() < 6 else "Sunday",
            "timetable": d.table.name if d.table else None, "absences": d.absences,
            "teachers": [{"id": i, "name": n} for i, n in d.names.items()],
            "lessons": [{**{k: x[k] for k in ("absent_id", "start", "end", "subject", "classes", "room")},
                         "absent": d.names.get(x["absent_id"]) or "A former teacher",
                         # the covering teacher may have been marked away since
                         "cover": {**cover_out(c, names), "problem": d.busy(c.cover_id, x) if c.cover_id else None}
                         if (c := d.cover_of(x)) else None,
                         "free": d.suggestions(x)} for x in lessons],
            "not_needed": [cover_out(c, names) for c in d.covers if c.id not in used]}


@router.get("/cover")
def cover_day(day: date | None = None, ctx: Ctx = Depends(require(*MANAGE))):
    return _day_out(Day(ctx, day or today()))


@router.get("/cover/my")
def my_covers(ctx: Ctx = Depends(require(*STAFF))):
    """Lessons the person signed in is covering, from today on."""
    rows = list(ctx.db.scalars(select(LessonCover).where(
        LessonCover.tenant_id == ctx.tenant_id, LessonCover.cover_id == ctx.user.id, LessonCover.day >= today())
        .order_by(LessonCover.day, LessonCover.start)))
    names = _names(ctx, rows)
    return [cover_out(c, names) for c in rows]


# ================================================================== arranging it

def _edit(ctx: Ctx, day: date) -> Day:
    """One person arranges cover at a time, so nobody is given two classes at once."""
    table = _published(ctx.db, ctx.tenant_id)
    if table is None:
        raise HTTPException(409, "Publish a timetable first")
    if day < today():
        raise HTTPException(422, "That day is over")
    ctx.db.scalar(select(Timetable.id).where(Timetable.id == table.id).with_for_update())
    return Day(ctx, day)


def _when(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def _text(ctx: Ctx, user_id: int, body: str) -> bool:
    phone = ctx.db.scalar(select(User.phone).where(User.id == user_id))
    msg = messaging.send(ctx.db, ctx.tenant_id, phone or "", f"{ctx.tenant.name}: {body}", kind="cover")
    return bool(msg and msg.status == "sent")


def _release(ctx: Ctx, c: LessonCover) -> None:
    """Tell a teacher who was already told about a cover that it is off."""
    if c.cover_id and c.notified_at and c.day >= today():
        _text(ctx, c.cover_id, f"You no longer need to cover {c.classes} {c.subject} on {_when(c.day)} at {c.start}.")
    c.notified_at = None


class CoverIn(BaseModel):
    day: date
    absent_id: int
    start: str = Field(pattern=HHMM)
    cover_id: int | None = None
    note: str | None = Field(None, max_length=200)  # e.g. "Class to do exercise 4 in the library"


def _set(d: Day, x: dict, cover_id: int | None, note: str | None) -> LessonCover:
    c = d.cover_of(x)
    if c is None:
        c = LessonCover(tenant_id=d.ctx.tenant_id, day=d.day, absent_id=x["absent_id"], start=x["start"],
                        created_by=d.ctx.user.id)
        d.ctx.db.add(c)
        d.covers.append(c)
    elif c.cover_id != cover_id:
        _release(d.ctx, c)
    c.cover_id, c.note = cover_id, note
    c.end, c.classes, c.subject, c.room = x["end"], x["classes"][:300], x["subject"], x["room"]
    return c


@router.put("/cover")
def set_cover(body: CoverIn, ctx: Ctx = Depends(require(*MANAGE))):
    """Give a lesson to a teacher, or leave the class with work (a note and no teacher)."""
    d = _edit(ctx, body.day)
    x = next((x for x in d.open_lessons() if (x["absent_id"], x["start"]) == (body.absent_id, body.start)), None)
    if x is None:
        raise HTTPException(404, "That lesson does not need cover any more")
    note = (body.note or "").strip() or None
    if body.cover_id is None and note is None:
        raise HTTPException(422, "Choose a teacher, or say what the class will do")
    if body.cover_id is not None:
        if body.cover_id not in d.names:
            raise HTTPException(422, "Choose a teacher at this school")
        why = d.busy(body.cover_id, x)
        if why:
            raise HTTPException(409, why)
    _set(d, x, body.cover_id, note)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "cover.set", "user", body.absent_id, day=body.day.isoformat(),
          start=body.start, cover_id=body.cover_id)
    ctx.db.commit()
    return _day_out(Day(ctx, body.day))


@router.delete("/cover/{cover_id}")
def clear_cover(cover_id: int, ctx: Ctx = Depends(require(*MANAGE))):
    c = ctx.get(LessonCover, cover_id)
    day = c.day
    _release(ctx, c)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "cover.cleared", "user", c.absent_id, day=day.isoformat(), start=c.start,
          cover_id=c.cover_id)
    ctx.db.delete(c)
    ctx.db.commit()
    return _day_out(Day(ctx, day))


class DayIn(BaseModel):
    day: date


@router.post("/cover/fill")
def fill_cover(body: DayIn, ctx: Ctx = Depends(require(*MANAGE))):
    """Give every open lesson to the best free teacher. Lessons with the fewest choices go first; what is already
    arranged is kept."""
    d = _edit(ctx, body.day)
    todo, filled = [x for x in d.open_lessons() if d.cover_of(x) is None], 0
    while todo:
        options = [(x, [s for s in d.suggestions(x) if s["auto"]]) for x in todo]
        x, free = min(options, key=lambda o: len(o[1]))
        todo.remove(x)
        if free:
            _set(d, x, free[0]["id"], None)
            filled += 1
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "cover.filled", "timetable", d.table.id, day=body.day.isoformat(),
          lessons=filled)
    ctx.db.commit()
    return {"filled": filled, **_day_out(Day(ctx, body.day))}


@router.post("/cover/notify")
def notify_cover(body: DayIn, ctx: Ctx = Depends(require(*MANAGE))):
    """One SMS to each covering teacher with all their new lessons."""
    d = _edit(ctx, body.day)
    needed = {c.id for x in d.open_lessons() if (c := d.cover_of(x))}
    by_teacher: dict[int, list[LessonCover]] = defaultdict(list)
    for c in d.covers:
        if c.cover_id and c.id in needed and not c.notified_at:
            by_teacher[c.cover_id].append(c)
    sent, failed = 0, []
    for who, rows in by_teacher.items():
        each = "; ".join(f"{c.start}-{c.end} {c.classes} {c.subject}" + (f" ({c.room})" if c.room else "")
                         + (f": {c.note}" if c.note else "") for c in rows)
        if _text(ctx, who, f"Please cover on {_when(body.day)}: {each}."):
            sent += 1
            for c in rows:
                c.notified_at = now()
        else:
            failed.append(d.names.get(who, "A teacher"))
    ctx.db.commit()
    return {"sent": sent, "failed": failed, **_day_out(Day(ctx, body.day))}
