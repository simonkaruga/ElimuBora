"""Grading, exam analysis, CBE summaries, report-card snapshots and comment drafting."""
from collections import defaultdict
from statistics import mean

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (AssessmentResult, AssessmentTask, AttendanceRecord, Exam, GradeBand, GradingScheme, Learner,
                      Mark, RubricLevel, Stream, Subject, TeachingLoad, Term, User)
from . import balances


def band_for(bands: list[GradeBand], percent: float) -> GradeBand | None:
    for b in sorted(bands, key=lambda b: -b.min_score):
        if percent >= b.min_score:
            return b
    return None


def _rank(values: dict[int, float]) -> dict[int, int]:
    """Competition ranking (1, 2, 2, 4)."""
    ordered = sorted(values.items(), key=lambda kv: -kv[1])
    ranks, prev, pos = {}, None, 0
    for i, (k, v) in enumerate(ordered, 1):
        if v != prev:
            pos, prev = i, v
        ranks[k] = pos
    return ranks


def analyse_exam(db: Session, exam: Exam) -> dict:
    scheme = db.get(GradingScheme, exam.grading_scheme_id)
    bands = list(scheme.bands)
    marks = db.scalars(select(Mark).where(Mark.exam_id == exam.id)).all()
    learners = {l.id: l for l in db.scalars(select(Learner).where(
        Learner.id.in_({m.learner_id for m in marks}) if marks else Learner.id == -1))}
    subjects = {s.id: s for s in db.scalars(select(Subject).where(Subject.tenant_id == exam.tenant_id))}
    per_learner: dict[int, dict[int, float]] = defaultdict(dict)
    for m in marks:
        per_learner[m.learner_id][m.subject_id] = m.score / exam.out_of * 100

    totals = {lid: sum(s.values()) for lid, s in per_learner.items()}
    means = {lid: totals[lid] / len(s) for lid, s in per_learner.items() if s}
    points = {lid: mean((band_for(bands, v).points if band_for(bands, v) else 0) for v in s.values())
              for lid, s in per_learner.items() if s}
    overall_rank = _rank(means)
    by_stream: dict[int | None, dict[int, float]] = defaultdict(dict)
    for lid, v in means.items():
        by_stream[learners[lid].stream_id][lid] = v
    stream_rank = {lid: r for s in by_stream.values() for lid, r in _rank(s).items()}

    previous = db.scalar(select(Exam).where(Exam.tenant_id == exam.tenant_id, Exam.grade_id == exam.grade_id,
                                            Exam.id < exam.id).order_by(Exam.id.desc()))
    prev_means = {}
    prev_subj: dict[int, list[float]] = defaultdict(list)  # subject -> scores in the previous exam
    prev_cell: dict[tuple, list[float]] = defaultdict(list)  # (stream, subject) -> scores in the previous exam
    if previous:
        pm = defaultdict(list)
        prev_marks = db.scalars(select(Mark).where(Mark.exam_id == previous.id)).all()
        prev_streams = dict(db.execute(select(Learner.id, Learner.stream_id).where(
            Learner.id.in_({m.learner_id for m in prev_marks}) if prev_marks else Learner.id == -1)).all())
        for m in prev_marks:
            v = m.score / previous.out_of * 100
            pm[m.learner_id].append(v)
            prev_subj[m.subject_id].append(v)
            prev_cell[(prev_streams.get(m.learner_id), m.subject_id)].append(v)
        prev_means = {k: mean(v) for k, v in pm.items()}

    rows = []
    for lid, s in per_learner.items():
        l = learners[lid]
        mb = band_for(bands, means[lid])
        rows.append({
            "learner_id": lid, "admission_no": l.admission_no, "name": l.full_name,
            "stream": l.stream.name if l.stream else None,
            "subjects": {subjects[sid].code: {"score": round(v, 1), "grade": (band_for(bands, v) or mb).label}
                         for sid, v in s.items() if sid in subjects},
            "total": round(totals[lid], 1), "mean": round(means[lid], 2), "mean_points": round(points[lid], 2),
            "mean_grade": mb.label if mb else None,
            "rank": overall_rank[lid], "stream_rank": stream_rank[lid], "out_of": len(means),
            "stream_out_of": len(by_stream[l.stream_id]),
            "deviation": round(means[lid] - prev_means[lid], 2) if lid in prev_means else None,
        })
    rows.sort(key=lambda r: r["rank"])

    subj = defaultdict(list)
    for s in per_learner.values():
        for sid, v in s.items():
            subj[sid].append(v)
    subject_stats = []
    for sid, vals in subj.items():
        if sid not in subjects:
            continue
        b = band_for(bands, mean(vals))
        subject_stats.append({"subject_id": sid, "code": subjects[sid].code, "name": subjects[sid].name,
                              "entries": len(vals), "mean": round(mean(vals), 2), "mean_grade": b.label if b else None,
                              "highest": round(max(vals), 1), "lowest": round(min(vals), 1),
                              "deviation": _change(vals, prev_subj.get(sid))})
    subject_stats.sort(key=lambda r: -r["mean"])
    stream_stats = [{"stream": learners[next(iter(v))].stream.name if learners[next(iter(v))].stream else "—",
                     "entries": len(v), "mean": round(mean(v.values()), 2)} for v in by_stream.values() if v]
    stream_stats.sort(key=lambda r: -r["mean"])
    grade_dist = defaultdict(int)
    for r in rows:
        grade_dist[r["mean_grade"]] += 1
    matrix, teachers = _by_teacher(db, exam, bands, subjects, learners, per_learner, prev_cell)
    improvers = sorted([r for r in rows if r["deviation"] and r["deviation"] > 0], key=lambda r: -r["deviation"])[:10]
    return {"exam": {"id": exam.id, "name": exam.name, "out_of": exam.out_of, "scheme": scheme.name},
            "previous_exam": previous.name if previous else None,
            "entries": len(rows), "mean": round(mean(means.values()), 2) if means else None,
            "learners": rows, "subjects": subject_stats, "streams": stream_stats,
            "grade_distribution": dict(grade_dist), "top_improvers": improvers,
            "matrix": matrix, "teachers": teachers}


