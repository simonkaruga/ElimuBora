"""Senior school (Grades 10-12): the subjects each grade offers, and the pathway and electives each learner takes.

Every learner takes the grade's compulsory subjects. On top, they choose a set number of electives (three under the
CBE senior school design), with an optional minimum from their own pathway and a limit per subject where labs or
teachers are short. Choosing is checked under a lock on the subject's row, so two learners cannot both take its last
place. Mark sheets for an elective list only the learners who take it.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..deps import ADMIN, RESULTS, STAFF, Ctx, require
from ..models import Grade, Learner, Subject, SubjectChoice, SubjectOffer
from ..util import audit
from .admissions import PATHWAYS

router = APIRouter(prefix="/api/senior", tags=["senior school"])
ADMIN_ACADEMIC = (*ADMIN, "deputy")


def rules(ctx: Ctx) -> dict:
    r = (ctx.tenant.settings or {}).get("senior") or {}
    return {"electives": int(r.get("electives") or 3), "min_in_pathway": int(r.get("min_in_pathway") or 0),
            "choices_open": bool(r.get("choices_open"))}


def offers(db: Session, grade_id: int) -> list[SubjectOffer]:
    return list(db.scalars(select(SubjectOffer).where(SubjectOffer.grade_id == grade_id).order_by(SubjectOffer.id)))


def taken(db: Session, grade_id: int) -> dict[int, int]:
    return dict(db.execute(select(SubjectChoice.subject_id, func.count()).join(
        Learner, Learner.id == SubjectChoice.learner_id).where(
        Learner.grade_id == grade_id, Learner.status == "active").group_by(SubjectChoice.subject_id)).all())


def elective_learners(db: Session, grade_id: int, subject_id: int) -> set[int] | None:
    """Who sits an elective's marks: None when the subject is not an elective in this grade (everyone sits it)."""
    o = db.scalar(select(SubjectOffer).where(SubjectOffer.grade_id == grade_id, SubjectOffer.subject_id == subject_id))
    if o is None or o.compulsory:
        return None
    return set(db.scalars(select(SubjectChoice.learner_id).where(SubjectChoice.subject_id == subject_id)))


def _offer_out(db: Session, o: SubjectOffer, counts: dict[int, int]) -> dict:
    s = db.get(Subject, o.subject_id)
    return {"id": o.id, "subject_id": o.subject_id, "subject": s.name, "code": s.code, "compulsory": o.compulsory,
            "pathway": o.pathway, "capacity": o.capacity, "taken": counts.get(o.subject_id, 0)}


# --------------------------------------------------------------------------------------------- set-up

@router.get("/rules")
def get_rules(ctx: Ctx = Depends(require(*STAFF, "learner"))):
    return {**rules(ctx), "pathways": PATHWAYS}


class RulesIn(BaseModel):
    electives: int = Field(3, ge=1, le=8)
    min_in_pathway: int = Field(0, ge=0, le=8)
    choices_open: bool = False


@router.put("/rules")
def put_rules(body: RulesIn, ctx: Ctx = Depends(require(*ADMIN_ACADEMIC))):
    if body.min_in_pathway > body.electives:
        raise HTTPException(422, "The pathway minimum cannot be more than the number of electives")
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "senior": body.model_dump()}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "senior.rules", "tenant", ctx.tenant_id, **body.model_dump())
    ctx.db.commit()
    return {**rules(ctx), "pathways": PATHWAYS}


@router.get("/offers")
def list_offers(grade_id: int, ctx: Ctx = Depends(require(*STAFF))):
    ctx.get(Grade, grade_id)
    counts = taken(ctx.db, grade_id)
    return [_offer_out(ctx.db, o, counts) for o in offers(ctx.db, grade_id)]


class OfferIn(BaseModel):
    subject_id: int
    compulsory: bool = False
    pathway: str | None = None
    capacity: int | None = Field(None, ge=1, le=2000)


class OffersIn(BaseModel):
    offers: list[OfferIn]


@router.put("/offers")
def put_offers(grade_id: int, body: OffersIn, ctx: Ctx = Depends(require(*ADMIN_ACADEMIC))):
    ctx.get(Grade, grade_id, lock=True)
    want = {}
    for o in body.offers:
        ctx.get(Subject, o.subject_id)
        if o.pathway and o.pathway not in PATHWAYS:
            raise HTTPException(422, f"Pathway is one of: {', '.join(PATHWAYS)}")
        want[o.subject_id] = o
    counts = taken(ctx.db, grade_id)
    have = {o.subject_id: o for o in offers(ctx.db, grade_id)}
    for sid, o in have.items():
        n = counts.get(sid, 0)
        w = want.get(sid)
        if n and (w is None or w.compulsory):
            name = ctx.db.get(Subject, sid).name
            raise HTTPException(409, f"{n} learner(s) chose {name}. Move them to another subject first.")
        if w and w.capacity and n > w.capacity:
            raise HTTPException(409, f"{n} learners already take {ctx.db.get(Subject, sid).name}; "
                                     f"the limit cannot be below that")
    for sid, o in have.items():
        if sid not in want:
            ctx.db.delete(o)
    for sid, w in want.items():
        row = have.get(sid) or SubjectOffer(tenant_id=ctx.tenant_id, grade_id=grade_id, subject_id=sid)
        row.compulsory, row.pathway, row.capacity = w.compulsory, None if w.compulsory else w.pathway, w.capacity
        ctx.db.add(row)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "senior.offers", "grade", grade_id, subjects=len(want))
    ctx.db.commit()
    return list_offers(grade_id, ctx)


