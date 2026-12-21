"""Claude, where plain language helps: questions about the school's data, report-card comment drafts, quiz question
drafts and understanding parents' free-text messages.

Every use has a rule-based answer to fall back on, so the system works the same without a key, when a school has
turned Claude off, past a school's daily limit, or when the API is down. Nothing Claude writes is used unchecked:
filters are mapped onto the school's own classes and subjects, comments and questions are drafts a teacher edits and
approves, and an assistant reply is always one of the assistant's own fixed answers.

What is sent is kept to what the task needs: class, subject and score figures, never a learner's name, admission
number or phone. The parent assistant sends only the message the parent typed.
"""
from __future__ import annotations

import logging
import os
from datetime import date
from typing import Literal, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AiUsage, Tenant

log = logging.getLogger("elimubora.ai")
T = TypeVar("T", bound=BaseModel)
FALLBACK_BETA = "server-side-fallback-2026-07-01"

_client = None  # built on first use; tests put a fake here with use_client()


def api_key() -> str:
    return get_settings().ai_api_key or os.environ.get("ANTHROPIC_API_KEY", "")


def use_client(client) -> None:
    """For tests: answer with this object instead of the real API (None goes back to the real one)."""
    global _client
    _client = client


def _get_client():
    global _client
    if _client is None:
        import anthropic  # only loaded when Claude is set up

        s = get_settings()
        _client = anthropic.Anthropic(api_key=api_key(), timeout=s.ai_timeout_seconds, max_retries=1)
    return _client


def configured() -> bool:
    return _client is not None or bool(api_key())


def school_allows(tenant: Tenant | None) -> bool:
    return tenant is not None and not (tenant.settings or {}).get("ai_off")


def calls_today(db: Session, tenant_id: int) -> int:
    return db.scalar(select(func.coalesce(func.sum(AiUsage.calls), 0)).where(
        AiUsage.tenant_id == tenant_id, AiUsage.day == date.today())) or 0


def available(db: Session, tenant: Tenant | None) -> bool:
    """Whether a call may be made for this school now."""
    return (configured() and school_allows(tenant)
            and calls_today(db, tenant.id) < get_settings().ai_daily_calls)


def status(db: Session, tenant: Tenant) -> dict:
    """For the school's settings screen."""
    used = calls_today(db, tenant.id)
    limit = get_settings().ai_daily_calls
    return {"configured": configured(), "school_on": school_allows(tenant), "calls_today": used,
            "daily_limit": limit, "available": configured() and school_allows(tenant) and used < limit,
            "model": get_settings().ai_model}


def _count(db: Session, tenant_id: int, feature: str, inp: int = 0, out: int = 0, failed: bool = False) -> None:
    stmt = insert(AiUsage).values(tenant_id=tenant_id, day=date.today(), feature=feature, calls=1,
                                  failed=int(failed), input_tokens=inp, output_tokens=out)
    db.execute(stmt.on_conflict_do_update(
        index_elements=["tenant_id", "day", "feature"],
        set_={"calls": AiUsage.calls + 1, "failed": AiUsage.failed + int(failed),
              "input_tokens": AiUsage.input_tokens + inp, "output_tokens": AiUsage.output_tokens + out}))


def ask(db: Session, tenant: Tenant | None, feature: str, system: str, prompt: str, schema: type[T],
        effort: str = "low", max_tokens: int = 4000) -> T | None:
    """One structured answer from Claude, or None when it is not available or anything goes wrong. The caller
    commits (the usage row is written in the caller's transaction)."""
    if not available(db, tenant):
        return None
    try:
        import anthropic
    except ImportError:  # pragma: no cover - the package is in requirements.txt
        return None
    s = get_settings()
    try:
        msg = _get_client().beta.messages.parse(
            model=s.ai_model, max_tokens=max_tokens, system=system,
            messages=[{"role": "user", "content": prompt}], output_format=schema,
            output_config={"effort": effort},
            # if Claude declines for a safety reason, the API retries on its default fallback model
            betas=[FALLBACK_BETA], fallbacks="default")
    except anthropic.RateLimitError:
        log.warning("Claude rate limit reached (%s)", feature)
        _count(db, tenant.id, feature, failed=True)
        return None
    except anthropic.APIStatusError as e:
        log.warning("Claude answered %s for %s: %s", e.status_code, feature, e.message)
        _count(db, tenant.id, feature, failed=True)
        return None
    except anthropic.APIConnectionError:
        log.warning("Could not reach Claude (%s)", feature)
        _count(db, tenant.id, feature, failed=True)
        return None
    except (ValidationError, ValueError) as e:  # an answer that does not fit the schema
        log.warning("Claude's answer for %s did not fit: %s", feature, e)
        _count(db, tenant.id, feature, failed=True)
        return None
    u = msg.usage
    ok = msg.stop_reason not in ("refusal", "max_tokens")
    _count(db, tenant.id, feature, getattr(u, "input_tokens", 0) or 0, getattr(u, "output_tokens", 0) or 0,
           failed=not ok)
    if not ok:
        log.info("Claude stopped with %s for %s", msg.stop_reason, feature)
        return None
    try:
        return msg.parsed_output
    except (ValidationError, ValueError):
        return None


