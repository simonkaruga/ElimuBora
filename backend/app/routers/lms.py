"""Learning: notes and links, homework with marking, and auto-marked online quizzes.
Learners sign in with the school code, their admission number and a PIN; parents follow along."""
import re
import secrets
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import ACADEMIC, STAFF, Ctx, require
from ..models import (Assignment, Grade, Learner, LearnerAccount, LmsResource, Membership, Quiz, QuizAttempt,
                      QuizQuestion, Stream, Subject, Submission, Tenant, User)
from ..security import hash_otp, make_token
from ..services import billing, messaging
from ..util import audit, now
from .auth import _lifetime, _membership_out
from .parent import my_learner_ids

router = APIRouter(prefix="/api/lms", tags=["lms"])
auth_router = APIRouter(prefix="/api/auth", tags=["auth"])

TEACH = (*ACADEMIC, "deputy")
MAX_PIN_FAILS = 5


def _pin_hash(learner_id: int, pin: str) -> str:
    return hash_otp(f"learner:{learner_id}", pin)


def _targets(db, item, learner: Learner) -> bool:
    return item.grade_id == learner.grade_id and (item.stream_id is None or item.stream_id == learner.stream_id)


def _scope_label(db, item) -> str:
    g = db.get(Grade, item.grade_id)
    s = db.get(Stream, item.stream_id) if item.stream_id else None
    sub = db.get(Subject, item.subject_id) if item.subject_id else None
    return " ".join(x for x in (g.name if g else "", s.name if s else "(all streams)",
                                f"· {sub.name}" if sub else "") if x)


def _check_scope(ctx: Ctx, grade_id: int, stream_id: int | None, subject_id: int | None) -> None:
    ctx.get(Grade, grade_id)
    if stream_id and ctx.get(Stream, stream_id).grade_id != grade_id:
        raise HTTPException(422, "That stream is not in that grade")
    if subject_id:
        ctx.get(Subject, subject_id)


def _class_learners(db, tenant_id: int, grade_id: int, stream_id: int | None) -> list[Learner]:
    q = select(Learner).where(Learner.tenant_id == tenant_id, Learner.grade_id == grade_id,
                              Learner.status == "active")
    if stream_id:
        q = q.where(Learner.stream_id == stream_id)
    return list(db.scalars(q.order_by(Learner.first_name, Learner.last_name)))


# ================================================================== learner logins

class AccountsIn(BaseModel):
    learner_ids: list[int] = []
    stream_id: int | None = None


@router.post("/learner-accounts")
def create_accounts(body: AccountsIn, ctx: Ctx = Depends(require(*TEACH))):
    """Create (or reset) learner logins. PINs are shown once, for printing on slips."""
    ids = list(body.learner_ids)
    if body.stream_id:
        st = ctx.get(Stream, body.stream_id)
        ids += [l.id for l in _class_learners(ctx.db, ctx.tenant_id, st.grade_id, st.id)]
    if not ids:
        raise HTTPException(422, "Choose learners or a stream")
    out = []
    for lid in dict.fromkeys(ids):
        l = ctx.get(Learner, lid)
        pin = f"{secrets.randbelow(1_000_000):06d}"
        acct = ctx.db.scalar(select(LearnerAccount).where(LearnerAccount.learner_id == l.id))
        if acct is None:
            u = User(full_name=l.full_name)
            ctx.db.add(u)
            ctx.db.flush()
            ctx.db.add(Membership(user_id=u.id, tenant_id=ctx.tenant_id, role="learner"))
            acct = LearnerAccount(tenant_id=ctx.tenant_id, learner_id=l.id, user_id=u.id, pin_hash="")
            ctx.db.add(acct)
        acct.pin_hash, acct.failed_attempts, acct.is_active = _pin_hash(l.id, pin), 0, True
        out.append({"learner_id": l.id, "name": l.full_name, "admission_no": l.admission_no,
                    "grade": l.grade.name if l.grade else None, "stream": l.stream.name if l.stream else None,
                    "pin": pin})
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "learner_accounts.issued", "learner", None, count=len(out))
    ctx.db.commit()
    return {"school_code": ctx.tenant.slug, "accounts": out}


