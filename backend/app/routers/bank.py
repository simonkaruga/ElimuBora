"""Question bank: questions teachers reuse. A quiz copies the questions it takes, so later edits to the bank never
change a quiz, its answers or its marks."""
import random

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..deps import STAFF, Ctx, require
from ..models import BankQuestion, Grade, Quiz, Subject
from ..services import ai
from ..util import audit
from .lms import TEACH, QuestionIn, _validate_question

router = APIRouter(prefix="/api/lms/bank", tags=["question bank"])
LEVELS = "^(easy|medium|hard)$"


class BankIn(QuestionIn):
    subject_id: int
    grade_id: int | None = None
    topic: str | None = Field(None, max_length=120)
    difficulty: str = Field("medium", pattern=LEVELS)


def bank_out(q: BankQuestion) -> dict:
    return {"id": q.id, "subject_id": q.subject_id, "grade_id": q.grade_id, "topic": q.topic,
            "difficulty": q.difficulty, "kind": q.kind, "prompt": q.prompt, "options": q.options,
            "answer": q.answer, "points": q.points, "explanation": q.explanation}


def _find(ctx: Ctx, subject_id=None, grade_id=None, topic=None, difficulty=None, search=None):
    q = select(BankQuestion).where(BankQuestion.tenant_id == ctx.tenant_id)
    if subject_id:
        q = q.where(BankQuestion.subject_id == subject_id)
    if grade_id:  # questions for any grade fit every grade
        q = q.where((BankQuestion.grade_id == grade_id) | BankQuestion.grade_id.is_(None))
    if topic:
        q = q.where(func.lower(BankQuestion.topic) == topic.strip().lower())
    if difficulty:
        q = q.where(BankQuestion.difficulty == difficulty)
    if search:
        q = q.where(BankQuestion.prompt.icontains(search.strip(), autoescape=True))
    return q


@router.get("")
def list_bank(subject_id: int | None = None, grade_id: int | None = None, topic: str | None = None,
              difficulty: str | None = None, search: str | None = None, ctx: Ctx = Depends(require(*STAFF))):
    q = _find(ctx, subject_id, grade_id, topic, difficulty, search)
    total = ctx.db.scalar(select(func.count()).select_from(q.subquery()))
    topics = ctx.db.scalars(_find(ctx, subject_id, grade_id).with_only_columns(BankQuestion.topic)
                            .where(BankQuestion.topic.is_not(None)).distinct().order_by(BankQuestion.topic)).all()
    return {"total": total, "topics": topics,
            "questions": [bank_out(x) for x in ctx.db.scalars(q.order_by(BankQuestion.id.desc()).limit(200))]}


def _fill(ctx: Ctx, q: BankQuestion, body: BankIn, i: int = 0) -> BankQuestion:
    ctx.get(Subject, body.subject_id)
    if body.grade_id:
        ctx.get(Grade, body.grade_id)
    _validate_question(i, body)
    for k, v in body.model_dump().items():
        setattr(q, k, v)
    q.topic = (q.topic or "").strip() or None
    return q


@router.post("")
def add_question(body: BankIn, ctx: Ctx = Depends(require(*TEACH))):
    q = _fill(ctx, BankQuestion(tenant_id=ctx.tenant_id, created_by=ctx.user.id), body)
    ctx.db.add(q)
    ctx.db.commit()
    return bank_out(q)


@router.put("/{question_id}")
def update_question(question_id: int, body: BankIn, ctx: Ctx = Depends(require(*TEACH))):
    q = _fill(ctx, ctx.get(BankQuestion, question_id), body)
    ctx.db.commit()
    return bank_out(q)


@router.delete("/{question_id}")
def delete_question(question_id: int, ctx: Ctx = Depends(require(*TEACH))):
    q = ctx.get(BankQuestion, question_id)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "bank_question.deleted", "bank_question", q.id, prompt=q.prompt[:200])
    ctx.db.delete(q)
    ctx.db.commit()
    return {"ok": True}


