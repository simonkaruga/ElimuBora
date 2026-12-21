"""Analytics: ask-the-data, early warnings, trends, multi-school group view, branches and onboarding."""
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..db import set_tenant
from ..deps import ADMIN, INSIGHT, STAFF, Ctx, get_ctx, require
from ..models import (AttendanceRecord, Branch, Enrollment, Exam, FeeStructure, Grade, Guardian, Invoice, Learner,
                      LearnerGuardian, Mark, Membership, Payment, QuizAttempt, Stream, Subject, Submission, Term)
from ..services import ai, balances
from ..util import audit, kes

router = APIRouter(tags=["insights"])

ATTENDANCE_FLOOR = 85.0  # percent over the last 30 days
LOW_MEAN = 40.0  # percent in the latest exam
DROP = 10.0  # percentage points between the last two exams
QUIET_DAYS = 45  # owing and no payment for this long


def _start_of(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=timezone.utc)


# ----------------------------------------------------------------------------------------------- learner metrics

def metrics(db, tenant_id: int, learners: list[Learner]) -> dict[int, dict]:
    """Per learner: latest and previous exam mean (percent), latest subject percents, 30-day attendance,
    balance and last payment date. One pass per table, so it stays fast for a whole school."""
    ids = [l.id for l in learners]
    out = {i: {"mean": None, "prev_mean": None, "exam": None, "subjects": {}, "attendance": None, "days": 0,
               "balance": 0, "last_paid": None} for i in ids}
    if not ids:
        return out
    exams = {e.id: e for e in db.scalars(select(Exam).where(Exam.tenant_id == tenant_id))}
    per = defaultdict(lambda: defaultdict(list))  # learner -> exam -> [(subject, pct)]
    for lid, eid, sid, score in db.execute(select(Mark.learner_id, Mark.exam_id, Mark.subject_id, Mark.score)
                                           .where(Mark.tenant_id == tenant_id, Mark.learner_id.in_(ids))):
        e = exams.get(eid)
        if e and e.out_of:
            per[lid][eid].append((sid, 100.0 * score / e.out_of))
    for lid, by_exam in per.items():
        order = sorted(by_exam, key=lambda eid: (exams[eid].created_at, eid), reverse=True)
        latest = by_exam[order[0]]
        out[lid]["mean"] = round(sum(p for _, p in latest) / len(latest), 1)
        out[lid]["exam"] = exams[order[0]].name
        out[lid]["subjects"] = {sid: round(p, 1) for sid, p in latest}
        if len(order) > 1:
            prev = by_exam[order[1]]
            out[lid]["prev_mean"] = round(sum(p for _, p in prev) / len(prev), 1)
    since = date.today() - timedelta(days=30)
    for lid, status, n in db.execute(select(AttendanceRecord.learner_id, AttendanceRecord.status, func.count())
                                     .where(AttendanceRecord.tenant_id == tenant_id,
                                            AttendanceRecord.learner_id.in_(ids), AttendanceRecord.day >= since)
                                     .group_by(AttendanceRecord.learner_id, AttendanceRecord.status)):
        m = out[lid]
        m["days"] += n
        m["_present"] = m.get("_present", 0) + (n if status in ("present", "late", "excused") else 0)
    for m in out.values():
        if m["days"]:
            m["attendance"] = round(100.0 * m.pop("_present", 0) / m["days"], 1)
        m.pop("_present", None)
    for lid, bal in balances.balances_for(db, tenant_id, ids).items():
        out[lid]["balance"] = bal
    for lid, last in db.execute(select(Payment.learner_id, func.max(Payment.received_at))
                                .where(Payment.tenant_id == tenant_id, Payment.learner_id.in_(ids),
                                       Payment.status == "matched", Payment.kind == "receipt")
                                .group_by(Payment.learner_id)):
        out[lid]["last_paid"] = last.date() if last else None
    return out


def _row(l: Learner, m: dict) -> dict:
    return {"id": l.id, "admission_no": l.admission_no, "name": l.full_name,
            "grade": l.grade.name if l.grade else None, "stream": l.stream.name if l.stream else None,
            "mean": m["mean"], "prev_mean": m["prev_mean"], "exam": m["exam"], "attendance": m["attendance"],
            "balance_cents": m["balance"], "last_paid": m["last_paid"]}