@router.get("/learner-accounts")
def list_accounts(stream_id: int, ctx: Ctx = Depends(require(*TEACH))):
    st = ctx.get(Stream, stream_id)
    learners = _class_learners(ctx.db, ctx.tenant_id, st.grade_id, st.id)
    accts = {a.learner_id: a for a in ctx.db.scalars(select(LearnerAccount).where(
        LearnerAccount.learner_id.in_([l.id for l in learners] or [0])))}
    return [{"learner_id": l.id, "name": l.full_name, "admission_no": l.admission_no,
             "has_login": l.id in accts and accts[l.id].is_active,
             "locked": l.id in accts and accts[l.id].failed_attempts >= MAX_PIN_FAILS} for l in learners]


class LearnerLoginIn(BaseModel):
    school_code: str
    admission_no: str
    pin: str


@auth_router.post("/learner-login")
def learner_login(body: LearnerLoginIn, db: Session = Depends(get_db)):
    tenant = db.scalar(select(Tenant).where(Tenant.slug == body.school_code.strip().lower()))
    learner = tenant and db.scalar(select(Learner).where(Learner.tenant_id == tenant.id,
                                                         func.upper(Learner.admission_no) ==
                                                         body.admission_no.strip().upper()))
    acct = learner and db.scalar(select(LearnerAccount).where(LearnerAccount.learner_id == learner.id))
    if not acct or not acct.is_active:
        raise HTTPException(401, "Wrong school code, admission number or PIN")
    if acct.failed_attempts >= MAX_PIN_FAILS:
        raise HTTPException(423, "Too many wrong PINs. Ask your teacher for a new PIN.")
    if not secrets.compare_digest(acct.pin_hash, _pin_hash(learner.id, body.pin.strip())):
        acct.failed_attempts += 1
        db.commit()
        raise HTTPException(401, "Wrong school code, admission number or PIN")
    if not billing.allows(tenant, "learning"):
        raise HTTPException(402, "Your school's plan does not include online learning. Ask your teacher.")
    acct.failed_attempts = 0
    m = db.scalar(select(Membership).where(Membership.user_id == acct.user_id, Membership.tenant_id == tenant.id,
                                           Membership.role == "learner"))
    db.commit()
    return {"token": make_token(acct.user_id, m.id, _lifetime("learner"), amr="pin"), "active": _membership_out(m)}


def me_learner(ctx: Ctx) -> Learner:
    acct = ctx.db.scalar(select(LearnerAccount).where(LearnerAccount.user_id == ctx.user.id,
                                                      LearnerAccount.tenant_id == ctx.tenant_id))
    if acct is None or not acct.is_active:
        raise HTTPException(403, "No learner account")
    return ctx.db.get(Learner, acct.learner_id)


# ================================================================== resources

class ResourceIn(BaseModel):
    grade_id: int
    stream_id: int | None = None
    subject_id: int | None = None
    kind: str = Field("note", pattern="^(note|link|video)$")
    title: str = Field(min_length=2, max_length=200)
    body: str | None = None
    url: str | None = Field(None, pattern=r"^https?://")


def resource_out(db, r: LmsResource) -> dict:
    return {"id": r.id, "grade_id": r.grade_id, "stream_id": r.stream_id, "subject_id": r.subject_id,
            "kind": r.kind, "title": r.title, "body": r.body, "url": r.url, "for": _scope_label(db, r),
            "created_at": r.created_at}


@router.post("/resources")
def add_resource(body: ResourceIn, ctx: Ctx = Depends(require(*TEACH))):
    _check_scope(ctx, body.grade_id, body.stream_id, body.subject_id)
    if not (body.body or body.url):
        raise HTTPException(422, "Write the notes or give a link")
    r = LmsResource(tenant_id=ctx.tenant_id, created_by=ctx.user.id, **body.model_dump())
    ctx.db.add(r)
    ctx.db.commit()
    return resource_out(ctx.db, r)


