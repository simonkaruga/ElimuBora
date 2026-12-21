from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..deps import ACADEMIC, ADMIN, RESULTS, STAFF, Ctx, require, require_duty
from ..models import (AssessmentResult, AssessmentTask, Exam, Grade, GradingScheme, Learner, Mark, ReportCard,
                      RubricLevel, RubricScheme, Subject, SubStrand, Term)
from ..services import academics, ai, jobs, messaging
from .senior import elective_learners
from ..util import audit

router = APIRouter(prefix="/api/academics", tags=["academics"])


# ---------------------------------------------------------------- CBE assessment tasks

class TaskIn(BaseModel):
    term_id: int
    grade_id: int
    subject_id: int
    sub_strand_id: int | None = None
    scheme_id: int
    name: str = Field(min_length=2)
    kind: str = Field("formative", pattern="^(formative|summative|sba)$")
    task_date: date | None = None


def _task_out(t: AssessmentTask, ctx: Ctx, done: int | None = None) -> dict:
    subj = ctx.db.get(Subject, t.subject_id)
    ss = ctx.db.get(SubStrand, t.sub_strand_id) if t.sub_strand_id else None
    return {"id": t.id, "name": t.name, "kind": t.kind, "task_date": t.task_date, "term_id": t.term_id,
            "grade_id": t.grade_id, "subject_id": t.subject_id, "subject": subj.name if subj else None,
            "sub_strand_id": t.sub_strand_id, "sub_strand": ss.name if ss else None,
            "strand": ss.strand.name if ss else None, "scheme_id": t.scheme_id, "results_entered": done}


@router.post("/tasks")
def create_task(body: TaskIn, ctx: Ctx = Depends(require(*ACADEMIC))):
    ctx.get(Term, body.term_id), ctx.get(Grade, body.grade_id), ctx.get(Subject, body.subject_id)
    ctx.get(RubricScheme, body.scheme_id)
    t = AssessmentTask(tenant_id=ctx.tenant_id, created_by=ctx.user.id,
                       **{**body.model_dump(), "task_date": body.task_date or date.today()})
    ctx.db.add(t)
    ctx.db.commit()
    return _task_out(t, ctx, 0)


@router.get("/tasks")
def list_tasks(term_id: int | None = None, grade_id: int | None = None, subject_id: int | None = None,
               ctx: Ctx = Depends(require(*STAFF))):
    q = select(AssessmentTask).where(AssessmentTask.tenant_id == ctx.tenant_id)
    if term_id:
        q = q.where(AssessmentTask.term_id == term_id)
    if grade_id:
        q = q.where(AssessmentTask.grade_id == grade_id)
    if subject_id:
        q = q.where(AssessmentTask.subject_id == subject_id)
    tasks = ctx.db.scalars(q.order_by(AssessmentTask.task_date.desc())).all()
    done = dict(ctx.db.execute(select(AssessmentResult.task_id, func.count()).where(
        AssessmentResult.task_id.in_([t.id for t in tasks])).group_by(AssessmentResult.task_id)).all()) if tasks else {}
    return [_task_out(t, ctx, done.get(t.id, 0)) for t in tasks]


@router.get("/tasks/{task_id}/sheet")
def task_sheet(task_id: int, stream_id: int | None = None, ctx: Ctx = Depends(require(*RESULTS))):
    t = ctx.get(AssessmentTask, task_id)
    q = select(Learner).where(Learner.grade_id == t.grade_id, Learner.status == "active")
    if stream_id:
        q = q.where(Learner.stream_id == stream_id)
    learners = ctx.db.scalars(q.order_by(Learner.first_name)).all()
    results = {r.learner_id: r for r in ctx.db.scalars(select(AssessmentResult).where(AssessmentResult.task_id == t.id))}
    levels = ctx.db.scalars(select(RubricLevel).where(RubricLevel.scheme_id == t.scheme_id)
                            .order_by(RubricLevel.points.desc())).all()
    return {"task": _task_out(t, ctx, len(results)),
            "levels": [{"id": lv.id, "code": lv.code, "label": lv.label, "points": lv.points} for lv in levels],
            "learners": [{"learner_id": l.id, "name": l.full_name, "admission_no": l.admission_no,
                          "stream": l.stream.name if l.stream else None,
                          "rubric_level_id": results[l.id].rubric_level_id if l.id in results else None,
                          "comment": results[l.id].comment if l.id in results else None} for l in learners]}


class ResultIn(BaseModel):
    learner_id: int
    rubric_level_id: int | None
    comment: str | None = None


class ResultsIn(BaseModel):
    results: list[ResultIn]