# ----------------------------------------------------------------------------------------------- ask the data

class QueryIn(BaseModel):
    grade_id: int | None = None
    stream_id: int | None = None
    subject_id: int | None = None
    score_below: float | None = None
    score_above: float | None = None
    attendance_below: float | None = None
    balance_above_cents: int | None = None
    no_payment_days: int | None = None
    gender: str | None = Field(None, pattern="^(male|female)$")
    boarders: bool | None = None


def run_query(ctx: Ctx, f: QueryIn) -> list[dict]:
    q = select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.status == "active")
    if f.grade_id:
        q = q.where(Learner.grade_id == f.grade_id)
    if f.stream_id:
        q = q.where(Learner.stream_id == f.stream_id)
    if f.gender:
        q = q.where(func.lower(Learner.gender).in_([f.gender, f.gender[0]]))
    if f.boarders is not None:
        q = q.where(Learner.is_boarder == f.boarders)
    learners = list(ctx.db.scalars(q.order_by(Learner.grade_id, Learner.admission_no)))
    ms = metrics(ctx.db, ctx.tenant_id, learners)
    rows = []
    for l in learners:
        m = ms[l.id]
        score = m["subjects"].get(f.subject_id) if f.subject_id else m["mean"]
        if f.score_below is not None and (score is None or score >= f.score_below):
            continue
        if f.score_above is not None and (score is None or score <= f.score_above):
            continue
        if f.attendance_below is not None and (m["attendance"] is None or m["attendance"] >= f.attendance_below):
            continue
        if f.balance_above_cents is not None and m["balance"] <= f.balance_above_cents:
            continue
        if f.no_payment_days is not None and m["last_paid"] and \
                m["last_paid"] >= date.today() - timedelta(days=f.no_payment_days):
            continue
        r = _row(l, m)
        if f.subject_id:
            r["subject_score"] = score
        rows.append(r)
    return rows


SUBJECT_WORDS = {"maths?": "MAT", "hesabu": "MAT", "hisabati": "MAT", "kiingereza": "ENG", "science": "ISC",
                 "sayansi": "ISC", "social": "SST", "computer": "CMP", "cre": "CRE", "biology": "BIO"}
NUM = r"(\d[\d,]*(?:\.\d+)?)\s*(?:(k|elfu)\b)?"


def _num(s: str, k: str | None) -> float:
    v = float(s.replace(",", ""))
    return v * 1000 if k else v