@router.get("/resources")
def list_resources(grade_id: int | None = None, ctx: Ctx = Depends(require(*STAFF))):
    q = select(LmsResource).where(LmsResource.tenant_id == ctx.tenant_id)
    if grade_id:
        q = q.where(LmsResource.grade_id == grade_id)
    return [resource_out(ctx.db, r) for r in ctx.db.scalars(q.order_by(LmsResource.id.desc()).limit(300))]


@router.delete("/resources/{resource_id}")
def delete_resource(resource_id: int, ctx: Ctx = Depends(require(*TEACH))):
    ctx.db.delete(ctx.get(LmsResource, resource_id))
    ctx.db.commit()
    return {"ok": True}


# ================================================================== homework

class AssignmentIn(BaseModel):
    grade_id: int
    stream_id: int | None = None
    subject_id: int | None = None
    title: str = Field(min_length=2, max_length=200)
    instructions: str | None = None
    due_on: date
    max_score: float = Field(10, gt=0, le=1000)
    sms_parents: bool = False


def assignment_out(db, a: Assignment, counts: dict | None = None) -> dict:
    d = {"id": a.id, "grade_id": a.grade_id, "stream_id": a.stream_id, "subject_id": a.subject_id,
         "title": a.title, "instructions": a.instructions, "due_on": a.due_on, "max_score": a.max_score,
         "for": _scope_label(db, a), "created_at": a.created_at}
    if counts is not None:
        d.update(counts)
    return d


@router.post("/assignments")
def add_assignment(body: AssignmentIn, ctx: Ctx = Depends(require(*TEACH))):
    _check_scope(ctx, body.grade_id, body.stream_id, body.subject_id)
    data = body.model_dump()
    sms = data.pop("sms_parents")
    a = Assignment(tenant_id=ctx.tenant_id, created_by=ctx.user.id, **data)
    ctx.db.add(a)
    ctx.db.flush()
    sent = 0
    if sms:
        for l in _class_learners(ctx.db, ctx.tenant_id, a.grade_id, a.stream_id):
            for phone in messaging.guardian_phones(ctx.db, l.id, primary_only=True):
                messaging.send(ctx.db, ctx.tenant_id, phone,
                               f"{ctx.tenant.name}: new homework for {l.first_name}: {a.title}, due "
                               f"{a.due_on:%a %d %b}.", kind="homework", learner_id=l.id)
                sent += 1
    ctx.db.commit()
    return {**assignment_out(ctx.db, a), "sms_sent": sent}


@router.get("/assignments")
def list_assignments(grade_id: int | None = None, ctx: Ctx = Depends(require(*STAFF))):
    q = select(Assignment).where(Assignment.tenant_id == ctx.tenant_id)
    if grade_id:
        q = q.where(Assignment.grade_id == grade_id)
    rows = ctx.db.scalars(q.order_by(Assignment.due_on.desc()).limit(300)).all()
    stats = {aid: (int(s), int(m)) for aid, s, m in ctx.db.execute(
        select(Submission.assignment_id, func.count(Submission.submitted_at), func.count(Submission.score))
        .where(Submission.assignment_id.in_([a.id for a in rows] or [0])).group_by(Submission.assignment_id))}
    out = []
    for a in rows:
        size = len(_class_learners(ctx.db, ctx.tenant_id, a.grade_id, a.stream_id))
        s, m = stats.get(a.id, (0, 0))
        out.append(assignment_out(ctx.db, a, {"class_size": size, "submitted": s, "marked": m}))
    return out