def _change(now: list[float], before: list[float] | None) -> float | None:
    """How far a group's mean moved since the previous exam, in percentage points. None without a previous exam."""
    return round(mean(now) - mean(before), 2) if now and before else None


def _by_teacher(db: Session, exam: Exam, bands, subjects: dict, learners: dict, per_learner: dict,
                prev_cell: dict) -> tuple[list[dict], list[dict]]:
    """The stream-by-subject grid, each cell with its teacher, and each teacher's results across their classes.
    Who teaches what comes from the timetable's teaching loads."""
    cells: dict[tuple, list[float]] = defaultdict(list)
    for lid, s in per_learner.items():
        for sid, v in s.items():
            if sid in subjects:
                cells[(learners[lid].stream_id, sid)].append(v)
    stream_ids = {k[0] for k in cells if k[0] is not None}
    streams = {s.id: s.name for s in db.scalars(select(Stream).where(Stream.id.in_(stream_ids)))} if stream_ids else {}
    loads = {(l.stream_id, l.subject_id): l.teacher_id for l in db.scalars(select(TeachingLoad).where(
        TeachingLoad.tenant_id == exam.tenant_id, TeachingLoad.stream_id.in_(stream_ids)))} if stream_ids else {}
    tids = {t for t in loads.values() if t}
    names = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(tids)))} if tids else {}

    matrix, mine = [], defaultdict(lambda: {"now": [], "before": [], "classes": []})
    for (stream_id, sid), vals in cells.items():
        tid = loads.get((stream_id, sid))
        b = band_for(bands, mean(vals))
        matrix.append({"stream_id": stream_id, "stream": streams.get(stream_id, "—"), "code": subjects[sid].code,
                       "mean": round(mean(vals), 2), "mean_grade": b.label if b else None, "entries": len(vals),
                       "teacher": names.get(tid), "deviation": _change(vals, prev_cell.get((stream_id, sid)))})
        if tid:
            t = mine[tid]
            t["now"] += vals
            t["before"] += prev_cell.get((stream_id, sid), [])
            t["classes"].append(f"{streams.get(stream_id, '—')} {subjects[sid].code}")
    matrix.sort(key=lambda c: (c["stream"], c["code"]))
    teachers = []
    for tid, t in mine.items():
        b = band_for(bands, mean(t["now"]))
        teachers.append({"teacher_id": tid, "name": names.get(tid, "—"), "classes": sorted(t["classes"]),
                         "entries": len(t["now"]), "mean": round(mean(t["now"]), 2),
                         "mean_grade": b.label if b else None, "deviation": _change(t["now"], t["before"])})
    teachers.sort(key=lambda r: -r["mean"])
    return matrix, teachers


def cbe_summary(db: Session, learner_id: int, term_id: int) -> list[dict]:
    """Per learning area: average rubric points across the term's tasks, mapped back to a level."""
    rows = db.execute(
        select(AssessmentTask.subject_id, AssessmentTask.scheme_id, RubricLevel.points, AssessmentTask.name,
               RubricLevel.code)
        .join(AssessmentResult, AssessmentResult.task_id == AssessmentTask.id)
        .join(RubricLevel, RubricLevel.id == AssessmentResult.rubric_level_id)
        .where(AssessmentResult.learner_id == learner_id, AssessmentTask.term_id == term_id)).all()
    by_subject = defaultdict(list)
    scheme_of = {}
    for sid, scheme_id, pts, _name, _code in rows:
        by_subject[sid].append(pts)
        scheme_of[sid] = scheme_id
    out = []
    for sid, pts in by_subject.items():
        subject = db.get(Subject, sid)
        levels = db.scalars(select(RubricLevel).where(RubricLevel.scheme_id == scheme_of[sid])
                            .order_by(RubricLevel.points.desc())).all()
        avg = mean(pts)
        level = min(levels, key=lambda lv: abs(lv.points - avg)) if levels else None
        out.append({"subject_id": sid, "subject": subject.name, "code": subject.code, "tasks": len(pts),
                    "average_points": round(avg, 2), "level": level.code if level else None,
                    "level_label": level.label if level else None, "max_points": levels[0].points if levels else None})
    return sorted(out, key=lambda r: r["subject"])