def parse_question(ctx: Ctx, text: str) -> tuple[QueryIn, list[str]]:
    """Turn a plain question into filters. Says what it understood, so the user can check it."""
    t = " " + text.lower().replace("%", " percent ") + " "
    f, said, subject_name = QueryIn(), [], None
    grades = list(ctx.db.scalars(select(Grade).where(Grade.tenant_id == ctx.tenant_id)))
    # "grade 4", "pp1", "form 2", "darasa la 4"
    t2 = re.sub(r"darasa\s+(?:la\s+)?(\d+)", r"grade \1", t)
    for g in sorted(grades, key=lambda g: -len(g.name)):
        if re.search(rf"\b{re.escape(g.name.lower())}\b", t2):
            f.grade_id = g.id
            said.append(g.name)
            for s in ctx.db.scalars(select(Stream).where(Stream.grade_id == g.id)):
                if re.search(rf"\b{re.escape(g.name.lower())}\s*{re.escape(s.name.lower())}\b", t2):
                    f.stream_id = s.id
                    said[-1] = f"{g.name} {s.name}"
            break
    for word, code in SUBJECT_WORDS.items():
        t = re.sub(rf"\b{word}\b", f" {code.lower()} ", t)
    for s in ctx.db.scalars(select(Subject).where(Subject.tenant_id == ctx.tenant_id)
                            .order_by(func.length(Subject.name).desc())):
        if re.search(rf"\b({re.escape(s.name.lower())}|{re.escape(s.code.lower())})\b", t):
            f.subject_id, subject_name = s.id, s.name
            break
    att = re.search(r"attend|absent|missing school|hawaji|utoro", t)
    money = re.search(r"\bowe|owing|balance|arrears|deni|salio|fees?\b|karo|not paid|haven'?t paid|hawajalipa", t)
    below = re.search(rf"(?:below|under|less than|lower than|chini ya|<)\s*(?:kes|ksh)?\s*{NUM}", t)
    above = re.search(rf"(?:above|over|more than|greater than|at least|zaidi ya|>)\s*(?:kes|ksh)?\s*{NUM}", t)
    if money:
        amt = re.search(rf"(?:kes|ksh)\s*{NUM}|{NUM}\s*(?:shillings|bob|kes|ksh)", t)
        if above:
            f.balance_above_cents = int(_num(above.group(1), above.group(2)) * 100)
        elif amt:
            f.balance_above_cents = int(_num(amt.group(1) or amt.group(3), amt.group(2) or amt.group(4)) * 100)
        else:
            f.balance_above_cents = 0
        said.append(f"owing more than {kes(f.balance_above_cents)}" if f.balance_above_cents else "owing fees")
        days = re.search(r"(\d+)\s*(?:days|siku)", t)
        if re.search(r"not paid|haven'?t paid|no payment|hawajalipa", t) or days:
            f.no_payment_days = int(days.group(1)) if days else 30
            said.append(f"no payment in {f.no_payment_days} days")
    elif att:
        f.attendance_below = _num(below.group(1), None) if below else ATTENDANCE_FLOOR
        said.append(f"attendance below {f.attendance_below:g}% (last 30 days)")
    if not money and not att:
        what = f"{subject_name} score" if subject_name else "mean score"
        if below:
            f.score_below = _num(below.group(1), None)
            said.append(f"{what} below {f.score_below:g}%")
        elif above:
            f.score_above = _num(above.group(1), None)
            said.append(f"{what} above {f.score_above:g}%")
        elif re.search(r"fail|weak|struggl|wanaofeli|dhaifu", t):
            f.score_below = LOW_MEAN
            said.append(f"{what} below {LOW_MEAN:g}%")
        elif re.search(r"\btop|best|bora", t):
            f.score_above = 80.0
            said.append(f"{what} above 80%")
    if subject_name and not any(subject_name in x for x in said):
        said.append(subject_name)
    if re.search(r"\bgirls?\b|wasichana|female", t):
        f.gender = "female"
        said.append("girls")
    elif re.search(r"\bboys?\b|wavulana|\bmale\b", t):
        f.gender = "male"
        said.append("boys")
    if re.search(r"boarder|bweni", t):
        f.boarders = True
        said.append("boarders")
    return f, said


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=300)


def describe(ctx: Ctx, f: QueryIn) -> list[str]:
    """What a set of filters means, in words, from the filters themselves (not from whoever chose them)."""
    said = []
    if f.grade_id:
        g = ctx.db.get(Grade, f.grade_id)
        st = ctx.db.get(Stream, f.stream_id) if f.stream_id else None
        said.append(f"{g.name} {st.name}" if st else g.name)
    subject = ctx.db.get(Subject, f.subject_id).name if f.subject_id else None
    what = f"{subject} score" if subject else "mean score"
    if f.score_below is not None:
        said.append(f"{what} below {f.score_below:g}%")
    if f.score_above is not None:
        said.append(f"{what} above {f.score_above:g}%")
    if subject and f.score_below is None and f.score_above is None:
        said.append(subject)
    if f.attendance_below is not None:
        said.append(f"attendance below {f.attendance_below:g}% (last 30 days)")
    if f.balance_above_cents is not None:
        said.append(f"owing more than {kes(f.balance_above_cents)}" if f.balance_above_cents else "owing fees")
    if f.no_payment_days:
        said.append(f"no payment in {f.no_payment_days} days")
    if f.gender:
        said.append("girls" if f.gender == "female" else "boys")
    if f.boarders is not None:
        said.append("boarders" if f.boarders else "day scholars")
    return said


def _pct(v: float | None) -> float | None:
    return None if v is None else min(max(float(v), 0.0), 100.0)