# ------------------------------------------------------------------------------------------- ask the data

class Filters(BaseModel):
    grade: str | None = None
    stream: str | None = None
    subject: str | None = None
    score_below: float | None = None
    score_above: float | None = None
    attendance_below: float | None = None
    balance_above_kes: float | None = None
    no_payment_days: int | None = None
    gender: Literal["male", "female"] | None = None
    boarders: bool | None = None
    understood: bool = True  # false when the question is not about these filters at all


ASK_SYSTEM = """You turn a Kenyan school staff member's question about learners into search filters.
The question may be in English, Kiswahili or a mix (Sheng). Fill only the filters the question asks for; leave the
others empty. Use only the grade, stream and subject names listed, spelled exactly as listed.
- score_below / score_above: a percentage (0-100) for the learner's mean, or for the subject when one is named.
  "failing" or "weak" means below 40; "top" or "best" means above 80.
- attendance_below: a percentage of school days attended in the last 30 days. "Absent a lot" means below 80.
- balance_above_kes: fee balance owed, in Kenya shillings. "Owing" or "has a balance" with no figure means 0.
  "5k" is 5000.
- no_payment_days: has not paid in this many days. "Not paid" with no figure means 30.
- gender: "girls" is female, "boys" is male.
- boarders: true for boarders, false for day scholars.
Set understood to false if the question is not about finding learners by these things."""


def ask_filters(db: Session, tenant: Tenant, question: str, grades: list[str], streams: list[str],
                subjects: list[str]) -> Filters | None:
    prompt = (f"Grades: {', '.join(grades) or '(none)'}\n"
              f"Streams: {', '.join(sorted(set(streams))) or '(none)'}\n"
              f"Subjects: {', '.join(subjects) or '(none)'}\n\n"
              f"Question: {question}")
    return ask(db, tenant, "ask", ASK_SYSTEM, prompt, Filters, effort="low", max_tokens=2000)


# ------------------------------------------------------------------------------------ report-card comments

class Comment(BaseModel):
    comment: str


COMMENT_SYSTEM = """You draft a class teacher's comment for a Kenyan learner's end-of-term report card, from the
results given. A teacher reads, edits and approves it before parents see it.
Write two or three short sentences, warm and specific to these results: name a strength and what to work on next,
and end with encouragement. Use the CBE achievement levels if they are given (EE exceeds, ME meets, AE approaches,
BE below expectations). Write "{name}" where the learner's first name goes, and do not use he or she.
Do not invent anything that is not in the results. No more than 60 words."""


def draft_comment(db: Session, tenant: Tenant, results: dict, lang: str) -> str | None:
    language = "Kiswahili" if lang == "sw" else "English"
    lines = [f"Write the comment in {language}."]
    if results.get("subjects"):
        lines.append("Subjects (score out of 100, or achievement level):")
        lines += [f"- {s['subject']}: {s['value']}" for s in results["subjects"]]
    for key, label in (("mean_grade", "Overall grade"), ("mean", "Overall mean"), ("rank", "Position"),
                       ("attendance", "Attendance")):
        if results.get(key) not in (None, ""):
            lines.append(f"{label}: {results[key]}")
    out = ask(db, tenant, "comment", COMMENT_SYSTEM, "\n".join(lines), Comment, effort="low", max_tokens=2000)
    if out is None:
        return None
    text = " ".join(out.comment.split())[:600]
    return text if "{name}" in text else None  # without the placeholder it may have made up a name


# ------------------------------------------------------------------------------------------ quiz questions

class DraftQuestion(BaseModel):
    kind: Literal["single", "multi", "truefalse", "short"]
    prompt: str
    options: list[str] = []
    correct_options: list[int] = []  # 0-based positions in options, for single, multi and truefalse
    accepted_answers: list[str] = []  # for short
    explanation: str | None = None


class DraftSet(BaseModel):
    questions: list[DraftQuestion]