@router.put("/tasks/{task_id}/results")
def save_results(task_id: int, body: ResultsIn, ctx: Ctx = Depends(require(*ACADEMIC))):
    t = ctx.get(AssessmentTask, task_id)
    valid_levels = set(ctx.db.scalars(select(RubricLevel.id).where(RubricLevel.scheme_id == t.scheme_id)))
    valid_learners = set(ctx.db.scalars(select(Learner.id).where(Learner.tenant_id == ctx.tenant_id,
                                                                 Learner.grade_id == t.grade_id)))
    existing = {r.learner_id: r for r in ctx.db.scalars(select(AssessmentResult).where(AssessmentResult.task_id == t.id))}
    saved = 0
    for r in body.results:
        if r.learner_id not in valid_learners:
            continue
        if r.rubric_level_id is None:
            if r.learner_id in existing:
                ctx.db.delete(existing[r.learner_id])
            continue
        if r.rubric_level_id not in valid_levels:
            raise HTTPException(422, "Rubric level does not belong to this task's scheme")
        row = existing.get(r.learner_id)
        if row is None:
            row = AssessmentResult(tenant_id=ctx.tenant_id, task_id=t.id, learner_id=r.learner_id,
                                   rubric_level_id=r.rubric_level_id)
            ctx.db.add(row)
        row.rubric_level_id, row.comment, row.entered_by = r.rubric_level_id, r.comment, ctx.user.id
        saved += 1
    ctx.db.commit()
    return {"saved": saved}


# ---------------------------------------------------------------- exams and marks

class ExamIn(BaseModel):
    term_id: int
    grade_id: int
    grading_scheme_id: int
    name: str = Field(min_length=2)
    out_of: float = Field(100, gt=0)


def _exam_out(e: Exam, ctx: Ctx) -> dict:
    g = ctx.db.get(Grade, e.grade_id)
    t = ctx.db.get(Term, e.term_id)
    entries = ctx.db.scalar(select(func.count()).where(Mark.exam_id == e.id))
    return {"id": e.id, "name": e.name, "term_id": e.term_id, "term": f"{t.name} {t.academic_year.year}",
            "grade_id": e.grade_id, "grade": g.name, "grading_scheme_id": e.grading_scheme_id, "out_of": e.out_of,
            "is_published": e.is_published, "marks_entered": entries}