@router.get("/assignments/{assignment_id}")
def assignment_roster(assignment_id: int, ctx: Ctx = Depends(require(*STAFF))):
    a = ctx.get(Assignment, assignment_id)
    subs = {s.learner_id: s for s in ctx.db.scalars(select(Submission).where(Submission.assignment_id == a.id))}
    roster = []
    for l in _class_learners(ctx.db, ctx.tenant_id, a.grade_id, a.stream_id):
        s = subs.get(l.id)
        roster.append({"learner_id": l.id, "name": l.full_name, "admission_no": l.admission_no,
                       "answer": s.answer if s else None, "submitted_at": s.submitted_at if s else None,
                       "late": bool(s and s.submitted_at and s.submitted_at.date() > a.due_on),
                       "score": s.score if s else None, "feedback": s.feedback if s else None})
    return {"assignment": assignment_out(ctx.db, a), "roster": roster}


class MarkIn(BaseModel):
    learner_id: int
    score: float | None = Field(None, ge=0)
    feedback: str | None = None


@router.post("/assignments/{assignment_id}/mark")
def mark_assignment(assignment_id: int, body: list[MarkIn], ctx: Ctx = Depends(require(*TEACH))):
    """Mark many at once: written work handed in on paper can be scored too (no online submission needed)."""
    a = ctx.get(Assignment, assignment_id)
    for m in body:
        l = ctx.get(Learner, m.learner_id)
        if not _targets(ctx.db, a, l):
            raise HTTPException(422, f"{l.full_name} is not in this class")
        if m.score is not None and m.score > a.max_score:
            raise HTTPException(422, f"Scores are out of {a.max_score:g}")
        s = ctx.db.scalar(select(Submission).where(Submission.assignment_id == a.id, Submission.learner_id == l.id))
        if s is None:
            s = Submission(tenant_id=ctx.tenant_id, assignment_id=a.id, learner_id=l.id)
            ctx.db.add(s)
        s.score, s.feedback, s.marked_by, s.marked_at = m.score, m.feedback, ctx.user.id, now()
    ctx.db.commit()
    return {"ok": True, "marked": len(body)}


@router.delete("/assignments/{assignment_id}")
def delete_assignment(assignment_id: int, ctx: Ctx = Depends(require(*TEACH))):
    ctx.db.delete(ctx.get(Assignment, assignment_id))
    ctx.db.commit()
    return {"ok": True}


# ================================================================== quizzes

class QuestionIn(BaseModel):
    kind: str = Field(pattern="^(single|multi|truefalse|short)$")
    prompt: str = Field(min_length=1)
    options: list[str] = []
    answer: list = Field(min_length=1)  # option indexes, or accepted answers for "short"
    points: float = Field(1, gt=0, le=100)
    explanation: str | None = None


class QuizIn(BaseModel):
    grade_id: int
    stream_id: int | None = None
    subject_id: int | None = None
    title: str = Field(min_length=2, max_length=200)
    instructions: str | None = None
    time_limit_minutes: int | None = Field(None, ge=1, le=300)
    opens_at: datetime | None = None
    closes_at: datetime | None = None
    max_attempts: int = Field(1, ge=1, le=10)
    show_answers: bool = True
    questions: list[QuestionIn] = []


def _validate_question(i: int, q: QuestionIn) -> QuestionIn:
    n = i + 1
    if q.kind == "truefalse":
        q.options = ["True", "False"]
    if q.kind in ("single", "multi", "truefalse"):
        if len(q.options) < 2:
            raise HTTPException(422, f"Question {n}: give at least two options")
        try:
            q.answer = sorted({int(a) for a in q.answer})
        except (TypeError, ValueError):
            raise HTTPException(422, f"Question {n}: mark the correct option")
        if any(a < 0 or a >= len(q.options) for a in q.answer):
            raise HTTPException(422, f"Question {n}: the correct answer must be one of the options")
        if q.kind != "multi" and len(q.answer) != 1:
            raise HTTPException(422, f"Question {n}: choose exactly one correct option")
    else:
        q.answer = [str(a).strip() for a in q.answer if str(a).strip()]
        if not q.answer:
            raise HTTPException(422, f"Question {n}: give at least one accepted answer")
    return q


