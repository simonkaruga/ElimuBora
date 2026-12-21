"""Lesson plans: a teacher picks the grade, learning area and strand, Claude drafts a CBC lesson plan, and the
teacher edits, saves and prints it. Teachers see the school's plans, so a department can share them; only the
author, the head and the deputy change or delete one."""
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from ..deps import ADMIN, Ctx, require
from ..models import Grade, LessonPlan, Subject, User
from ..services import ai
from ..util import audit, now
from .lms import TEACH

router = APIRouter(prefix="/api/lms/plans", tags=["lesson plans"])
MAX_BODY = 40_000  # characters of JSON: a long plan is about 6,000


class DraftIn(BaseModel):
    grade_id: int
    subject_id: int
    strand: str = Field(min_length=2, max_length=200)
    sub_strand: str | None = Field(None, max_length=200)
    minutes: int = Field(40, ge=20, le=120)
    notes: str | None = Field(None, max_length=600)
    lang: str = Field("en", pattern="^(en|sw)$")


class PlanIn(BaseModel):
    grade_id: int | None = None
    subject_id: int | None = None
    strand: str = Field(min_length=2, max_length=200)
    sub_strand: str | None = Field(None, max_length=200)
    minutes: int = Field(40, ge=20, le=120)
    title: str = Field(min_length=2, max_length=200)
    body: dict


def _body(raw: dict) -> dict:
    """The plan's sections, in the shape the page shows and prints."""
    try:
        plan = ai.DraftLessonPlan.model_validate(raw)
    except ValidationError:
        raise HTTPException(422, "The lesson plan is missing a section. Fill in every part, then save.")
    out = plan.model_dump()
    if len(json.dumps(out)) > MAX_BODY:
        raise HTTPException(422, "The lesson plan is too long to save. Shorten it.")
    return out


def _check(ctx: Ctx, grade_id: int | None, subject_id: int | None) -> tuple[Grade | None, Subject | None]:
    return (ctx.get(Grade, grade_id) if grade_id else None, ctx.get(Subject, subject_id) if subject_id else None)


def _out(p: LessonPlan, names: dict, full: bool = False) -> dict:
    out = {"id": p.id, "title": p.title, "grade_id": p.grade_id, "subject_id": p.subject_id, "strand": p.strand,
           "sub_strand": p.sub_strand, "minutes": p.minutes, "created_by": p.created_by,
           "author": names.get(p.created_by), "updated_at": p.updated_at}
    if full:
        out["body"] = p.body
    return out


def _mine_or_head(ctx: Ctx, p: LessonPlan) -> None:
    if p.created_by != ctx.user.id and ctx.role not in (*ADMIN, "deputy"):
        raise HTTPException(403, "Only the teacher who wrote this plan, the head or the deputy can change it")


@router.post("/draft")
def draft(body: DraftIn, ctx: Ctx = Depends(require(*TEACH))):
    """Draft a plan with Claude for the teacher to check. Nothing is saved until the teacher saves it."""
    grade, subject = _check(ctx, body.grade_id, body.subject_id)
    st = ai.status(ctx.db, ctx.tenant)
    if not st["available"]:
        raise HTTPException(409, "Lesson plan drafting needs Claude, which is not set up on this server" if not st["configured"]
                            else "Your school has turned Claude off (Setup > School)" if not st["school_on"]
                            else f"Your school has used today's {st['daily_limit']} Claude requests. Try again tomorrow.")
    language = "Kiswahili" if body.lang == "sw" or subject.name.lower().startswith("kiswahili") else "English"
    plan = ai.draft_lesson_plan(ctx.db, ctx.tenant, subject.name, grade.name, body.strand.strip(),
                                (body.sub_strand or "").strip() or None, body.minutes,
                                (body.notes or "").strip() or None, language)
    ctx.db.commit()  # the usage count
    if plan is None:
        raise HTTPException(502, "Claude could not draft a lesson plan just now. Try again, or reword the strand.")
    return {"plan": plan.model_dump()}


@router.get("")
def list_plans(grade_id: int | None = None, subject_id: int | None = None, mine: bool = False,
               ctx: Ctx = Depends(require(*TEACH))):
    q = select(LessonPlan).where(LessonPlan.tenant_id == ctx.tenant_id)
    if grade_id:
        q = q.where(LessonPlan.grade_id == grade_id)
    if subject_id:
        q = q.where(LessonPlan.subject_id == subject_id)
    if mine:
        q = q.where(LessonPlan.created_by == ctx.user.id)
    plans = ctx.db.scalars(q.order_by(LessonPlan.updated_at.desc(), LessonPlan.id.desc()).limit(300)).all()
    ids = {p.created_by for p in plans if p.created_by}
    names = dict(ctx.db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all()) if ids else {}
    return [_out(p, names) for p in plans]


@router.post("")
def create(body: PlanIn, ctx: Ctx = Depends(require(*TEACH))):
    _check(ctx, body.grade_id, body.subject_id)
    p = LessonPlan(tenant_id=ctx.tenant_id, created_by=ctx.user.id, grade_id=body.grade_id,
                   subject_id=body.subject_id, strand=body.strand.strip(),
                   sub_strand=(body.sub_strand or "").strip() or None, minutes=body.minutes,
                   title=body.title.strip(), body=_body(body.body), updated_at=now())
    ctx.db.add(p)
    ctx.db.flush()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "lesson_plan.create", "lesson_plan", p.id)
    ctx.db.commit()
    return {"id": p.id}


@router.get("/{plan_id}")
def get_plan(plan_id: int, ctx: Ctx = Depends(require(*TEACH))):
    p = ctx.get(LessonPlan, plan_id)
    author = ctx.db.get(User, p.created_by) if p.created_by else None
    return _out(p, {p.created_by: author.full_name} if author else {}, full=True)


@router.put("/{plan_id}")
def update(plan_id: int, body: PlanIn, ctx: Ctx = Depends(require(*TEACH))):
    p = ctx.get(LessonPlan, plan_id, lock=True)
    _mine_or_head(ctx, p)
    _check(ctx, body.grade_id, body.subject_id)
    p.grade_id, p.subject_id, p.minutes = body.grade_id, body.subject_id, body.minutes
    p.strand, p.sub_strand = body.strand.strip(), (body.sub_strand or "").strip() or None
    p.title, p.body, p.updated_at = body.title.strip(), _body(body.body), now()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "lesson_plan.update", "lesson_plan", p.id)
    ctx.db.commit()
    return {"ok": True}


@router.delete("/{plan_id}")
def remove(plan_id: int, ctx: Ctx = Depends(require(*TEACH))):
    p = ctx.get(LessonPlan, plan_id)
    _mine_or_head(ctx, p)
    ctx.db.delete(p)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "lesson_plan.delete", "lesson_plan", plan_id)
    ctx.db.commit()
    return {"ok": True}