@router.post("/exams")
def create_exam(body: ExamIn, ctx: Ctx = Depends(require(*ADMIN, "deputy"))):
    ctx.get(Term, body.term_id), ctx.get(Grade, body.grade_id), ctx.get(GradingScheme, body.grading_scheme_id)
    e = Exam(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(e)
    ctx.db.commit()
    return _exam_out(e, ctx)


@router.get("/exams")
def list_exams(term_id: int | None = None, grade_id: int | None = None, ctx: Ctx = Depends(require(*STAFF))):
    q = select(Exam).where(Exam.tenant_id == ctx.tenant_id)
    if term_id:
        q = q.where(Exam.term_id == term_id)
    if grade_id:
        q = q.where(Exam.grade_id == grade_id)
    return [_exam_out(e, ctx) for e in ctx.db.scalars(q.order_by(Exam.id.desc()))]


@router.get("/exams/{exam_id}/sheet")
def mark_sheet(exam_id: int, subject_id: int, stream_id: int | None = None, ctx: Ctx = Depends(require(*RESULTS))):
    e = ctx.get(Exam, exam_id)
    ctx.get(Subject, subject_id)
    q = select(Learner).where(Learner.grade_id == e.grade_id, Learner.status == "active")
    if stream_id:
        q = q.where(Learner.stream_id == stream_id)
    learners = ctx.db.scalars(q.order_by(Learner.first_name)).all()
    takers = elective_learners(ctx.db, e.grade_id, subject_id)  # an elective: only those who take it
    if takers is not None:
        learners = [l for l in learners if l.id in takers]
    marks = {m.learner_id: m.score for m in ctx.db.scalars(select(Mark).where(Mark.exam_id == e.id,
                                                                            Mark.subject_id == subject_id))}
    return {"exam": _exam_out(e, ctx), "subject_id": subject_id, "stream_id": stream_id,
            "learners": [{"learner_id": l.id, "name": l.full_name, "admission_no": l.admission_no,
                          "stream": l.stream.name if l.stream else None, "score": marks.get(l.id)}
                         for l in learners]}


class MarkIn(BaseModel):
    learner_id: int
    score: float | None


class MarksIn(BaseModel):
    subject_id: int
    marks: list[MarkIn]


@router.put("/exams/{exam_id}/marks")
def save_marks(exam_id: int, body: MarksIn, ctx: Ctx = Depends(require(*ACADEMIC))):
    e = ctx.get(Exam, exam_id)
    ctx.get(Subject, body.subject_id)
    valid = set(ctx.db.scalars(select(Learner.id).where(Learner.tenant_id == ctx.tenant_id,
                                                        Learner.grade_id == e.grade_id)))
    existing = {m.learner_id: m for m in ctx.db.scalars(select(Mark).where(Mark.exam_id == e.id,
                                                                          Mark.subject_id == body.subject_id))}
    saved = 0
    for m in body.marks:
        if m.learner_id not in valid:
            continue
        if m.score is None:
            if m.learner_id in existing:
                ctx.db.delete(existing[m.learner_id])
            continue
        if not 0 <= m.score <= e.out_of:
            raise HTTPException(422, f"Scores must be between 0 and {e.out_of:g}")
        row = existing.get(m.learner_id)
        if row is None:
            row = Mark(tenant_id=ctx.tenant_id, exam_id=e.id, learner_id=m.learner_id, subject_id=body.subject_id,
                       score=m.score)
            ctx.db.add(row)
        row.score, row.entered_by = m.score, ctx.user.id
        saved += 1
    ctx.db.commit()
    return {"saved": saved}


@router.get("/exams/{exam_id}/analysis")
def exam_analysis(exam_id: int, ctx: Ctx = Depends(require(*RESULTS))):
    out = academics.analyse_exam(ctx.db, ctx.get(Exam, exam_id))
    if ctx.role not in (*ADMIN, "deputy"):  # teachers see results, not colleagues ranked against each other
        out["teachers"] = []
        out["matrix"] = [{**c, "teacher": None} for c in out["matrix"]]
    return out


# ---------------------------------------------------------------- report cards

class GenerateIn(BaseModel):
    term_id: int
    grade_id: int
    exam_id: int | None = None
    stream_id: int | None = None


@router.post("/report-cards/generate")
def generate_report_cards(body: GenerateIn, ctx: Ctx = Depends(require(*ADMIN, "deputy", "teacher"))):
    """Freeze a snapshot per learner. Re-running refreshes drafts but never touches approved comments."""
    term = ctx.get(Term, body.term_id)
    ctx.get(Grade, body.grade_id)
    exam = ctx.get(Exam, body.exam_id) if body.exam_id else None
    q = select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.grade_id == body.grade_id,
                              Learner.status == "active")
    if body.stream_id:
        q = q.where(Learner.stream_id == body.stream_id)
    size = ctx.db.scalar(select(func.count()).select_from(q.subquery()))
    if queued := jobs.maybe_queue(ctx, "report_cards.generate", body, size):
        return queued
    n = 0
    for l in ctx.db.scalars(q):
        data = academics.build_report_card(ctx.db, l, term, exam)
        rc = ctx.db.scalar(select(ReportCard).where(ReportCard.learner_id == l.id, ReportCard.term_id == term.id,
                                                    ReportCard.exam_id == (exam.id if exam else None))
                           if exam else select(ReportCard).where(ReportCard.learner_id == l.id,
                                                                 ReportCard.term_id == term.id,
                                                                 ReportCard.exam_id.is_(None)))
        if rc is None:
            rc = ReportCard(tenant_id=ctx.tenant_id, learner_id=l.id, term_id=term.id,
                            exam_id=exam.id if exam else None, data=data)
            ctx.db.add(rc)
        if rc.is_published:
            continue
        rc.data = data
        if rc.comment_status != "approved":
            rc.teacher_comment = data["draft_comment"]
        n += 1
    ctx.db.commit()
    return {"generated": n}


def _rc_out(rc: ReportCard) -> dict:
    return {"id": rc.id, "learner_id": rc.learner_id, "term_id": rc.term_id, "exam_id": rc.exam_id,
            "data": rc.data, "teacher_comment": rc.teacher_comment, "principal_comment": rc.principal_comment,
            "comment_status": rc.comment_status, "is_published": rc.is_published, "generated_at": rc.generated_at}


@router.get("/report-cards")
def list_report_cards(term_id: int, grade_id: int | None = None, stream_id: int | None = None,
                      ctx: Ctx = Depends(require_duty(RESULTS, "office"))):
    q = select(ReportCard).join(Learner).where(ReportCard.tenant_id == ctx.tenant_id, ReportCard.term_id == term_id)
    if grade_id:
        q = q.where(Learner.grade_id == grade_id)
    if stream_id:
        q = q.where(Learner.stream_id == stream_id)
    return [_rc_out(r) for r in ctx.db.scalars(q.order_by(Learner.first_name))]


class CommentIn(BaseModel):
    teacher_comment: str | None = None
    principal_comment: str | None = None
    approve: bool = False


