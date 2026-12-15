"""Create a demo school with learners, fees, payments, marks and attendance.

    python -m app.seed_demo

Sign in as the bursar/director with phone 0700000001 and password demo1234,
or as a parent by OTP with phone 0722000001 (the code is shown on screen in debug mode).
"""
import random
from datetime import date, timedelta

from sqlalchemy import select

from .db import Base, SessionLocal, engine
from .models import (Exam, Grade, GradingScheme, Guardian, Learner, LearnerGuardian, Mark, Membership, Stream,
                     Subject, Tenant, Term, User, VoteHead, FeeStructure, FeeItem, AttendanceRecord, PendingBill)
from .security import hash_password
from .services import defaults, invoicing, payments

FIRST = ["Amani", "Baraka", "Chebet", "Daudi", "Eunice", "Faith", "Gitau", "Halima", "Imani", "Jabari", "Kendi",
         "Lilian", "Makena", "Njeri", "Otieno", "Pendo", "Rehema", "Sifa", "Tumaini", "Wanjiru", "Zawadi", "Kipchoge",
         "Achieng", "Mwende", "Nyambura", "Kamau", "Wafula", "Atieno", "Kiprono", "Muthoni"]
LAST = ["Otieno", "Kamau", "Wanjiku", "Mwangi", "Ochieng", "Kiprop", "Njoroge", "Mutua", "Wekesa", "Odhiambo",
        "Chege", "Kariuki", "Omondi", "Kosgei", "Nyaga", "Barasa"]