def claude_question(ctx: Ctx, text: str) -> QueryIn | None:
    """Claude chooses filters from the school's own grade, stream and subject names; the database does the rest."""
    if not ai.available(ctx.db, ctx.tenant):
        return None
    grades = list(ctx.db.scalars(select(Grade).where(Grade.tenant_id == ctx.tenant_id).order_by(Grade.id)))
    streams = list(ctx.db.scalars(select(Stream).where(Stream.tenant_id == ctx.tenant_id)))
    subjects = list(ctx.db.scalars(select(Subject).where(Subject.tenant_id == ctx.tenant_id)))
    got = ai.ask_filters(ctx.db, ctx.tenant, text, [g.name for g in grades], [s.name for s in streams],
                         [s.name for s in subjects])
    if got is None or not got.understood:
        return None
    by = lambda rows, name: next((r for r in rows if name and r.name.strip().lower() == name.strip().lower()), None)  # noqa: E731
    f = QueryIn(gender=got.gender, boarders=got.boarders)
    if g := by(grades, got.grade):
        f.grade_id = g.id
        if st := by([s for s in streams if s.grade_id == g.id], got.stream):
            f.stream_id = st.id
    if sub := by(subjects, got.subject) or next((s for s in subjects if got.subject and
                                                 s.code.lower() == got.subject.strip().lower()), None):
        f.subject_id = sub.id
    f.score_below, f.score_above, f.attendance_below = (_pct(got.score_below), _pct(got.score_above),
                                                        _pct(got.attendance_below))
    if got.balance_above_kes is not None:
        f.balance_above_cents = max(int(got.balance_above_kes * 100), 0)
    if got.no_payment_days:
        f.no_payment_days = min(max(int(got.no_payment_days), 1), 3650)
    return f


@router.post("/api/insights/ask")
def ask(body: AskIn, ctx: Ctx = Depends(require(*INSIGHT))):
    f, by = claude_question(ctx, body.question), "claude"
    ctx.db.commit()  # the usage count
    said = describe(ctx, f) if f else []
    if not said:
        (f, said), by = parse_question(ctx, body.question), "rules"
    if not said:
        raise HTTPException(422, "I could not find a class, subject, score, fee or attendance filter in that. "
                                 "Try: 'Grade 6 below 40% in maths' or 'learners owing over KES 10,000'.")
    rows = run_query(ctx, f)
    return {"understood": said, "by": by, "filters": f.model_dump(exclude_none=True), "count": len(rows),
            "learners": rows,
            "total_balance_cents": sum(max(r["balance_cents"], 0) for r in rows)}


@router.post("/api/insights/query")
def query(body: QueryIn, ctx: Ctx = Depends(require(*INSIGHT))):
    rows = run_query(ctx, body)
    return {"count": len(rows), "learners": rows}


# ----------------------------------------------------------------------------------------------- early warnings

@router.get("/api/insights/early-warnings")
def early_warnings(min_signals: int = 2, grade_id: int | None = None, ctx: Ctx = Depends(require(*INSIGHT))):
    """Learners showing several warning signs at once: the ones a class teacher should call about this week."""
    q = select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.status == "active")
    if grade_id:
        q = q.where(Learner.grade_id == grade_id)
    learners = list(ctx.db.scalars(q))
    ms = metrics(ctx.db, ctx.tenant_id, learners)
    quiet_since = date.today() - timedelta(days=QUIET_DAYS)
    out = []
    for l in learners:
        m, reasons = ms[l.id], []
        if m["attendance"] is not None and m["days"] >= 5 and m["attendance"] < ATTENDANCE_FLOOR:
            reasons.append({"kind": "attendance", "text": f"Attendance {m['attendance']:g}% in the last 30 days"})
        if m["mean"] is not None and m["mean"] < LOW_MEAN:
            reasons.append({"kind": "low_marks", "text": f"Mean {m['mean']:g}% in {m['exam']}"})
        if m["mean"] is not None and m["prev_mean"] is not None and m["prev_mean"] - m["mean"] >= DROP:
            reasons.append({"kind": "falling", "text": f"Mean fell {m['prev_mean'] - m['mean']:.1f} points "
                                                       f"({m['prev_mean']:g}% to {m['mean']:g}%)"})
        if m["balance"] > 0 and (m["last_paid"] is None or m["last_paid"] < quiet_since):
            when = f"since {m['last_paid']:%d %b %Y}" if m["last_paid"] else "on record"
            reasons.append({"kind": "fees", "text": f"Owes {kes(m['balance'])}, no payment {when}"})
        if len(reasons) >= max(min_signals, 1):
            r = _row(l, m)
            r["reasons"] = reasons
            r["level"] = "high" if len(reasons) >= 3 else "watch" if len(reasons) == 1 else "medium"
            out.append(r)
    out.sort(key=lambda r: (-len(r["reasons"]), r["grade"] or "", r["name"]))
    return {"rules": {"attendance_below": ATTENDANCE_FLOOR, "mean_below": LOW_MEAN, "drop_points": DROP,
                      "no_payment_days": QUIET_DAYS}, "count": len(out), "learners": out}