QUESTIONS_SYSTEM = """You write quiz questions for teachers in Kenyan schools following the Competency Based
Curriculum (CBC/CBE). A teacher reviews every question before learners see it.
Write questions that fit the grade, subject and topic given, in clear simple language for that age. Use Kenyan
names, places, money (KES) and everyday situations where a context helps. Each question has exactly one right
answer (for "multi", every correct option is listed). Kinds:
- single: 4 options, one correct. multi: 4 or 5 options, two or more correct.
- truefalse: options exactly ["True", "False"].
- short: no options; accepted_answers lists the short answers to accept (a word, number or phrase).
correct_options counts from 0. Give a one-sentence explanation of the answer. Do not number the questions."""


def draft_questions(db: Session, tenant: Tenant, subject: str, grade: str | None, topic: str, count: int,
                    kind: str | None, difficulty: str, language: str) -> list[DraftQuestion] | None:
    prompt = (f"Subject: {subject}\nGrade: {grade or 'any'}\nTopic: {topic}\nDifficulty: {difficulty}\n"
              f"Number of questions: {count}\nKind: {kind or 'a mix of single, multi, truefalse and short'}\n"
              f"Write in {language}.")
    out = ask(db, tenant, "questions", QUESTIONS_SYSTEM, prompt, DraftSet, effort="medium", max_tokens=12000)
    return out.questions[:count] if out else None


# ------------------------------------------------------------------------------------------- lesson plans

class LessonStep(BaseModel):
    minutes: int
    teacher: str  # what the teacher does
    learners: str  # what the learners do


class DraftLessonPlan(BaseModel):
    title: str
    outcomes: list[str]  # "By the end of the lesson, the learner should be able to:"
    key_inquiry_question: str
    core_competencies: list[str]
    values: list[str]
    pertinent_issues: list[str] = []
    resources: list[str]
    introduction: LessonStep
    development: list[LessonStep]
    conclusion: LessonStep
    assessment: list[str]
    extended_activity: str | None = None


LESSON_SYSTEM = """You draft lesson plans for teachers in Kenyan schools following the Competency Based Curriculum
(CBC/CBE) and the KICD lesson plan format. The teacher reads and edits the plan before using it.
Plan one lesson of the length given, for the grade, learning area, strand and sub-strand given.
- outcomes: two to four specific learning outcomes, each starting with a verb (identify, describe, demonstrate...).
- key_inquiry_question: one open question that drives the lesson.
- core_competencies from: communication and collaboration, critical thinking and problem solving, imagination
  and creativity, citizenship, digital literacy, learning to learn, self-efficacy.
- values from: love, responsibility, respect, unity, peace, patriotism, social justice, integrity.
- resources: things a Kenyan public school is likely to have (the approved textbook, charts, local materials,
  realia); suggest a digital device only as optional.
- introduction, development (two to four steps) and conclusion: say what the teacher does and what the learners
  do, learner-centred (group work, discussion, hands-on activity). Their minutes add up to the lesson length.
- assessment: how the teacher will check each outcome (oral questions, observation, written exercise, project).
Use Kenyan names, places, money (KES) and everyday examples. Write simply. Do not invent textbook page numbers."""


def draft_lesson_plan(db: Session, tenant: Tenant, subject: str, grade: str, strand: str, sub_strand: str | None,
                      minutes: int, notes: str | None, language: str) -> DraftLessonPlan | None:
    prompt = (f"Learning area: {subject}\nGrade: {grade}\nStrand: {strand}\nSub-strand: {sub_strand or 'not given'}\n"
              f"Lesson length: {minutes} minutes\nWrite in {language}.")
    if notes:
        prompt += f"\nThe teacher adds: {notes[:600]}"
    return ask(db, tenant, "lesson_plan", LESSON_SYSTEM, prompt, DraftLessonPlan, effort="medium", max_tokens=8000)


# --------------------------------------------------------------------------------------- parent assistant

class Intent(BaseModel):
    intent: Literal["balance", "pay", "receipt", "results", "attendance", "homework", "pocket", "term",
                    "children", "thanks", "help"]


INTENT_SYSTEM = """A parent sent this message to a Kenyan school's SMS/WhatsApp assistant, in English, Kiswahili or
Sheng. Say which of these they want:
balance (fees owed), pay (pay fees by M-Pesa), receipt (their last payment), results (exam results or report
card), attendance (was the child in school), homework (homework or quizzes), pocket (pocket money), term (term
dates, opening or closing day), children (switch to another child), thanks (thanks or goodbye), help (anything
else, or not clear)."""


def parent_intent(db: Session, tenant: Tenant, text: str) -> str | None:
    out = ask(db, tenant, "assistant", INTENT_SYSTEM, f"Message: {text[:500]}", Intent, effort="low",
              max_tokens=1000)
    return out.intent if out else None