@router.get("/draw")
def draw(subject_id: int, grade_id: int | None = None, topic: str | None = None, easy: int = 0, medium: int = 0,
         hard: int = 0, ctx: Ctx = Depends(require(*STAFF))):
    """Pick questions at random by difficulty, for the teacher to review in the quiz builder. Says what it could
    not find rather than quietly returning fewer."""
    out, short = [], []
    for level, n in (("easy", easy), ("medium", medium), ("hard", hard)):
        n = max(0, min(n, 100))
        if not n:
            continue
        found = ctx.db.scalars(_find(ctx, subject_id, grade_id, topic, level)).all()
        if len(found) < n:
            short.append(f"{len(found)} of {n} {level}")
        out += random.sample(found, min(n, len(found)))
    return {"questions": [bank_out(q) for q in out], "short": short}


@router.post("/from-quiz/{quiz_id}")
def from_quiz(quiz_id: int, topic: str | None = None, difficulty: str = "medium",
              ctx: Ctx = Depends(require(*TEACH))):
    """Save a quiz's questions to the bank, skipping ones the subject already has word for word."""
    z = ctx.get(Quiz, quiz_id)
    if not z.subject_id:
        raise HTTPException(422, "Give the quiz a subject first")
    if difficulty not in ("easy", "medium", "hard"):
        raise HTTPException(422, "Difficulty is easy, medium or hard")
    have = {(p.strip().lower(), str(o)) for p, o in ctx.db.execute(
        select(BankQuestion.prompt, BankQuestion.options)
        .where(BankQuestion.tenant_id == ctx.tenant_id, BankQuestion.subject_id == z.subject_id))}
    added = 0
    for q in z.questions:
        if (q.prompt.strip().lower(), str(q.options)) in have:
            continue
        ctx.db.add(BankQuestion(tenant_id=ctx.tenant_id, created_by=ctx.user.id, subject_id=z.subject_id,
                                grade_id=z.grade_id, topic=(topic or "").strip()[:120] or None, difficulty=difficulty,
                                kind=q.kind, prompt=q.prompt, options=q.options, answer=q.answer, points=q.points,
                                explanation=q.explanation))
        added += 1
    ctx.db.commit()
    return {"added": added, "skipped": len(z.questions) - added}


class GenerateIn(BaseModel):
    subject_id: int
    grade_id: int | None = None
    topic: str = Field(min_length=2, max_length=120)
    count: int = Field(5, ge=1, le=15)
    kind: str | None = Field(None, pattern="^(single|multi|truefalse|short)$")
    difficulty: str = Field("medium", pattern=LEVELS)
    lang: str = Field("en", pattern="^(en|sw)$")


@router.post("/generate")
def generate(body: GenerateIn, ctx: Ctx = Depends(require(*TEACH))):
    """Draft questions with Claude for the teacher to check. Nothing is saved: the teacher keeps the ones they want."""
    subject = ctx.get(Subject, body.subject_id)
    grade = ctx.get(Grade, body.grade_id) if body.grade_id else None
    st = ai.status(ctx.db, ctx.tenant)
    if not st["available"]:
        raise HTTPException(409, "Question drafting needs Claude, which is not set up on this server" if not st["configured"]
                            else "Your school has turned Claude off (Setup > School)" if not st["school_on"]
                            else f"Your school has used today's {st['daily_limit']} Claude requests. Try again tomorrow.")
    language = "Kiswahili" if body.lang == "sw" or subject.name.lower().startswith("kiswahili") else "English"
    drafts = ai.draft_questions(ctx.db, ctx.tenant, subject.name, grade.name if grade else None, body.topic.strip(),
                                body.count, body.kind, body.difficulty, language)
    ctx.db.commit()  # the usage count
    if drafts is None:
        raise HTTPException(502, "Claude could not draft questions just now. Try again, or change the topic.")
    out, dropped = [], 0
    for i, d in enumerate(drafts):
        try:  # a question that does not hold together is left out, not shown half-right
            if not d.prompt.strip() or (d.kind != "short" and not d.correct_options):
                raise ValueError("incomplete")
            q = _validate_question(i, BankIn(
                subject_id=subject.id, grade_id=body.grade_id, topic=body.topic.strip(), difficulty=body.difficulty,
                kind=d.kind, prompt=d.prompt.strip(), options=[o.strip() for o in d.options],
                answer=d.correct_options if d.kind != "short" else d.accepted_answers,
                explanation=(d.explanation or "").strip() or None))
        except (HTTPException, ValueError):  # pydantic's ValidationError is a ValueError
            dropped += 1
            continue
        out.append(q.model_dump())
    return {"questions": out, "dropped": dropped}