def quiz_out(db, z: Quiz, with_answers: bool) -> dict:
    qs = []
    for q in z.questions:
        d = {"id": q.id, "kind": q.kind, "prompt": q.prompt, "options": q.options, "points": q.points}
        if with_answers:
            d.update(answer=q.answer, explanation=q.explanation)
        qs.append(d)
    return {"id": z.id, "grade_id": z.grade_id, "stream_id": z.stream_id, "subject_id": z.subject_id,
            "title": z.title, "instructions": z.instructions, "time_limit_minutes": z.time_limit_minutes,
            "opens_at": z.opens_at, "closes_at": z.closes_at, "max_attempts": z.max_attempts,
            "show_answers": z.show_answers, "is_published": z.is_published, "for": _scope_label(db, z),
            "total_points": sum(q.points for q in z.questions), "questions": qs}


def _save_quiz(ctx: Ctx, z: Quiz, body: QuizIn) -> None:
    _check_scope(ctx, body.grade_id, body.stream_id, body.subject_id)
    if body.opens_at and body.closes_at and body.closes_at <= body.opens_at:
        raise HTTPException(422, "The quiz closes before it opens")
    data = body.model_dump(exclude={"questions"})
    for k, v in data.items():
        setattr(z, k, v)
    z.questions = [QuizQuestion(position=i + 1, **_validate_question(i, q).model_dump())
                   for i, q in enumerate(body.questions)]


@router.post("/quizzes")
def create_quiz(body: QuizIn, ctx: Ctx = Depends(require(*TEACH))):
    z = Quiz(tenant_id=ctx.tenant_id, created_by=ctx.user.id)
    _save_quiz(ctx, z, body)
    ctx.db.add(z)
    ctx.db.commit()
    return quiz_out(ctx.db, z, True)


@router.put("/quizzes/{quiz_id}")
def update_quiz(quiz_id: int, body: QuizIn, ctx: Ctx = Depends(require(*TEACH))):
    z = ctx.get(Quiz, quiz_id)
    if ctx.db.scalar(select(func.count()).where(QuizAttempt.quiz_id == z.id)):
        raise HTTPException(409, "Learners have already taken this quiz; make a copy instead of editing it")
    _save_quiz(ctx, z, body)
    ctx.db.commit()
    return quiz_out(ctx.db, z, True)


@router.get("/quizzes")
def list_quizzes(grade_id: int | None = None, ctx: Ctx = Depends(require(*STAFF))):
    q = select(Quiz).where(Quiz.tenant_id == ctx.tenant_id)
    if grade_id:
        q = q.where(Quiz.grade_id == grade_id)
    rows = ctx.db.scalars(q.order_by(Quiz.id.desc()).limit(300)).all()
    takers = dict(ctx.db.execute(select(QuizAttempt.quiz_id, func.count(func.distinct(QuizAttempt.learner_id)))
                                 .where(QuizAttempt.quiz_id.in_([z.id for z in rows] or [0]),
                                        QuizAttempt.submitted_at.is_not(None))
                                 .group_by(QuizAttempt.quiz_id)).all())
    out = []
    for z in rows:
        d = quiz_out(ctx.db, z, False)
        d.pop("questions")
        d["question_count"] = len(z.questions)
        d["taken_by"] = int(takers.get(z.id, 0))
        d["class_size"] = len(_class_learners(ctx.db, ctx.tenant_id, z.grade_id, z.stream_id))
        out.append(d)
    return out


@router.get("/quizzes/{quiz_id}")
def get_quiz(quiz_id: int, ctx: Ctx = Depends(require(*STAFF))):
    return quiz_out(ctx.db, ctx.get(Quiz, quiz_id), True)