@router.patch("/report-cards/{rc_id}")
def edit_comment(rc_id: int, body: CommentIn, ctx: Ctx = Depends(require(*ACADEMIC, "deputy"))):
    """Teachers edit the drafted comment and approve it. Approval is logged."""
    rc = ctx.get(ReportCard, rc_id)
    if rc.is_published:
        raise HTTPException(409, "Already published to parents")
    if body.teacher_comment is not None:
        rc.teacher_comment = body.teacher_comment
    if body.principal_comment is not None:
        rc.principal_comment = body.principal_comment
    if body.approve:
        rc.comment_status = "approved"
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "report_card.comment_approved", "report_card", rc.id)
    ctx.db.commit()
    return _rc_out(rc)


class DraftIn(BaseModel):
    lang: str = Field("en", pattern="^(en|sw)$")


@router.post("/report-cards/{rc_id}/draft-comment")
def redraft(rc_id: int, body: DraftIn, ctx: Ctx = Depends(require(*ACADEMIC))):
    rc = ctx.get(ReportCard, rc_id)
    d = rc.data
    subjects = d.get("cbe") or [{"subject": s["subject"], "mean": s["score"], "max_points": 100}
                                for s in d.get("exam", {}).get("subjects", [])]
    first = d["learner"]["name"].split()[0]
    # Claude sees results only: no name, admission number or class list
    exam, att = d.get("exam") or {}, d.get("attendance") or {}
    results = {"subjects": [{"subject": s["subject"], "value": f"{s['level']} ({s.get('level_label') or ''})"}
                            for s in d.get("cbe") or [] if s.get("level")]
               + [{"subject": s["subject"], "value": f"{s['score']} (class mean {s.get('class_mean')})"}
                  for s in exam.get("subjects", []) if s.get("score") is not None],
               "mean_grade": exam.get("mean_grade"), "mean": exam.get("mean"),
               "rank": f"{exam['rank']} of {exam['out_of']}" if exam.get("rank") else None,
               "attendance": f"{att['present']} of {att['days']} days" if att.get("days") else None}
    text = ai.draft_comment(ctx.db, ctx.tenant, results, body.lang) if results["subjects"] else None
    ctx.db.commit()  # the usage count
    if text:
        return {"draft": text.replace("{name}", first), "by": "claude"}
    return {"draft": academics.draft_comment(d["learner"]["name"], subjects, lang=body.lang), "by": "rules"}


class PublishIn(BaseModel):
    term_id: int
    grade_id: int
    notify: bool = True


@router.post("/report-cards/publish")
def publish(body: PublishIn, ctx: Ctx = Depends(require(*ADMIN, "deputy"))):
    """Release approved report cards to the parent app; optionally SMS parents that results are out."""
    rows = ctx.db.scalars(select(ReportCard).join(Learner).where(
        ReportCard.tenant_id == ctx.tenant_id, ReportCard.term_id == body.term_id,
        Learner.grade_id == body.grade_id, ReportCard.is_published.is_(False))).all()
    pending = [r for r in rows if r.comment_status != "approved"]
    if pending:
        raise HTTPException(409, f"{len(pending)} report cards still have unapproved comments")
    sms = 0
    for r in rows:
        r.is_published = True
        if body.notify:
            l = ctx.db.get(Learner, r.learner_id)
            text = (f"{ctx.tenant.name}: {l.first_name}'s {r.data['term']['name']} report card is ready. "
                    "Open the ElimuBora parent app to view it.")
            for ph in messaging.guardian_phones(ctx.db, l.id, primary_only=True):
                if messaging.send(ctx.db, ctx.tenant_id, ph, text, kind="notice", learner_id=l.id):
                    sms += 1
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "report_cards.published", "term", body.term_id,
          grade_id=body.grade_id, count=len(rows))
    ctx.db.commit()
    return {"published": len(rows), "sms": sms}


@router.get("/completion")
def completion(term_id: int, ctx: Ctx = Depends(require(*RESULTS))):
    """Assessment completion per grade and learning area: results entered vs expected."""
    tasks = ctx.db.scalars(select(AssessmentTask).where(AssessmentTask.tenant_id == ctx.tenant_id,
                                                        AssessmentTask.term_id == term_id)).all()
    counts = dict(ctx.db.execute(select(Learner.grade_id, func.count()).where(
        Learner.tenant_id == ctx.tenant_id, Learner.status == "active").group_by(Learner.grade_id)).all())
    done = dict(ctx.db.execute(select(AssessmentResult.task_id, func.count()).where(
        AssessmentResult.task_id.in_([t.id for t in tasks])).group_by(AssessmentResult.task_id)).all()) if tasks else {}
    expected = sum(counts.get(t.grade_id, 0) for t in tasks)
    entered = sum(done.values())
    return {"tasks": len(tasks), "expected": expected, "entered": entered,
            "percent": round(entered / expected * 100, 1) if expected else None}