# ----------------------------------------------------------------------------------------------- trends

@router.get("/api/insights/trends")
def trends(ctx: Ctx = Depends(require(*INSIGHT))):
    db, tid, today = ctx.db, ctx.tenant_id, date.today()
    terms = list(db.scalars(select(Term).where(Term.tenant_id == tid, Term.start_date <= today)
                            .order_by(Term.start_date.desc()).limit(6)))[::-1]
    enrol = dict(db.execute(select(Enrollment.term_id, func.count()).where(Enrollment.tenant_id == tid)
                            .group_by(Enrollment.term_id)).all())
    enrolment = [{"label": f"{t.name} {t.start_date.year}", "learners": int(enrol.get(t.id, 0))} for t in terms]

    first_month = date(today.year - (1 if today.month < 12 else 0), (today.month % 12) + 1, 1)
    month = func.date_trunc("month", Payment.received_at)
    paid = dict(db.execute(select(month, func.sum(Payment.amount_cents))
                           .where(Payment.tenant_id == tid, Payment.status == "matched",
                                  Payment.received_at >= _start_of(first_month)).group_by(month)).all())
    collections, d = [], first_month
    paid = {k.date().replace(day=1): int(v) for k, v in paid.items()}
    for _ in range(12):
        collections.append({"label": f"{d:%b %y}", "cents": paid.get(d, 0)})
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)

    week0 = today - timedelta(days=today.weekday() + 7 * 11)
    att = defaultdict(lambda: [0, 0])
    for day, status, n in db.execute(select(AttendanceRecord.day, AttendanceRecord.status, func.count())
                                     .where(AttendanceRecord.tenant_id == tid, AttendanceRecord.day >= week0)
                                     .group_by(AttendanceRecord.day, AttendanceRecord.status)):
        wk = day - timedelta(days=day.weekday())
        att[wk][1] += n
        if status in ("present", "late", "excused"):
            att[wk][0] += n
    attendance = []
    for i in range(12):
        wk = week0 + timedelta(weeks=i)
        p, n = att.get(wk, (0, 0))
        attendance.append({"label": f"{wk:%d %b}", "percent": round(100 * p / n, 1) if n else None})

    exams = list(db.scalars(select(Exam).where(Exam.tenant_id == tid).order_by(Exam.created_at.desc()).limit(8)))[::-1]
    means = dict(db.execute(select(Mark.exam_id, func.avg(Mark.score)).where(Mark.exam_id.in_([e.id for e in exams]))
                            .group_by(Mark.exam_id)).all()) if exams else {}
    grades = {g.id: g.name for g in db.scalars(select(Grade).where(Grade.tenant_id == tid))}
    exam_means = [{"label": f"{grades.get(e.grade_id, '')} {e.name}".strip(),
                   "percent": round(100 * float(means[e.id]) / e.out_of, 1) if e.id in means and e.out_of else None}
                  for e in exams]

    lms_from = _start_of(today - timedelta(days=today.weekday() + 7 * 7))
    wk = func.date_trunc("week", Submission.submitted_at)
    subs = {k.date(): int(n) for k, n in db.execute(
        select(wk, func.count()).where(Submission.tenant_id == tid, Submission.submitted_at >= lms_from)
        .group_by(wk)).all()}
    wk2 = func.date_trunc("week", QuizAttempt.submitted_at)
    quiz = {k.date(): int(n) for k, n in db.execute(
        select(wk2, func.count()).where(QuizAttempt.tenant_id == tid, QuizAttempt.submitted_at >= lms_from)
        .group_by(wk2)).all()}
    lms = []
    for i in range(8):
        w = lms_from.date() + timedelta(weeks=i)
        lms.append({"label": f"{w:%d %b}", "submissions": subs.get(w, 0), "quiz_attempts": quiz.get(w, 0)})
    return {"enrolment": enrolment, "collections": collections, "attendance": attendance, "exam_means": exam_means,
            "lms": lms}


