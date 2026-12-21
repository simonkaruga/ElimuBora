"""Everything a new school gets on signup, so it can bill and assess on day one."""
from datetime import date

from sqlalchemy.orm import Session

from ..models import (AcademicYear, Branch, Competency, GradeBand, Grade, GradingScheme, RubricLevel, RubricScheme,
                      Subject, Tenant, Term, VoteHead)
from . import ledger

GRADES = [("PP1", "pre_primary"), ("PP2", "pre_primary")] + \
    [(f"Grade {i}", "primary") for i in range(1, 7)] + \
    [(f"Grade {i}", "junior") for i in range(7, 10)] + \
    [(f"Grade {i}", "senior") for i in range(10, 13)] + \
    [("Form 4", "legacy")]

VOTE_HEADS = [  # code, name, priority, optional
    ("TUI", "Tuition", 10, False),
    ("ACT", "Activity", 20, False),
    ("EXM", "Assessment and exams", 30, False),
    ("RMI", "Repairs, maintenance and improvement", 40, False),
    ("LTT", "Local travel and transport", 50, False),
    ("ADM", "Administration", 60, False),
    ("EWC", "Electricity, water and conservancy", 70, False),
    ("PE", "Personal emoluments", 80, False),
    ("MED", "Medical and insurance", 90, False),
    ("BRD", "Boarding", 100, True),
    ("LUN", "Lunch", 110, True),
    ("TRN", "Transport", 120, True),
]

SUBJECTS = [  # code, name, levels
    ("ENG", "English", "primary,junior,senior,legacy"),
    ("KIS", "Kiswahili", "primary,junior,senior,legacy"),
    ("MAT", "Mathematics", "primary,junior,senior,legacy"),
    ("LIT", "Literacy", "pre_primary"),
    ("NUM", "Mathematical Activities", "pre_primary"),
    ("ENV", "Environmental Activities", "pre_primary"),
    ("CRA", "Creative Activities", "pre_primary"),
    ("SCT", "Science and Technology", "primary"),
    ("ISC", "Integrated Science", "junior"),
    ("SST", "Social Studies", "primary,junior"),
    ("AGN", "Agriculture and Nutrition", "primary,junior"),
    ("CAS", "Creative Arts and Sports", "primary,junior"),
    ("PTS", "Pre-Technical Studies", "junior"),
    ("CRE", "Christian Religious Education", "primary,junior,senior,legacy"),
    ("IND", "Indigenous Language Activities", "primary"),  # Grades 1-3 (the usual timetable gives it 2 a week)
    ("CSL", "Community Service Learning", "senior"),
    ("PHE", "Physical Education", "senior"),
    ("BIO", "Biology", "senior,legacy"),
    ("CHE", "Chemistry", "senior,legacy"),
    ("PHY", "Physics", "senior,legacy"),
    ("HIS", "History", "senior,legacy"),
    ("GEO", "Geography", "senior,legacy"),
    ("BST", "Business Studies", "senior,legacy"),
    ("CMP", "Computer Science", "senior,legacy"),
    ("AGR", "Agriculture", "senior,legacy"),
]

COMPETENCIES = ["Communication and collaboration", "Critical thinking and problem solving",
                "Imagination and creativity", "Citizenship", "Digital literacy", "Learning to learn",
                "Self-efficacy"]

RUBRIC_4 = [("EE", "Exceeding Expectation", 4, 75), ("ME", "Meeting Expectation", 3, 50),
            ("AE", "Approaching Expectation", 2, 25), ("BE", "Below Expectation", 1, 0)]
RUBRIC_8 = [("EE1", "Exceeding Expectation 1", 8, 90), ("EE2", "Exceeding Expectation 2", 7, 75),
            ("ME1", "Meeting Expectation 1", 6, 58), ("ME2", "Meeting Expectation 2", 5, 41),
            ("AE1", "Approaching Expectation 1", 4, 31), ("AE2", "Approaching Expectation 2", 3, 21),
            ("BE1", "Below Expectation 1", 2, 11), ("BE2", "Below Expectation 2", 1, 0)]
KCSE = [(80, "A", 12), (75, "A-", 11), (70, "B+", 10), (65, "B", 9), (60, "B-", 8), (55, "C+", 7), (50, "C", 6),
        (45, "C-", 5), (40, "D+", 4), (35, "D", 3), (30, "D-", 2), (0, "E", 1)]


def academic_calendar(year: int) -> list[tuple[int, date, date]]:
    return [(1, date(year, 1, 5), date(year, 4, 2)), (2, date(year, 4, 27), date(year, 7, 31)),
            (3, date(year, 8, 24), date(year, 10, 30))]


def seed_school(db: Session, tenant: Tenant, levels: list[str] | None = None) -> None:
    levels = levels or ["pre_primary", "primary", "junior"]
    t = tenant.id
    db.add(Branch(tenant_id=t, name="Main campus"))
    today = date.today()
    year = today.year + 1 if today.month >= 11 else today.year
    ay = AcademicYear(tenant_id=t, year=year, is_current=True)
    db.add(ay)
    db.flush()
    terms = academic_calendar(year)
    current = next((n for n, s, e in terms if s <= today <= e), 1)
    for n, s, e in terms:
        db.add(Term(tenant_id=t, academic_year_id=ay.id, number=n, name=f"Term {n}", start_date=s, end_date=e,
                    is_current=(n == current)))
    for order, (name, level) in enumerate(GRADES):
        if level in levels:
            g = Grade(tenant_id=t, name=name, level=level, order=order)
            db.add(g)
    for prio_code, name, prio, optional in VOTE_HEADS:
        db.add(VoteHead(tenant_id=t, code=prio_code, name=name, priority=prio, is_optional=optional))
    for order, (code, name, lv) in enumerate(SUBJECTS):
        if set(lv.split(",")) & set(levels):
            db.add(Subject(tenant_id=t, code=code, name=name, levels=lv, order=order))
    for c in COMPETENCIES:
        db.add(Competency(tenant_id=t, name=c))
    for name, levels_def in (("CBE 4-level rubric", RUBRIC_4), ("CBE 8-level rubric (KNEC)", RUBRIC_8)):
        rs = RubricScheme(tenant_id=t, name=name, version=1)
        for code, label, pts, pct in levels_def:
            rs.levels.append(RubricLevel(code=code, label=label, points=pts, min_percent=pct))
        db.add(rs)
    cbe = GradingScheme(tenant_id=t, name="CBE performance levels", kind="cbe")
    for code, label, pts, pct in RUBRIC_8:
        cbe.bands.append(GradeBand(min_score=pct, label=code, points=pts, remark=label))
    db.add(cbe)
    kcse = GradingScheme(tenant_id=t, name="KCSE (8-4-4)", kind="844")
    for mn, label, pts in KCSE:
        kcse.bands.append(GradeBand(min_score=mn, label=label, points=pts))
    db.add(kcse)
    db.flush()
    ledger.ensure_standard_accounts(db, t)
    tenant.settings = {
        "allocation": "oldest_first",
        "reminder_template": "Dear parent, {school} fee balance for {learner} ({adm}) is {balance}. "
                             "Pay via M-Pesa paybill {paybill}, account {adm}. Thank you.",
        "absence_template": "{school}: {learner} was marked absent today ({date}). Please contact the class teacher.",
    }
