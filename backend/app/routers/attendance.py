from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import selectinload
from sqlalchemy import func, select

from ..deps import STAFF, Ctx, require
from ..models import AttendanceRecord, Learner, Stream
from ..services import messaging, push

router = APIRouter(prefix="/api/attendance", tags=["attendance"])


@router.get("/stream/{stream_id}")
def register(stream_id: int, day: date | None = None, ctx: Ctx = Depends(require(*STAFF))):
    stream = ctx.get(Stream, stream_id)
    day = day or date.today()
    learners = ctx.db.scalars(select(Learner).where(Learner.stream_id == stream.id, Learner.status == "active")
                              .order_by(Learner.first_name, Learner.last_name)).all()
    marks = {r.learner_id: r for r in ctx.db.scalars(select(AttendanceRecord).where(
        AttendanceRecord.learner_id.in_([l.id for l in learners]), AttendanceRecord.day == day))} if learners else {}
    return {"stream": {"id": stream.id, "name": f"{stream.grade.name} {stream.name}"}, "day": day,
            "marked": bool(marks),
            "learners": [{"learner_id": l.id, "admission_no": l.admission_no, "name": l.full_name,
                          "status": marks[l.id].status if l.id in marks else None,
                          "note": marks[l.id].note if l.id in marks else None} for l in learners]}


class Mark(BaseModel):
    learner_id: int
    status: str = Field(pattern="^(present|absent|late|excused)$")
    note: str | None = None


class RegisterIn(BaseModel):
    stream_id: int
    day: date
    marks: list[Mark]
    notify_absent: bool = True
    client_id: str | None = None  # offline queue id, so a resent batch is harmless


@router.post("")
def save_register(body: RegisterIn, ctx: Ctx = Depends(require(*STAFF))):
    """Upsert a class register. Teachers' phones queue this offline and send it when back online."""
    stream = ctx.get(Stream, body.stream_id)
    if body.day > date.today() + timedelta(days=1):
        raise HTTPException(422, "Cannot mark attendance for a future date")
    learners = {l.id: l for l in ctx.db.scalars(select(Learner).where(Learner.tenant_id == ctx.tenant_id,
                                                                      Learner.id.in_([m.learner_id for m in body.marks])))}
    existing = {r.learner_id: r for r in ctx.db.scalars(select(AttendanceRecord).where(
        AttendanceRecord.learner_id.in_(list(learners)), AttendanceRecord.day == body.day))}
    newly_absent = []
    for m in body.marks:
        if m.learner_id not in learners:
            continue
        rec = existing.get(m.learner_id)
        was = rec.status if rec else None
        if rec is None:
            rec = AttendanceRecord(tenant_id=ctx.tenant_id, learner_id=m.learner_id, day=body.day,
                                   stream_id=stream.id, status=m.status)
            ctx.db.add(rec)
        rec.status, rec.note, rec.marked_by = m.status, m.note, ctx.user.id
        if m.status == "absent" and was != "absent":
            newly_absent.append(learners[m.learner_id])
    sms = 0
    if body.day == date.today() and not body.notify_absent:  # no SMS asked for: app users still hear
        for l in newly_absent:
            push.to_guardians(ctx.db, [l.id], ctx.tenant.name, f"{l.first_name} was marked absent today "
                              f"({body.day:%d %b}).", "absence", {"learner_id": l.id})
    if body.notify_absent and body.day == date.today():
        template = (ctx.tenant.settings or {}).get("absence_template") or \
            "{school}: {learner} was marked absent today ({date})."
        for l in newly_absent:
            text = messaging.render(template, school=ctx.tenant.name, learner=l.first_name,
                                    date=body.day.strftime("%d %b"))
            for ph in messaging.guardian_phones(ctx.db, l.id, primary_only=True):
                if messaging.send(ctx.db, ctx.tenant_id, ph, text, kind="absence", learner_id=l.id):
                    sms += 1
    ctx.db.commit()
    return {"saved": len(body.marks), "absence_sms": sms, "client_id": body.client_id}


@router.get("/summary")
def summary(day: date | None = None, ctx: Ctx = Depends(require(*STAFF))):
    """Per-stream completion and rates for a day: which classes have not marked the register yet."""
    day = day or date.today()
    streams = ctx.db.scalars(select(Stream).where(Stream.tenant_id == ctx.tenant_id)
                             .options(selectinload(Stream.grade))).all()  # one query for all their grades
    counts = dict(ctx.db.execute(select(Learner.stream_id, func.count()).where(
        Learner.tenant_id == ctx.tenant_id, Learner.status == "active").group_by(Learner.stream_id)).all())
    stats = {}
    for sid, status, n in ctx.db.execute(select(AttendanceRecord.stream_id, AttendanceRecord.status, func.count())
                                         .where(AttendanceRecord.tenant_id == ctx.tenant_id,
                                                AttendanceRecord.day == day)
                                         .group_by(AttendanceRecord.stream_id, AttendanceRecord.status)):
        stats.setdefault(sid, {})[status] = n
    rows = []
    for s in sorted(streams, key=lambda s: (s.grade.order, s.name)):
        st = stats.get(s.id, {})
        marked = sum(st.values())
        rows.append({"stream_id": s.id, "name": f"{s.grade.name} {s.name}", "learners": counts.get(s.id, 0),
                     "marked": marked, "present": st.get("present", 0) + st.get("late", 0),
                     "absent": st.get("absent", 0), "done": marked > 0})
    total_marked = sum(r["marked"] for r in rows)
    present = sum(r["present"] for r in rows)
    return {"day": day, "streams": rows, "rate": round(present / total_marked * 100, 1) if total_marked else None,
            "streams_done": sum(r["done"] for r in rows), "streams_total": len(rows)}


@router.get("/learner/{learner_id}")
def learner_history(learner_id: int, ctx: Ctx = Depends(require(*STAFF))):
    ctx.get(Learner, learner_id)
    rows = ctx.db.scalars(select(AttendanceRecord).where(AttendanceRecord.learner_id == learner_id)
                          .order_by(AttendanceRecord.day.desc()).limit(120)).all()
    return [{"day": r.day, "status": r.status, "note": r.note} for r in rows]