# ----------------------------------------------------------------------------------------------- group and branches

def school_summary(db, tenant_id: int, branch_id: int | None = None, all_branches: bool = True) -> dict:
    q = select(Learner.id).where(Learner.tenant_id == tenant_id, Learner.status == "active")
    if not all_branches:
        q = q.where(Learner.branch_id == branch_id)
    ids = list(db.scalars(q))
    bals = balances.balances_for(db, tenant_id, ids) if ids else {}
    since = date.today() - timedelta(days=30)
    collected = 0
    if ids:
        collected = int(db.scalar(select(func.coalesce(func.sum(Payment.amount_cents), 0)).where(
            Payment.tenant_id == tenant_id, Payment.learner_id.in_(ids), Payment.status == "matched",
            Payment.received_at >= _start_of(since))) or 0)
    present = total = 0
    if ids:
        for status, n in db.execute(select(AttendanceRecord.status, func.count()).where(
                AttendanceRecord.tenant_id == tenant_id, AttendanceRecord.learner_id.in_(ids),
                AttendanceRecord.day >= since).group_by(AttendanceRecord.status)):
            total += n
            present += n if status in ("present", "late", "excused") else 0
    return {"learners": len(ids), "outstanding_cents": sum(b for b in bals.values() if b > 0),
            "collected_30d_cents": collected, "attendance_30d": round(100 * present / total, 1) if total else None,
            "owing_learners": sum(1 for b in bals.values() if b > 0)}


@router.get("/api/group/overview")
def group_overview(ctx: Ctx = Depends(get_ctx)):
    """Every school this person directs, side by side, and this school's branches."""
    if ctx.role != "director":
        raise HTTPException(403, "Needs role: director")
    schools = []
    for m in ctx.db.scalars(select(Membership).where(Membership.user_id == ctx.user.id, Membership.is_active,
                                                     Membership.role == "director")):
        set_tenant(ctx.db, m.tenant_id)  # row-level security: look at each school the person directs in turn
        s = school_summary(ctx.db, m.tenant_id)
        staff = ctx.db.scalar(select(func.count()).where(Membership.tenant_id == m.tenant_id, Membership.is_active,
                                                         Membership.role.in_(STAFF))) or 0
        schools.append({"tenant_id": m.tenant_id, "membership_id": m.id, "name": m.tenant.name,
                        "county": m.tenant.county, "plan": m.tenant.plan, "staff": int(staff), **s})
    set_tenant(ctx.db, ctx.tenant_id)
    branches = []
    for b in ctx.db.scalars(select(Branch).where(Branch.tenant_id == ctx.tenant_id).order_by(Branch.name)):
        branches.append({"id": b.id, "name": b.name, **school_summary(ctx.db, ctx.tenant_id, b.id, False)})
    if branches:
        rest = school_summary(ctx.db, ctx.tenant_id, None, False)
        if rest["learners"]:
            branches.append({"id": None, "name": "No branch set", **rest})
    keys = ("learners", "outstanding_cents", "collected_30d_cents", "owing_learners", "staff")
    totals = {k: sum(s[k] for s in schools) for k in keys}
    return {"schools": schools, "totals": totals, "branches": branches}


class BranchIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)