def draft_comment(name: str, subjects: list[dict], mean_grade: str | None = None, lang: str = "en") -> str:
    """Draft a report comment from results. A teacher edits and approves it before it is issued."""
    first = name.split()[0]
    scored = [(s.get("subject"), s.get("average_points") or s.get("mean") or 0, s.get("max_points") or 100)
              for s in subjects]
    scored = [(n, p / m if m else 0) for n, p, m in scored if n]
    if not scored:
        return (f"{first} has not been assessed yet this term." if lang == "en"
                else f"{first} bado hajatathminiwa muhula huu.")
    scored.sort(key=lambda x: -x[1])
    strong = [n for n, r in scored if r >= 0.75][:2]
    weak = [n for n, r in scored if r < 0.5][-2:]
    overall = mean(r for _, r in scored)
    if lang == "sw":
        opening = ("ni mwanafunzi hodari" if overall >= 0.75 else "anajitahidi vizuri" if overall >= 0.5
                   else "anahitaji msaada zaidi")
        parts = [f"{first} {opening} muhula huu."]
        if strong:
            parts.append(f"Amefanya vizuri sana katika {' na '.join(strong)}.")
        if weak:
            parts.append(f"Aongeze bidii katika {' na '.join(weak)}.")
        parts.append("Endelea hivyo!" if overall >= 0.5 else "Tushirikiane nyumbani na shuleni kumsaidia.")
        return " ".join(parts)
    opening = ("has had an excellent term" if overall >= 0.75 else "has made steady progress this term"
               if overall >= 0.5 else "needs more support to meet expectations")
    parts = [f"{first} {opening}."]
    if strong:
        parts.append(f"Strong performance in {' and '.join(strong)}.")
    if weak:
        parts.append(f"More practice is needed in {' and '.join(weak)}.")
    parts.append("Keep it up!" if overall >= 0.5 else "Let us work together at home and in school to help.")
    return " ".join(parts)


def build_report_card(db: Session, learner: Learner, term: Term, exam: Exam | None) -> dict:
    data: dict = {"learner": {"id": learner.id, "name": learner.full_name, "admission_no": learner.admission_no,
                              "grade": learner.grade.name if learner.grade else None,
                              "stream": learner.stream.name if learner.stream else None,
                              "pathway": learner.pathway, "upi": learner.upi},
                  "term": {"id": term.id, "name": term.name, "year": term.academic_year.year}}
    data["cbe"] = cbe_summary(db, learner.id, term.id)
    if exam:
        analysis = analyse_exam(db, exam)
        row = next((r for r in analysis["learners"] if r["learner_id"] == learner.id), None)
        subj_means = {s["code"]: s["mean"] for s in analysis["subjects"]}
        names = {s["code"]: s["name"] for s in analysis["subjects"]}
        if row:
            data["exam"] = {
                "name": exam.name, "mean": row["mean"], "mean_grade": row["mean_grade"], "total": row["total"],
                "mean_points": row["mean_points"], "rank": row["rank"], "out_of": row["out_of"],
                "stream_rank": row["stream_rank"], "stream_out_of": row["stream_out_of"],
                "deviation": row["deviation"],
                "subjects": [{"code": c, "subject": names.get(c, c), "score": v["score"], "grade": v["grade"],
                              "class_mean": subj_means.get(c)} for c, v in row["subjects"].items()],
            }
    att = db.execute(select(AttendanceRecord.status).where(
        AttendanceRecord.learner_id == learner.id, AttendanceRecord.day >= term.start_date,
        AttendanceRecord.day <= term.end_date)).scalars().all()
    data["attendance"] = {"days": len(att), "present": sum(1 for s in att if s in ("present", "late")),
                          "absent": sum(1 for s in att if s == "absent")}
    data["fee_balance_cents"] = balances.balance(db, learner.id)
    subjects_for_comment = data["cbe"] or [
        {"subject": s["subject"], "mean": s["score"], "max_points": 100} for s in data.get("exam", {}).get("subjects", [])]
    data["draft_comment"] = draft_comment(learner.full_name, subjects_for_comment)
    return data