@router.post("/quizzes/{quiz_id}/publish")
def publish_quiz(quiz_id: int, publish: bool = True, sms_parents: bool = False,
                 ctx: Ctx = Depends(require(*TEACH))):
    z = ctx.get(Quiz, quiz_id)
    if publish and not z.questions:
        raise HTTPException(422, "Add questions first")
    z.is_published = publish
    sent = 0
    if publish and sms_parents:
        for l in _class_learners(ctx.db, ctx.tenant_id, z.grade_id, z.stream_id):
            for phone in messaging.guardian_phones(ctx.db, l.id, primary_only=True):
                messaging.send(ctx.db, ctx.tenant_id, phone, f"{ctx.tenant.name}: {l.first_name} has a new online "
                               f"quiz: {z.title}. Sign in to the learner app to take it.", kind="quiz",
                               learner_id=l.id)
                sent += 1
    ctx.db.commit()
    return {"is_published": z.is_published, "sms_sent": sent}


@router.get("/quizzes/{quiz_id}/results")
def quiz_results(quiz_id: int, ctx: Ctx = Depends(require(*STAFF))):
    """Best attempt per learner, the class mean, and how many got each question right."""
    z = ctx.get(Quiz, quiz_id)
    attempts = ctx.db.scalars(select(QuizAttempt).where(QuizAttempt.quiz_id == z.id,
                                                        QuizAttempt.submitted_at.is_not(None))).all()
    best: dict[int, QuizAttempt] = {}
    for a in attempts:
        if a.learner_id not in best or (a.score or 0) > (best[a.learner_id].score or 0):
            best[a.learner_id] = a
    total = sum(q.points for q in z.questions) or 1
    roster = []
    for l in _class_learners(ctx.db, ctx.tenant_id, z.grade_id, z.stream_id):
        a = best.get(l.id)
        roster.append({"learner_id": l.id, "name": l.full_name, "admission_no": l.admission_no,
                       "score": a.score if a else None, "percent": round(a.score / total * 100, 1) if a else None,
                       "attempts": sum(1 for x in attempts if x.learner_id == l.id),
                       "submitted_at": a.submitted_at if a else None, "late": a.late if a else False})
    items = []
    for q in z.questions:
        right = sum(1 for a in best.values() if _grade_one(q, (a.answers or {}).get(str(q.id))) == q.points)
        items.append({"question_id": q.id, "prompt": q.prompt, "correct": right, "answered": len(best),
                      "percent": round(right / len(best) * 100) if best else None})
    scores = [r["percent"] for r in roster if r["percent"] is not None]
    return {"quiz": quiz_out(ctx.db, z, True), "roster": roster, "items": items,
            "mean_percent": round(sum(scores) / len(scores), 1) if scores else None,
            "taken": len(scores), "class_size": len(roster)}


# ================================================================== marking

def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip().lower()).rstrip(".")


def _grade_one(q: QuizQuestion, given) -> float:
    if given is None:
        return 0
    if q.kind == "short":
        g = _norm(given[0] if isinstance(given, list) and given else given)
        for acc in q.answer:
            a = _norm(acc)
            try:
                if abs(float(g.replace(",", "")) - float(a.replace(",", ""))) < 1e-9:
                    return q.points
            except ValueError:
                pass
            if g == a:
                return q.points
        return 0
    try:
        chosen = sorted({int(x) for x in (given if isinstance(given, list) else [given])})
    except (TypeError, ValueError):
        return 0
    return q.points if chosen == list(q.answer) else 0


# ================================================================== the learner's side

def _available(z: Quiz) -> str | None:
    t = now()
    if not z.is_published:
        return "This quiz is not open"
    if z.opens_at and t < z.opens_at:
        return f"Opens {z.opens_at:%d %b %H:%M}"
    if z.closes_at and t > z.closes_at:
        return "This quiz has closed"
    return None


def _deadline(z: Quiz, a: QuizAttempt) -> datetime | None:
    ends = [d for d in (a.started_at + timedelta(minutes=z.time_limit_minutes) if z.time_limit_minutes else None,
                        z.closes_at) if d]
    return min(ends) if ends else None