def run() -> None:
    Base.metadata.create_all(engine)
    db = SessionLocal()
    if db.scalar(select(Tenant).where(Tenant.slug == "demo-academy")):
        print("Demo school already exists.")
        return
    rnd = random.Random(7)
    t = Tenant(name="Demo Academy Naivasha", slug="demo-academy", kind="private", county="Nakuru",
               mpesa_shortcode="600999", phone="254700000001", uic="DEMO001", address="P.O. Box 1, Naivasha")
    db.add(t)
    db.flush()
    defaults.seed_school(db, t, ["pre_primary", "primary", "junior"])
    db.flush()
    staff = [("Grace Wambui", "0700000001", "director"), ("Peter Kariuki", "0700000002", "bursar"),
             ("Mary Achieng", "0700000003", "principal"), ("John Mutua", "0700000004", "teacher")]
    for name, phone, role in staff:
        u = User(full_name=name, phone="254" + phone[1:], password_hash=hash_password("demo1234"))
        db.add(u)
        db.flush()
        db.add(Membership(user_id=u.id, tenant_id=t.id, role=role))
    term = db.scalar(select(Term).where(Term.tenant_id == t.id, Term.is_current))
    # Back-date the current term so there is history to look at.
    today = date.today()
    if term.start_date > today:
        term.start_date, term.end_date = today - timedelta(days=30), today + timedelta(days=60)
    vh = {v.code: v for v in db.scalars(select(VoteHead).where(VoteHead.tenant_id == t.id))}
    grades = db.scalars(select(Grade).where(Grade.tenant_id == t.id).order_by(Grade.order)).all()
    fees = {"pre_primary": 1800000, "primary": 2400000, "junior": 3200000}
    for g in grades:
        for sname in ("East", "West"):
            db.add(Stream(tenant_id=t.id, grade_id=g.id, name=sname))
        fs = FeeStructure(tenant_id=t.id, term_id=term.id, grade_id=g.id, name=f"{g.name} {term.name}")
        total = fees[g.level]
        for code, share in (("TUI", 0.7), ("ACT", 0.1), ("EXM", 0.05), ("RMI", 0.15)):
            fs.items.append(FeeItem(tenant_id=t.id, vote_head_id=vh[code].id, amount_cents=int(total * share)))
        fs.items.append(FeeItem(tenant_id=t.id, vote_head_id=vh["TRN"].id, amount_cents=600000))
        fs.items.append(FeeItem(tenant_id=t.id, vote_head_id=vh["LUN"].id, amount_cents=450000))
        db.add(fs)
    db.flush()
    n = 0
    learners = []
    for g in grades:
        for s in g.streams:
            for _ in range(6):
                n += 1
                first, last = rnd.choice(FIRST), rnd.choice(LAST)
                age = defaults_age(g.name)
                l = Learner(tenant_id=t.id, admission_no=f"{1000 + n}", first_name=first, last_name=last,
                            gender=rnd.choice("MF"), grade_id=g.id, stream_id=s.id,
                            dob=date(today.year - age, rnd.randint(1, 12), rnd.randint(1, 28)),
                            upi=None if n % 9 == 0 else f"K{rnd.randint(10000, 99999)}X",
                            birth_cert_no=str(rnd.randint(1000000, 9999999)), admitted_on=today - timedelta(days=400))
                db.add(l)
                db.flush()
                phone = f"25472200{n:04d}"
                gd = Guardian(tenant_id=t.id, full_name=f"{rnd.choice(FIRST)} {last}", phone=phone,
                              relationship_to_learner=rnd.choice(["Mother", "Father", "Guardian"]))
                db.add(gd)
                db.flush()
                db.add(LearnerGuardian(tenant_id=t.id, learner_id=l.id, guardian_id=gd.id, is_primary=True))
                learners.append(l)
    db.flush()
    for l in learners[: len(learners) // 3]:
        invoicing.create_invoice(db, t.id, l.id, [(None, "Balance brought forward", rnd.choice([150000, 300000,
                                                                                                 820000]))],
                                 "opening_balance", issued_on=today - timedelta(days=rnd.choice([40, 120, 400])))
    invoicing.generate_term_invoices(db, t.id, term.id)
    from datetime import datetime, timezone
    for i, l in enumerate(learners):
        if i % 4 == 3:
            continue
        for k in range(rnd.randint(1, 3)):
            when = datetime.now(timezone.utc) - timedelta(days=rnd.randint(0, 25), hours=rnd.randint(0, 10))
            payments.record(db, t.id, amount_cents=rnd.choice([500000, 1000000, 750000, 250000]), method="mpesa",
                            reference=f"SDEMO{i:03d}{k}", bill_ref=l.admission_no, payer_phone=f"25472200{i + 1:04d}",
                            payer_name=f"PARENT {l.last_name.upper()}", received_at=when, notify=False)
    for j, (ref, name, phone) in enumerate([("1O05", "MARY WANJIKU", "254722009999"),
                                            ("school fees", "JAMES OTIENO", "254722000003"),
                                            ("Grade 4", "ANN CHEGE", "254733111222")]):
        payments.record(db, t.id, amount_cents=500000, method="mpesa", reference=f"SUNM{j}", bill_ref=ref,
                        payer_name=name, payer_phone=phone, notify=False)
    # Attendance for the last 5 school days and an exam for Grade 7.
    for d in range(5):
        day = today - timedelta(days=d)
        if day.weekday() >= 5:
            continue
        for l in learners:
            db.add(AttendanceRecord(tenant_id=t.id, learner_id=l.id, stream_id=l.stream_id, day=day,
                                    status="absent" if rnd.random() < 0.06 else "present"))
    g7 = next(g for g in grades if g.name == "Grade 7")
    cbe = db.scalar(select(GradingScheme).where(GradingScheme.tenant_id == t.id, GradingScheme.kind == "cbe"))
    for ename in ("Opener exam", "Mid-term exam"):
        ex = Exam(tenant_id=t.id, term_id=term.id, grade_id=g7.id, grading_scheme_id=cbe.id, name=ename)
        db.add(ex)
        db.flush()
        subs = db.scalars(select(Subject).where(Subject.tenant_id == t.id, Subject.code.in_(
            ["ENG", "KIS", "MAT", "ISC", "SST", "PTS"]))).all()
        for l in [x for x in learners if x.grade_id == g7.id]:
            base = rnd.randint(35, 85)
            for s in subs:
                db.add(Mark(tenant_id=t.id, exam_id=ex.id, learner_id=l.id, subject_id=s.id,
                            score=max(0, min(100, base + rnd.randint(-15, 15)))))
    db.add(PendingBill(tenant_id=t.id, supplier="Naivasha Wholesalers", description="Food stores, October",
                       amount_cents=18500000, due_on=today + timedelta(days=10)))
    db.add(PendingBill(tenant_id=t.id, supplier="KPLC", description="Electricity", amount_cents=2400000,
                       due_on=today - timedelta(days=3)))
    db.commit()
    print(f"Demo school created with {len(learners)} learners.")
    print("Staff login: phone 0700000001 (director) / 0700000002 (bursar), password demo1234")
    print("Parent login: phone 0722000001 via OTP (code shown on screen in debug mode)")


def defaults_age(grade_name: str) -> int:
    from .services.kemis import expected_age
    return expected_age(grade_name) or 10


if __name__ == "__main__":
    run()