@router.get("/api/branches")
def list_branches(ctx: Ctx = Depends(require(*STAFF))):
    counts = dict(ctx.db.execute(select(Learner.branch_id, func.count()).where(
        Learner.tenant_id == ctx.tenant_id, Learner.status == "active").group_by(Learner.branch_id)).all())
    return [{"id": b.id, "name": b.name, "learners": int(counts.get(b.id, 0))}
            for b in ctx.db.scalars(select(Branch).where(Branch.tenant_id == ctx.tenant_id).order_by(Branch.name))]


@router.post("/api/branches")
def add_branch(body: BranchIn, ctx: Ctx = Depends(require(*ADMIN))):
    if ctx.db.scalar(select(Branch.id).where(Branch.tenant_id == ctx.tenant_id,
                                            func.lower(Branch.name) == body.name.strip().lower())):
        raise HTTPException(409, "A branch with that name exists")
    b = Branch(tenant_id=ctx.tenant_id, name=body.name.strip())
    ctx.db.add(b)
    ctx.db.flush()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "branch.created", "branch", b.id, name=b.name)
    ctx.db.commit()
    return {"id": b.id, "name": b.name, "learners": 0}


class AssignIn(BaseModel):
    learner_ids: list[int] = []
    grade_id: int | None = None  # or a whole grade at once


@router.post("/api/branches/{branch_id}/assign")
def assign_branch(branch_id: int, body: AssignIn, ctx: Ctx = Depends(require(*ADMIN))):
    b = ctx.get(Branch, branch_id) if branch_id else None
    q = select(Learner).where(Learner.tenant_id == ctx.tenant_id)
    if body.grade_id:
        q = q.where(Learner.grade_id == body.grade_id, Learner.status == "active")
    elif body.learner_ids:
        q = q.where(Learner.id.in_(body.learner_ids))
    else:
        raise HTTPException(422, "Choose learners or a grade")
    n = 0
    for l in ctx.db.scalars(q):
        l.branch_id = b.id if b else None
        n += 1
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "branch.assigned", "branch", branch_id, learners=n)
    ctx.db.commit()
    return {"assigned": n}


# ----------------------------------------------------------------------------------------------- onboarding

@router.get("/api/onboarding")
def onboarding(ctx: Ctx = Depends(require(*STAFF))):
    """What a new school still has to do before parents start paying through ElimuBora."""
    db, t, tid = ctx.db, ctx.tenant, ctx.tenant_id

    def count(model, *where) -> int:
        return int(db.scalar(select(func.count()).select_from(model).where(model.tenant_id == tid, *where)) or 0)

    term = db.scalar(select(Term).where(Term.tenant_id == tid, Term.is_current))
    steps = [
        ("profile", "School phone and address", bool(t.phone and t.address), "/setup"),
        ("term", "Current term set", term is not None, "/setup"),
        ("streams", "Streams created", count(Stream) > 0, "/setup"),
        ("fees", "Fee structure for the current term",
         bool(term and count(FeeStructure, FeeStructure.term_id == term.id)), "/fees"),
        ("learners", "Learners imported", count(Learner) > 0, "/learners"),
        ("guardians", "Parent phone numbers on file",
         int(db.scalar(select(func.count(func.distinct(LearnerGuardian.learner_id))).join(
             Guardian, Guardian.id == LearnerGuardian.guardian_id).where(LearnerGuardian.tenant_id == tid)) or 0) > 0,
         "/learners"),
        ("staff", "Staff invited", count(Membership, Membership.role.in_(STAFF)) > 1, "/setup"),
        ("mpesa", "M-Pesa paybill connected", bool(t.mpesa_shortcode), "/setup"),
        ("invoices", "First invoices issued", count(Invoice) > 0, "/fees"),
        ("payment", "First payment received", count(Payment, Payment.status == "matched") > 0, "/payments"),
    ]
    if "fees" not in ctx.billing["features"]:  # not in the school's plan: not something left to do
        steps = [s for s in steps if s[0] not in ("fees", "mpesa", "invoices", "payment")]
    out = [{"key": k, "label": label, "done": done, "link": link} for k, label, done, link in steps]
    done = sum(1 for s in out if s["done"])
    return {"steps": out, "done": done, "total": len(out), "complete": done == len(out)}