def learning_for(db, l: Learner, include_answers: bool = False) -> dict:
    t = l.tenant_id
    res = [resource_out(db, r) for r in db.scalars(select(LmsResource).where(
        LmsResource.tenant_id == t, LmsResource.is_published, LmsResource.grade_id == l.grade_id)
        .order_by(LmsResource.id.desc()).limit(100)) if _targets(db, r, l)]
    subs = {s.assignment_id: s for s in db.scalars(select(Submission).where(Submission.learner_id == l.id))}
    homework = []
    for a in db.scalars(select(Assignment).where(Assignment.tenant_id == t, Assignment.grade_id == l.grade_id)
                        .order_by(Assignment.due_on.desc()).limit(100)):
        if not _targets(db, a, l):
            continue
        s = subs.get(a.id)
        homework.append({**assignment_out(db, a), "answer": s.answer if s else None,
                         "submitted_at": s.submitted_at if s else None, "score": s.score if s else None,
                         "feedback": s.feedback if s else None,
                         "status": "marked" if s and s.score is not None else "submitted" if s and s.submitted_at
                         else "overdue" if a.due_on < date.today() else "pending"})
    attempts: dict[int, list[QuizAttempt]] = {}
    for a in db.scalars(select(QuizAttempt).where(QuizAttempt.learner_id == l.id)):
        attempts.setdefault(a.quiz_id, []).append(a)
    quizzes = []
    for z in db.scalars(select(Quiz).where(Quiz.tenant_id == t, Quiz.grade_id == l.grade_id, Quiz.is_published)
                        .order_by(Quiz.id.desc()).limit(100)):
        if not _targets(db, z, l):
            continue
        mine = attempts.get(z.id, [])
        done = [a for a in mine if a.submitted_at]
        open_attempt = next((a for a in mine if not a.submitted_at), None)
        best = max((a.score or 0 for a in done), default=None)
        total = sum(q.points for q in z.questions)
        quizzes.append({"id": z.id, "title": z.title, "for": _scope_label(db, z), "instructions": z.instructions,
                        "time_limit_minutes": z.time_limit_minutes, "closes_at": z.closes_at,
                        "question_count": len(z.questions), "total_points": total,
                        "attempts_used": len(done), "max_attempts": z.max_attempts,
                        "best_score": best, "best_percent": round(best / total * 100, 1) if best is not None and total
                        else None, "in_progress_id": open_attempt.id if open_attempt else None,
                        "can_start": _available(z) is None and len(done) < z.max_attempts,
                        "unavailable_reason": _available(z) or (None if len(done) < z.max_attempts
                                                                else "No attempts left")})
    return {"learner": {"id": l.id, "name": l.full_name, "first_name": l.first_name,
                        "admission_no": l.admission_no, "grade": l.grade.name if l.grade else None,
                        "stream": l.stream.name if l.stream else None},
            "resources": res, "homework": homework, "quizzes": quizzes}


@router.get("/my")
def my_learning(ctx: Ctx = Depends(require("learner"))):
    return {"school": ctx.tenant.name, **learning_for(ctx.db, me_learner(ctx))}


class SubmitIn(BaseModel):
    answer: str = Field(min_length=1, max_length=20000)


@router.post("/my/assignments/{assignment_id}/submit")
def submit_homework(assignment_id: int, body: SubmitIn, ctx: Ctx = Depends(require("learner"))):
    l = me_learner(ctx)
    a = ctx.get(Assignment, assignment_id)
    if not _targets(ctx.db, a, l):
        raise HTTPException(404, "Assignment not found")
    s = ctx.db.scalar(select(Submission).where(Submission.assignment_id == a.id, Submission.learner_id == l.id))
    if s is None:
        s = Submission(tenant_id=ctx.tenant_id, assignment_id=a.id, learner_id=l.id)
        ctx.db.add(s)
    if s.score is not None:
        raise HTTPException(409, "Your teacher has already marked this")
    s.answer, s.submitted_at = body.answer, now()
    ctx.db.commit()
    return {"ok": True, "late": s.submitted_at.date() > a.due_on}