# ------------------------------------------------------------------------------------------- choosing

def choose(ctx: Ctx, l: Learner, pathway: str | None, subject_ids: list[int], by: str) -> dict:
    if not l.grade_id:
        raise HTTPException(422, "Place the learner in a grade first")
    r = rules(ctx)
    # lock the grade's offer rows: choosing is checked and saved one learner at a time per grade
    rows = list(ctx.db.scalars(select(SubjectOffer).where(SubjectOffer.grade_id == l.grade_id)
                               .order_by(SubjectOffer.id).with_for_update()))
    if not rows:
        raise HTTPException(409, "This grade has no senior school subjects set up yet")
    electives = {o.subject_id: o for o in rows if not o.compulsory}
    ids = list(dict.fromkeys(subject_ids))
    if pathway is not None and pathway not in PATHWAYS:
        raise HTTPException(422, f"Pathway is one of: {', '.join(PATHWAYS)}")
    if bad := [i for i in ids if i not in electives]:
        raise HTTPException(422, f"{len(bad)} chosen subject(s) are not electives in this grade")
    if len(ids) != r["electives"]:
        raise HTTPException(422, f"Choose exactly {r['electives']} elective subjects")
    if r["min_in_pathway"]:
        if not pathway:
            raise HTTPException(422, "Choose a pathway first")
        inside = sum(1 for i in ids if electives[i].pathway in (None, pathway))
        if inside < r["min_in_pathway"]:
            raise HTTPException(422, f"Choose at least {r['min_in_pathway']} subjects from the {pathway} pathway")
    counts = taken(ctx.db, l.grade_id)
    mine = set(ctx.db.scalars(select(SubjectChoice.subject_id).where(SubjectChoice.learner_id == l.id)))
    full = [ctx.db.get(Subject, i).name for i in ids
            if electives[i].capacity and i not in mine and counts.get(i, 0) >= electives[i].capacity]
    if full:
        raise HTTPException(409, f"Full: {', '.join(full)}. Choose another subject.")
    ctx.db.execute(delete(SubjectChoice).where(SubjectChoice.learner_id == l.id,
                                               SubjectChoice.subject_id.not_in(ids)))
    for i in ids:
        if i not in mine:
            ctx.db.add(SubjectChoice(tenant_id=ctx.tenant_id, learner_id=l.id, subject_id=i, chosen_by=by))
    l.pathway = pathway
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "senior.choice", "learner", l.id, pathway=pathway, subjects=ids, by=by)
    ctx.db.commit()
    return my_out(ctx, l)


def my_out(ctx: Ctx, l: Learner) -> dict:
    counts = taken(ctx.db, l.grade_id) if l.grade_id else {}
    chosen = set(ctx.db.scalars(select(SubjectChoice.subject_id).where(SubjectChoice.learner_id == l.id)))
    return {"learner_id": l.id, "name": l.full_name, "pathway": l.pathway, "subject_ids": sorted(chosen),
            "rules": {**rules(ctx), "pathways": PATHWAYS},
            "offers": [_offer_out(ctx.db, o, counts) for o in offers(ctx.db, l.grade_id)] if l.grade_id else []}


@router.get("/choices")
def list_choices(grade_id: int, stream_id: int | None = None, ctx: Ctx = Depends(require(*RESULTS))):
    ctx.get(Grade, grade_id)
    q = select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.grade_id == grade_id,
                              Learner.status == "active")
    if stream_id:
        q = q.where(Learner.stream_id == stream_id)
    learners = ctx.db.scalars(q.order_by(Learner.first_name, Learner.last_name)).all()
    by = {}
    for lid, sid in ctx.db.execute(select(SubjectChoice.learner_id, SubjectChoice.subject_id).where(
            SubjectChoice.learner_id.in_([l.id for l in learners]))):
        by.setdefault(lid, []).append(sid)
    need = rules(ctx)["electives"]
    counts = taken(ctx.db, grade_id)
    return {"rules": {**rules(ctx), "pathways": PATHWAYS},
            "offers": [_offer_out(ctx.db, o, counts) for o in offers(ctx.db, grade_id)],
            "learners": [{"learner_id": l.id, "name": l.full_name, "admission_no": l.admission_no,
                          "stream": l.stream.name if l.stream else None, "pathway": l.pathway,
                          "subject_ids": sorted(by.get(l.id, [])), "complete": len(by.get(l.id, [])) == need}
                         for l in learners]}


class ChoiceIn(BaseModel):
    pathway: str | None = None
    subject_ids: list[int]


@router.put("/choices/{learner_id}")
def set_choice(learner_id: int, body: ChoiceIn, ctx: Ctx = Depends(require(*ADMIN_ACADEMIC, "teacher"))):
    return choose(ctx, ctx.get(Learner, learner_id, lock=True), body.pathway, body.subject_ids, "staff")


@router.get("/mine")
def my_choices(ctx: Ctx = Depends(require("learner"))):
    from .lms import me_learner

    return my_out(ctx, me_learner(ctx))


@router.put("/mine")
def choose_mine(body: ChoiceIn, ctx: Ctx = Depends(require("learner"))):
    from .lms import me_learner

    if not rules(ctx)["choices_open"]:
        raise HTTPException(409, "Subject choices are closed. Ask your class teacher.")
    l = me_learner(ctx)
    ctx.db.scalar(select(Learner.id).where(Learner.id == l.id).with_for_update())
    return choose(ctx, l, body.pathway, body.subject_ids, "learner")