@router.post("/my/quizzes/{quiz_id}/start")
def start_quiz(quiz_id: int, ctx: Ctx = Depends(require("learner"))):
    l = me_learner(ctx)
    z = ctx.get(Quiz, quiz_id)
    if not _targets(ctx.db, z, l):
        raise HTTPException(404, "Quiz not found")
    # Serialise starts for this learner (double taps, retries): lock the learner's account row.
    ctx.db.scalar(select(LearnerAccount).where(LearnerAccount.learner_id == l.id).with_for_update())
    mine = ctx.db.scalars(select(QuizAttempt).where(QuizAttempt.quiz_id == z.id,
                                                    QuizAttempt.learner_id == l.id)).all()
    a = next((x for x in mine if not x.submitted_at), None)
    if a is None:  # resuming keeps the original clock
        reason = _available(z)
        if reason:
            raise HTTPException(409, reason)
        if sum(1 for x in mine if x.submitted_at) >= z.max_attempts:
            raise HTTPException(409, "No attempts left")
        a = QuizAttempt(tenant_id=ctx.tenant_id, quiz_id=z.id, learner_id=l.id, attempt_no=len(mine) + 1,
                        started_at=now())
        ctx.db.add(a)
        ctx.db.commit()
    q = quiz_out(ctx.db, z, False)
    return {"attempt_id": a.id, "started_at": a.started_at, "deadline": _deadline(z, a), "server_now": now(),
            "saved_answers": a.answers or {}, "quiz": q}


class AnswersIn(BaseModel):
    answers: dict[str, list] = {}
    final: bool = True


GRACE = timedelta(minutes=2)  # for slow networks at the buzzer


@router.post("/my/attempts/{attempt_id}/submit")
def submit_quiz(attempt_id: int, body: AnswersIn, ctx: Ctx = Depends(require("learner"))):
    l = me_learner(ctx)
    a = ctx.get(QuizAttempt, attempt_id)
    if a.learner_id != l.id:
        raise HTTPException(404, "Attempt not found")
    if a.submitted_at:
        raise HTTPException(409, "Already submitted")
    z = ctx.db.get(Quiz, a.quiz_id)
    valid = {str(q.id) for q in z.questions}
    answers = {k: v for k, v in body.answers.items() if k in valid}
    deadline = _deadline(z, a)
    t = now()
    if not body.final:  # autosave while answering
        if deadline is None or t <= deadline + GRACE:
            a.answers = answers
            ctx.db.commit()
        return {"saved": True}
    if deadline and t > deadline + GRACE:
        a.late = True
        answers = a.answers or {}  # only what was autosaved before time ran out counts
    else:
        a.answers = answers
    a.score = sum(_grade_one(q, answers.get(str(q.id))) for q in z.questions)
    a.max_score = sum(q.points for q in z.questions)
    a.submitted_at = t
    ctx.db.commit()
    review = None
    if z.show_answers:
        review = [{"question_id": q.id, "prompt": q.prompt, "options": q.options, "kind": q.kind,
                   "your_answer": answers.get(str(q.id)), "answer": q.answer, "explanation": q.explanation,
                   "points": q.points, "earned": _grade_one(q, answers.get(str(q.id)))} for q in z.questions]
    return {"score": a.score, "max_score": a.max_score,
            "percent": round(a.score / a.max_score * 100, 1) if a.max_score else None, "late": a.late,
            "review": review}


# ================================================================== the parent's view

@router.get("/child/{learner_id}")
def child_learning(learner_id: int, ctx: Ctx = Depends(require("parent"))):
    if learner_id not in my_learner_ids(ctx):
        raise HTTPException(404, "Learner not found")
    data = learning_for(ctx.db, ctx.get(Learner, learner_id))
    for q in data["quizzes"]:  # parents see results, not a way to sit the quiz for the child
        q.pop("in_progress_id", None)
    return data
