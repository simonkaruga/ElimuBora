"""Create a demo school with learners, fees, payments, marks and attendance.

    python -m app.seed_demo

Sign in as the bursar/director with phone 0700000001 and password demo1234,
or as a parent by OTP with phone 0722000001 (the code is shown on screen in debug mode).
"""
import random
import sys
from datetime import date, datetime, timedelta

from sqlalchemy import select

from . import migrate
from .config import get_settings
from .db import SessionLocal
from .models import (BellSchedule, Exam, Grade, GradingScheme, Guardian, Learner, LearnerGuardian, LessonBlock, Mark,
                     Membership, Stream, Subject, Tenant, Term, User, VoteHead, FeeStructure, FeeItem, AttendanceRecord, PendingBill)
from .security import hash_password
from .services import defaults, invoicing, payments

FIRST = ["Amani", "Baraka", "Chebet", "Daudi", "Eunice", "Faith", "Gitau", "Halima", "Imani", "Jabari", "Kendi",
         "Lilian", "Makena", "Njeri", "Otieno", "Pendo", "Rehema", "Sifa", "Tumaini", "Wanjiru", "Zawadi", "Kipchoge",
         "Achieng", "Mwende", "Nyambura", "Kamau", "Wafula", "Atieno", "Kiprono", "Muthoni"]
LAST = ["Otieno", "Kamau", "Wanjiku", "Mwangi", "Ochieng", "Kiprop", "Njoroge", "Mutua", "Wekesa", "Odhiambo",
        "Chege", "Kariuki", "Omondi", "Kosgei", "Nyaga", "Barasa"]


def run() -> None:
    migrate.upgrade()
    db = SessionLocal()
    existing = db.scalar(select(Tenant).where(Tenant.slug == "demo-academy"))
    if existing:
        from .models import StaffProfile
        from .models import LearnerAccount
        if db.scalar(select(StaffProfile.id).where(StaffProfile.tenant_id == existing.id)) is None:
            seed_phase3(db, existing)
            print("Added HR, payroll, accounting and operations data to the existing demo school.")
        if db.scalar(select(LearnerAccount.id).where(LearnerAccount.tenant_id == existing.id)) is None:
            seed_phase4(db, existing)
            print("Added LMS, assistant, branches and partner-portal data to the existing demo school.")
        else:
            print("Demo school already exists.")
        if db.scalar(select(BellSchedule.id).where(BellSchedule.tenant_id == existing.id)) is None:
            seed_phase7(db, existing)
            print("Added teachers, a timetable, the question bank and homework files to the demo school.")
        if db.scalar(select(LessonBlock.id).where(LessonBlock.tenant_id == existing.id)) is None:
            seed_phase8(db, existing)
            print("Added Grade 10 with option blocks, a cover list, a pocket-money top-up and bus check-ins.")
        print_logins()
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
    seed_phase3(db, t)
    seed_phase4(db, t)
    seed_phase7(db, t)
    seed_phase8(db, t)
    print(f"Demo school created with {len(learners)} learners.")
    print_logins()


def print_logins() -> None:
    print("Staff login: phone 0700000001 (director) / 0700000002 (bursar) / 0700000004 (teacher), password demo1234")
    print("Parent login: phone 0722000001 via OTP (code shown on screen in debug mode)")
    print(f"Learner login: school code demo-academy, admission no {DEMO_LEARNER_ADM or '(first Grade 7 learner)'}, "
          f"PIN {DEMO_PIN}")
    print("Partner portal (/platform): admin 0700000099, agent 0700000098, password demo1234")


DEMO_PIN = "123456"
DEMO_LEARNER_ADM: str | None = None


TEACHERS = ["Alice Njeri", "Brian Kiptoo", "Caroline Atieno", "Daniel Musyoka", "Esther Wanjiku", "Felix Ochieng",
            "Gladys Chebet", "Hassan Abdi", "Irene Mwende", "James Kamau", "Kezia Nyambura", "Lucas Barasa",
            "Mercy Akinyi", "Nicholas Koech", "Olive Muthoni", "Paul Wekesa", "Queenter Awuor", "Robert Maina",
            "Sarah Jepkosgei", "Titus Mutiso", "Umi Hussein", "Victor Otieno", "Winnie Wairimu", "Yusuf Noor",
            "Zipporah Moraa", "Anne Wangari", "Bernard Simiyu", "Cynthia Adhiambo"]


def seed_phase7(db, t: Tenant) -> None:
    """Teachers, the school day, rooms, what every class takes, a published timetable; bank questions and a quiz
    that draws from them; a worksheet on the open homework."""
    from fastapi import UploadFile
    import io

    from .deps import Ctx
    from .models import Assignment, Stream as StreamM
    from .routers import bank, lms, timetable
    from .services import timetable as tt

    def ctx_for(phone: str) -> Ctx:
        u = db.scalar(select(User).where(User.phone == phone))
        m = db.scalar(select(Membership).where(Membership.user_id == u.id, Membership.tenant_id == t.id))
        return Ctx(db=db, user=u, membership=m, tenant=t, background=True)  # run the generator here, not as a job

    head, teacher = ctx_for("254700000003"), ctx_for("254700000004")
    ids = [teacher.user.id]
    for i, name in enumerate(TEACHERS):
        u = User(full_name=name, phone=f"2547000001{i:02d}", password_hash=hash_password("demo1234"))
        db.add(u)
        db.flush()
        db.add(Membership(user_id=u.id, tenant_id=t.id, role="teacher"))
        ids.append(u.id)
    db.commit()

    # ---- timetable
    timetable.save_bells([timetable.BellIn(**b) for b in tt.PRESETS], head)
    rooms = {n: timetable.add_room(timetable.RoomIn(name=n), head)["id"] for n in ("Science laboratory", "Workshop")}
    subj = {s.code: s.id for s in db.scalars(select(Subject).where(Subject.tenant_id == t.id))}
    code = {v: k for k, v in subj.items()}
    load = dict.fromkeys(ids, 0)
    pool: dict = {("junior", "MAT"): [ids[0]]}  # John Mutua teaches junior mathematics
    spare = ids[1:]
    for g in db.scalars(select(Grade).where(Grade.tenant_id == t.id).order_by(Grade.order)):
        for st in db.scalars(select(StreamM).where(StreamM.grade_id == g.id).order_by(StreamM.name)):
            rows = timetable.usual_loads(st.id, head)
            one_teacher = g.level == "pre_primary" or g.name in ("Grade 1", "Grade 2", "Grade 3")
            for r in rows:
                c = code[r["subject_id"]]
                team = pool.setdefault(st.id if one_teacher else (g.level, c), [])
                who = next((i for i in team if load[i] + r["lessons"] <= 30), None)
                if who is None:
                    # a new teacher while there are some left, then whoever has the fewest lessons
                    who = spare.pop(0) if spare else min(load, key=load.get)
                    team.append(who)
                load[who] += r["lessons"]
                r["teacher_id"] = who
                if g.level == "junior" and c in ("ISC", "PTS"):
                    r["room_id"] = rooms["Science laboratory" if c == "ISC" else "Workshop"]
                    r["doubles"] = 1
            if rows:
                timetable.save_loads(st.id, [timetable.LoadIn(**r) for r in rows], head)
    made = timetable.generate(timetable.GenerateIn(name=f"Timetable {date.today().year}"), head)
    timetable.publish(made["id"], True, head)

    # ---- question bank, and a quiz where every learner gets a different paper
    g7 = db.scalar(select(Grade).where(Grade.tenant_id == t.id, Grade.name == "Grade 7"))
    rnd = random.Random(11)
    qs = []
    for i in range(24):
        level = ("easy", "medium", "hard")[i % 3]
        a, b = rnd.randint(2, 9 + 10 * (i % 3)), rnd.randint(2, 9 + 4 * (i % 3))
        if i % 2:
            topic, prompt, right = "Multiplication", f"What is {a} × {b}?", a * b
            wrong = [a * b + a, a * b - b, a + b]
        else:
            topic, prompt, right = "Integers", f"What is {a} − {a + b}?", -b
            wrong = [b, -b - 1, 2 * a + b]
        options = list(dict.fromkeys(str(x) for x in [right, *wrong]))
        qs.append(lms.QuestionIn(kind="single", prompt=prompt, options=options, answer=[0]))
        bank.add_question(bank.BankIn(**qs[-1].model_dump(), subject_id=subj["MAT"], grade_id=g7.id, topic=topic,
                                      difficulty=level), teacher)
    quiz = lms.create_quiz(lms.QuizIn(grade_id=g7.id, subject_id=subj["MAT"], title="Integers and multiplication",
                                      instructions="Ten questions, drawn at random for each learner.",
                                      time_limit_minutes=20, max_attempts=2, pick_count=10, shuffle_questions=True,
                                      shuffle_options=True, questions=qs), teacher)
    lms.publish_quiz(quiz["id"], True, False, teacher)

    # ---- a worksheet on the homework that is still open
    hw = db.scalar(select(Assignment).where(Assignment.tenant_id == t.id, Assignment.due_on >= date.today())
                   .order_by(Assignment.id.desc()))
    if hw:
        sheet = "Exercise 4B\n\n" + "\n".join(f"{i}. {q.prompt}" for i, q in enumerate(qs[:10], 1)) + "\n"
        lms.add_assignment_files(hw.id, [UploadFile(io.BytesIO(sheet.encode()), filename="Exercise 4B.txt")], teacher)
    db.commit()


def seed_phase8(db, t: Tenant) -> None:
    """Grade 10 with option blocks and a joint lesson, a teacher away with cover arranged, a pocket-money top-up and
    a few days of bus check-ins."""
    from .deps import Ctx
    from .models import LearnerRoute, Route, Stream as StreamM
    from .routers import bus, cover, timetable
    from .services import wallet
    from .services.defaults import SUBJECTS
    from .util import now

    u = db.scalar(select(User).where(User.phone == "254700000003"))
    m = db.scalar(select(Membership).where(Membership.user_id == u.id, Membership.tenant_id == t.id))
    head = Ctx(db=db, user=u, membership=m, tenant=t, background=True)
    rnd = random.Random(8)

    # ---- Grade 10: two classes, learners, subjects and teachers
    subj = {s.code: s.id for s in db.scalars(select(Subject).where(Subject.tenant_id == t.id))}
    for order, (code, name, levels) in enumerate(SUBJECTS):
        if "senior" in levels and code not in subj:
            x = Subject(tenant_id=t.id, code=code, name=name, levels=levels, order=order)
            db.add(x)
            db.flush()
            subj[code] = x.id
    g = db.scalar(select(Grade).where(Grade.tenant_id == t.id, Grade.name == "Grade 10"))
    if g is None:
        g = Grade(tenant_id=t.id, name="Grade 10", level="senior", order=11)
        db.add(g)
        db.flush()
    have = {x.name: x for x in db.scalars(select(StreamM).where(StreamM.grade_id == g.id))}
    streams = []
    for name in ("East", "West"):
        x = have.get(name) or StreamM(tenant_id=t.id, grade_id=g.id, name=name)
        db.add(x)
        db.flush()
        streams.append(x)
    for n in range(16):
        first, last = rnd.choice(FIRST), rnd.choice(LAST)
        l = Learner(tenant_id=t.id, admission_no=f"{2001 + n}", first_name=first, last_name=last, gender=rnd.choice("MF"),
                    grade_id=g.id, stream_id=streams[n % 2].id, dob=date(date.today().year - 15, 1 + n % 12, 3 + n),
                    pathway=("STEM", "Social Sciences")[n % 2], admitted_on=date.today() - timedelta(days=30))
        gd = Guardian(tenant_id=t.id, full_name=f"{rnd.choice(FIRST)} {last}", phone=f"2547221000{n:02d}",
                      relationship_to_learner="Guardian")
        db.add_all([l, gd])
        db.flush()
        db.add(LearnerGuardian(tenant_id=t.id, learner_id=l.id, guardian_id=gd.id, is_primary=True))
    who = []
    for i, name in enumerate(("Naomi Cherono", "Felix Ouma", "Ruth Wairimu", "Kevin Mwangi", "Salome Atieno")):
        x = User(full_name=name, phone=f"2547000002{i:02d}", password_hash=hash_password("demo1234"))
        db.add(x)
        db.flush()
        db.add(Membership(user_id=x.id, tenant_id=t.id, role="teacher"))
        who.append(x.id)
    db.commit()
    languages, numbers, science, humanities, applied = who

    # ---- what they take: four subjects as a class, games together, and one subject from each option block
    for st in streams:
        timetable.save_loads(st.id, [timetable.LoadIn(subject_id=subj[c], teacher_id=x, lessons=n) for c, x, n in (
            ("ENG", languages, 5), ("KIS", languages, 5), ("MAT", numbers, 5), ("CSL", numbers, 3))], head)
    both = [x.id for x in streams]
    timetable.add_block(timetable.BlockIn(name="Grade 10 games", stream_ids=both, lessons=3, options=[
        timetable.OptionIn(subject_id=subj["PHE"], teacher_id=numbers)]), head)
    for name, codes in (("Option block A", ("PHY", "HIS", "BST")), ("Option block B", ("CHE", "GEO", "CMP")),
                        ("Option block C", ("BIO", "CRE", "AGR"))):
        b = timetable.add_block(timetable.BlockIn(name=name, stream_ids=both, lessons=5, doubles=1, options=[
            timetable.OptionIn(subject_id=subj[c], teacher_id=x)
            for c, x in zip(codes, (science, humanities, applied))]), head)
        learners = timetable.block_learners(b["id"], head)
        timetable.save_choices(b["id"], timetable.ChoicesIn(choices={
            x["id"]: b["options"][(i + rnd.randint(0, 1)) % 3]["id"] for i, x in enumerate(learners[:-2])}), head)
    made = timetable.generate(timetable.GenerateIn(name=f"Timetable {date.today().year} with Grade 10"), head)
    timetable.publish(made["id"], True, head)

    # ---- a teacher away on the next school day, with cover arranged
    day = cover.today() + timedelta(days=1)
    while day.weekday() > 4:
        day += timedelta(days=1)
    john = db.scalar(select(User.id).where(User.phone == "254700000004"))
    cover.add_absence(cover.AbsenceIn(user_id=john, start_date=day, end_date=day, reason="SBA workshop"), head)
    cover.fill_cover(cover.DayIn(day=day), head)

    # ---- pocket money sent by M-Pesa
    l = db.scalar(select(Learner).where(Learner.tenant_id == t.id, Learner.admission_no == "1001"))
    if l:
        wallet.from_mpesa(db, l, 50000, "SHD4PM1001", note="M-Pesa top-up", notify=False)
        db.commit()

    # ---- the bus on the last three school days
    r = db.scalar(select(Route).where(Route.tenant_id == t.id, Route.is_active).order_by(Route.id))
    days = [d for d in (bus.today() - timedelta(days=i) for i in range(1, 7)) if d.weekday() < 5][:3] if r else []
    for d in days:
        for direction, hour in (("morning", 6), ("evening", 16)):
            riders = db.scalars(select(LearnerRoute.learner_id).where(
                LearnerRoute.route_id == r.id, LearnerRoute.direction.in_(("both", direction))).order_by(LearnerRoute.id))
            for i, lid in enumerate(riders):
                on = datetime(d.year, d.month, d.day, hour, 30 + i, tzinfo=bus.EAT)
                steps = [("missed", on)] if (i + d.day) % 9 == 0 else \
                    [("boarded", on), ("dropped", on + timedelta(minutes=40))]
                for event, at in steps:
                    bus.check(bus.CheckIn(route_id=r.id, direction=direction, day=d, learner_id=lid, event=event,
                                          at=min(at, now())), head)
            bus.finish(bus.FinishIn(route_id=r.id, direction=direction, day=d), head)


def seed_phase4(db, t: Tenant) -> None:
    """Learner logins, notes, homework and a quiz with attempts; assistant conversations; branches;
    ElimuBora's own admin and agent with a lead, an invoice and a commission."""
    global DEMO_LEARNER_ADM
    from .deps import Ctx
    from .models import AgentLead, AgentSchool, Branch, LearnerAccount, PlatformUser, Stream as StreamM
    from .routers import lms
    from .services import assistant, billing

    def ctx_for(phone: str) -> Ctx:
        u = db.scalar(select(User).where(User.phone == phone))
        m = db.scalar(select(Membership).where(Membership.user_id == u.id, Membership.tenant_id == t.id))
        return Ctx(db=db, user=u, membership=m, tenant=t)

    teacher = ctx_for("254700000004")
    today = date.today()
    g7 = db.scalar(select(Grade).where(Grade.tenant_id == t.id, Grade.name == "Grade 7"))
    stream = db.scalar(select(StreamM).where(StreamM.grade_id == g7.id).order_by(StreamM.id))
    subj = {s.code: s.id for s in db.scalars(select(Subject).where(Subject.tenant_id == t.id))}

    # ---- learner logins for one class; the first learner gets a known PIN for the demo
    lms.create_accounts(lms.AccountsIn(stream_id=stream.id), teacher)
    accts = db.scalars(select(LearnerAccount).where(LearnerAccount.tenant_id == t.id)
                       .order_by(LearnerAccount.learner_id)).all()
    first = db.get(Learner, accts[0].learner_id)
    accts[0].pin_hash = lms._pin_hash(first.id, DEMO_PIN)
    DEMO_LEARNER_ADM = first.admission_no
    db.commit()

    def learner_ctx(a: LearnerAccount) -> Ctx:
        u = db.get(User, a.user_id)
        m = db.scalar(select(Membership).where(Membership.user_id == u.id, Membership.role == "learner"))
        return Ctx(db=db, user=u, membership=m, tenant=t)

    # ---- notes and links
    lms.add_resource(lms.ResourceIn(grade_id=g7.id, subject_id=subj.get("MAT"), kind="note",
                                    title="Fractions: adding unlike denominators",
                                    body="Find a common denominator first.\n1/2 + 1/3 = 3/6 + 2/6 = 5/6.\n"
                                         "Always simplify your answer."), teacher)
    lms.add_resource(lms.ResourceIn(grade_id=g7.id, subject_id=subj.get("ISC"), kind="video",
                                    title="Separating mixtures (video)",
                                    url="https://www.youtube.com/results?search_query=separating+mixtures"), teacher)
    lms.add_resource(lms.ResourceIn(grade_id=g7.id, stream_id=stream.id, subject_id=subj.get("ENG"), kind="link",
                                    title="Class reading list",
                                    url="https://kicd.ac.ke/"), teacher)

    # ---- homework: one past (submitted and marked), one coming up
    past = lms.add_assignment(lms.AssignmentIn(grade_id=g7.id, subject_id=subj.get("ENG"),
                                               title="Composition: My best day", due_on=today - timedelta(days=3),
                                               max_score=20, instructions="About 250 words."), teacher)
    lms.add_assignment(lms.AssignmentIn(grade_id=g7.id, subject_id=subj.get("MAT"), title="Exercise 4B, Q1-10",
                                        due_on=today + timedelta(days=4), max_score=10,
                                        instructions="Show your working."), teacher)
    marks = []
    for i, a in enumerate(accts[:-1]):
        lc = learner_ctx(a)
        lms.submit_homework(past["id"], lms.SubmitIn(answer="My best day was the school sports day ..."), lc)
        if i % 3 != 2:
            marks.append(lms.MarkIn(learner_id=a.learner_id, score=10 + (i * 3) % 10,
                                    feedback="Good structure; watch your tenses."))
    lms.mark_assignment(past["id"], marks, teacher)

    # ---- a published quiz, sat by most of the class
    q = lms.create_quiz(lms.QuizIn(
        grade_id=g7.id, subject_id=subj.get("MAT"), title="Fractions quick check", time_limit_minutes=15,
        max_attempts=2, instructions="Five questions. You have 15 minutes.",
        questions=[
            lms.QuestionIn(kind="single", prompt="1/2 + 1/4 = ?", options=["3/4", "2/6", "1/8", "1"], answer=[0],
                           points=2, explanation="1/2 = 2/4, so 2/4 + 1/4 = 3/4."),
            lms.QuestionIn(kind="multi", prompt="Which are equal to 1/2?", options=["2/4", "3/6", "2/3", "5/10"],
                           answer=[0, 1, 3]),
            lms.QuestionIn(kind="truefalse", prompt="0.25 is the same as 1/4.", options=["True", "False"],
                           answer=[0]),
            lms.QuestionIn(kind="short", prompt="Write 3/4 as a decimal.", answer=["0.75"]),
            lms.QuestionIn(kind="single", prompt="Which is largest?", options=["2/3", "3/5", "5/8"], answer=[0]),
        ]), teacher)
    lms.publish_quiz(q["id"], True, False, teacher)
    for i, a in enumerate(accts[:-2]):
        lc = learner_ctx(a)
        st = lms.start_quiz(q["id"], lc)
        ids = [str(x["id"]) for x in st["quiz"]["questions"]]
        right = [[0], [0, 1, 3], [0], ["0.75"], [0]]
        wrong = [[1], [0, 2], [1], ["0.7"], [2]]
        ans = {ids[k]: (right[k] if (i + k) % 4 else wrong[k]) for k in range(5)}
        lms.submit_quiz(st["attempt_id"], lms.AnswersIn(answers=ans), lc)

    # ---- parent assistant conversations (simulated: no M-Pesa prompt goes out)
    for text in ("Hi", "balance", "matokeo ya mtihani", "homework", "pay 2000", "asante"):
        assistant.reply(db, "0722000001", text, "whatsapp", simulate=True)
    db.commit()

    # ---- branches
    main = db.scalar(select(Branch).where(Branch.tenant_id == t.id).order_by(Branch.id))  # made at signup
    if main is None:
        main = Branch(tenant_id=t.id, name="Main campus")
        db.add(main)
    annex = Branch(tenant_id=t.id, name="Gilgil annex")
    db.add(annex)
    db.flush()
    for l in db.scalars(select(Learner).where(Learner.tenant_id == t.id)):
        l.branch_id = annex.id if l.grade and l.grade.level == "pre_primary" else main.id
    t.plan = "complete"
    db.commit()

    # ---- ElimuBora's own people: an admin and an agent who brought this school in
    def platform_person(name: str, phone: str, role: str, **kw) -> PlatformUser:
        u = db.scalar(select(User).where(User.phone == "254" + phone[1:]))
        if u is None:
            u = User(full_name=name, phone="254" + phone[1:], password_hash=hash_password("demo1234"))
            db.add(u)
            db.flush()
        pu = db.scalar(select(PlatformUser).where(PlatformUser.user_id == u.id))
        if pu is None:
            pu = PlatformUser(user_id=u.id, role=role, **kw)
            db.add(pu)
            db.flush()
        return pu

    platform_person("ElimuBora Admin", "0700000099", "admin")
    agent = platform_person("Kevin Agent", "0700000098", "agent", agent_code="KEVI001", commission_pct=12.5,
                            county="Nakuru")
    if db.scalar(select(AgentSchool.id).where(AgentSchool.tenant_id == t.id)) is None:
        db.add(AgentSchool(agent_id=agent.id, tenant_id=t.id, signed_on=today - timedelta(days=60)))
    for name, contact, est, status in (("Mwangaza Junior School", "Mr. Kimani", 420, "demo"),
                                       ("Lake Road Academy", "Mrs. Auma", 260, "pilot"),
                                       ("St. Bakhita Primary", "Sr. Lucy", 610, "prospect"),
                                       ("Kijabe Hills School", "Mr. Rotich", 180, "lost")):
        db.add(AgentLead(agent_id=agent.id, school_name=name, contact_name=contact, learners_estimate=est,
                         status=status, county="Nakuru", phone=None,
                         notes="Uses paper receipts; bursar keen on M-Pesa matching." if status == "demo" else None))
    db.flush()
    t.trial_ends_on = None  # the demo school is a paying one
    inv = billing.issue_invoice(db, t, today - timedelta(days=20))
    if inv:
        db.flush()
        billing.record_payment(db, t.id, inv.amount_cents, "manual", reference="QK7XZ1PL2")
    db.commit()


def seed_phase3(db, t: Tenant) -> None:
    """Staff and payroll, suppliers and vouchers, transport, boarding, library, stores and pocket money.
    Goes through the same functions the API uses, so the ledger is posted exactly as in real use."""
    from .deps import Ctx
    from .models import BankStatementLine, Learner, LearnerOptionalItem, Loan
    from .routers import accounting as acc, hr, ops
    from .services import ledger

    def ctx_for(phone: str) -> Ctx:
        u = db.scalar(select(User).where(User.phone == phone))
        m = db.scalar(select(Membership).where(Membership.user_id == u.id, Membership.tenant_id == t.id))
        return Ctx(db=db, user=u, membership=m, tenant=t)

    bursar, head = ctx_for("254700000002"), ctx_for("254700000003")
    today = date.today()
    learners = db.scalars(select(Learner).where(Learner.tenant_id == t.id).order_by(Learner.id)).all()
    vh = {v.code: v.id for v in db.scalars(select(VoteHead).where(VoteHead.tenant_id == t.id))}

    # ---- HR and payroll
    people = [("Grace Wambui", "0700000001", "Director", 15000000, "A001234561G"),
              ("Peter Kariuki", "0700000002", "Bursar", 6500000, "A001234562P"),
              ("Mary Achieng", "0700000003", "Head teacher", 12000000, "A001234563M"),
              ("Esther Njeri", None, "Cook", 1800000, "A001234564E"),
              ("Samuel Kiptoo", None, "Night guard", 1600000, "A001234565S"),
              ("Joseph Omondi", None, "Driver", 2500000, "A001234566J"),
              ("Ruth Wairimu", None, "BOM teacher", 3500000, None)]
    ids = {}
    for i, (name, phone, title, pay, pin) in enumerate(people, start=1):
        s = hr.create_staff(hr.StaffIn(full_name=name, phone=phone, staff_no=f"S{i:03d}", job_title=title,
                                       employer="private", kra_pin=pin, basic_salary_cents=pay,
                                       nssf_no=f"NS{7000 + i}", id_number=f"2{i:07d}",
                                       pay_method="mpesa" if pay < 3000000 else "bank",
                                       mpesa_phone=f"07110000{i:02d}" if pay < 3000000 else None,
                                       bank_name=None if pay < 3000000 else "KCB", bank_account=None if pay < 3000000
                                       else f"11{i:08d}", contract_start=today - timedelta(days=700)), bursar)
        ids[name] = s["id"]
    hr.create_staff(hr.StaffIn(full_name="John Mutua", phone="0700000004", employer="tsc", job_title="Teacher",
                               tsc_no="TSC 551200", kra_pin="A001234567J"), bursar)
    hr.add_pay_item(ids["Joseph Omondi"], hr.PayItemIn(kind="earning", name="House allowance",
                                                        amount_cents=300000), bursar)
    hr.add_pay_item(ids["Ruth Wairimu"], hr.PayItemIn(kind="deduction", name="SACCO", amount_cents=200000), bursar)
    hr.update_staff(ids["Ruth Wairimu"], hr.StaffPatch(contract_type="contract",
                                                         contract_end=today + timedelta(days=40)), bursar)
    this_month = today.replace(day=1)
    last_month = (this_month - timedelta(days=1)).replace(day=1)
    run = hr.create_run(hr.RunIn(period=last_month), bursar)
    hr.approve_run(run["id"], head)
    hr.pay_run(run["id"], hr.PayIn(method="bank", paid_on=last_month + timedelta(days=27)), bursar)
    for kind in ("paye", "nssf", "shif", "ahl"):
        hr.remit(run["id"], hr.RemitIn(kind=kind, method="bank", paid_on=this_month + timedelta(days=5)
                                       if this_month + timedelta(days=5) <= today else today), bursar)
    hr.create_run(hr.RunIn(period=this_month), bursar)  # left as a draft for the head teacher to approve
    annual = next(lt for lt in hr.leave_types(bursar) if lt["name"] == "Annual")
    hr.request_leave(hr.LeaveIn(staff_id=ids["Esther Njeri"], leave_type_id=annual["id"],
                                start_date=today + timedelta(days=10), end_date=today + timedelta(days=14),
                                reason="Family function"), bursar)

    # ---- suppliers, orders, bills, vouchers, budget
    sup = {n: acc.add_supplier(acc.SupplierIn(name=n, phone=p), bursar)["id"]
           for n, p in (("Naivasha Wholesalers", "0722300400"), ("Rift Valley Printers", "0733222111"),
                        ("Total Energies Naivasha", "0711999888"))}
    sweep = max(ledger.balance_of(db, t.id, "1010") * 8 // 10 // 100000 * 100000, 5000000)
    acc.transfer(acc.TransferIn(from_account="1010", to_account="1020", amount_cents=sweep,
                                memo="Sweep M-Pesa collections to bank"), bursar)
    acc.transfer(acc.TransferIn(from_account="1020", to_account="1005", amount_cents=3000000,
                                memo="Petty cash float"), bursar)
    po = acc.create_po(acc.POIn(supplier_id=sup["Rift Valley Printers"], vote_head_id=vh["EXM"],
                                account_code="5130", lines=[acc.POLine(description="Exam papers printing", qty=132,
                                                                       unit_cents=12000)]), bursar)
    acc.approve_po(po["id"], head)
    printing = acc.add_bill(acc.BillIn(supplier_id=sup["Rift Valley Printers"], po_id=po["id"],
                                       description="Mid-term exam printing", account_code="5130",
                                       vote_head_id=vh["EXM"], amount_cents=po["total_cents"],
                                       supplier_ref="RVP-2291"), bursar)
    fuel = acc.add_bill(acc.BillIn(supplier_id=sup["Total Energies Naivasha"], description="Bus diesel",
                                   account_code="5140", vote_head_id=vh["TRN"], amount_cents=4200000,
                                   due_on=today - timedelta(days=2)), bursar)
    v1 = acc.create_voucher(acc.VoucherIn(bill_id=printing["id"], description="Exam printing",
                                          amount_cents=printing["amount_cents"], method="bank"), bursar)
    acc.approve_voucher(v1["id"], head)
    acc.pay_voucher(v1["id"], acc.PayVoucherIn(reference="EFT 30411"), bursar)
    v2 = acc.create_voucher(acc.VoucherIn(payee="Juma Fundi", description="Fix leaking roof, Grade 4 class",
                                          account_code="5120", vote_head_id=vh["RMI"], amount_cents=850000,
                                          method="petty_cash"), bursar)
    acc.approve_voucher(v2["id"], head)
    acc.pay_voucher(v2["id"], acc.PayVoucherIn(), bursar)
    acc.create_voucher(acc.VoucherIn(bill_id=fuel["id"], description="Diesel October", amount_cents=4200000,
                                     method="bank"), bursar)  # waiting for approval
    term = db.scalar(select(Term).where(Term.tenant_id == t.id, Term.is_current))
    acc.set_budget(acc.BudgetIn(term_id=term.id, lines=[
        {"vote_head_id": vh["EXM"], "amount_cents": 2000000}, {"vote_head_id": vh["RMI"], "amount_cents": 5000000},
        {"vote_head_id": vh["TRN"], "amount_cents": 3500000}, {"vote_head_id": vh["ACT"], "amount_cents": 4000000},
        {"vote_head_id": vh["LUN"], "amount_cents": 25000000}]), bursar)
    # a bank statement with the transfer in, the printer payment out, and a charge the books don't have yet
    for days, desc, amt in ((1, "TRF FROM MPESA PAYBILL 600999", sweep), (0, "EFT RIFT VALLEY PRINTERS", -1584000),
                            (0, "LEDGER FEE", -35000)):
        db.add(BankStatementLine(tenant_id=t.id, account_code="1020", txn_date=today - timedelta(days=days),
                                 description=desc, amount_cents=amt, batch="demo"))
    db.flush()
    acc.auto_match(bursar, "1020")
    db.commit()

    # ---- transport
    bus = ops.add_vehicle(ops.VehicleIn(reg_no="KDA 512Q", name="School bus 1", capacity=33,
                                        driver_name="Joseph Omondi", driver_phone="0711000006",
                                        insurance_expiry=today + timedelta(days=20)), bursar)
    routes = [ops.add_route(ops.RouteIn(name=n, vehicle_id=bus["id"] if i == 0 else None, term_fee_cents=fee,
                                        stops=[ops.StopIn(name=s, pickup_time=tm) for s, tm in stops]), bursar)
              for i, (n, fee, stops) in enumerate((
                  ("Kabati - Town", 600000, [("Kabati stage", "06:20"), ("Total petrol station", "06:35"),
                                             ("Naivasha bus park", "06:50")]),
                  ("Kongoni - Moi South Lake Rd", 750000, [("Kongoni", "06:00"), ("Karagita", "06:25")])))]
    trn = db.scalar(select(VoteHead).where(VoteHead.tenant_id == t.id, VoteHead.code == "TRN"))
    for i, l in enumerate(learners[:24]):
        r = routes[i % 2]
        had_transport = db.scalar(select(LearnerOptionalItem.id).where(LearnerOptionalItem.learner_id == l.id,
                                                                       LearnerOptionalItem.vote_head_id == trn.id))
        ops.assign_route(ops.AssignRouteIn(learner_id=l.id, route_id=r["id"],
                                           stop_id=r["stops"][i % len(r["stops"])]["id"]), bursar)
        if not had_transport:  # joined transport after this term's invoices went out
            invoicing.create_invoice(db, t.id, l.id, [(trn.id, f"Transport: {r['name']}", r["term_fee_cents"])],
                                     "adhoc", term_id=term.id, memo="Transport from mid-term")
    db.commit()

    # ---- boarding (upper primary and junior)
    dorms = {g: ops.add_dorm(ops.DormIn(name=n, gender=g, capacity=30, patron=p), bursar)["id"]
             for g, n, p in (("M", "Mt Kenya", "Mr Mutua"), ("F", "Elgon", "Mrs Achieng"))}
    for i, l in enumerate([x for x in learners if x.grade and x.grade.level == "junior"][:20]):
        ops.allocate_bed(ops.AllocateIn(learner_id=l.id, dormitory_id=dorms[l.gender], bed_no=f"{i + 1}A"), bursar)

    # ---- library
    books = [ops.add_book(ops.BookIn(title=ti, author=au, category=c, copies=n, isbn=isbn), bursar)["id"]
             for ti, au, c, n, isbn in (
                 ("Blossoms of the Savannah", "H. R. Ole Kulet", "Set book", 6, "9789966253"),
                 ("A Doll's House", "Henrik Ibsen", "Set book", 4, "9780486270"),
                 ("Top Scholar Mathematics Grade 7", "KLB", "Textbook", 20, "9789966447"),
                 ("Kiswahili Mufti Gredi 6", "Oxford", "Textbook", 15, "9780195738"),
                 ("The River and the Source", "Margaret Ogola", "Novel", 3, "9789966882"))]
    for i, l in enumerate(learners[30:40]):
        loan = ops.issue_book(ops.LoanIn(book_id=books[i % len(books)], learner_id=l.id, days=14), bursar)
        if i < 3:  # a few are overdue
            ln = db.get(Loan, loan["id"])
            ln.issued_on, ln.due_on = today - timedelta(days=25), today - timedelta(days=11 - i)
    db.commit()

    # ---- stores
    items = {}
    for name, unit, acct, reorder in (("Maize flour", "kg", "5100", 100), ("Beans", "kg", "5100", 50),
                                      ("Cooking oil", "litre", "5100", 20), ("Exercise books", "pcs", "5130", 200),
                                      ("Chalk", "box", "5130", 10)):
        items[name] = ops.add_item(ops.StockItemIn(name=name, unit=unit, expense_account=acct,
                                                   reorder_level=reorder), bursar)["id"]
    ops.receive(items["Maize flour"], ops.ReceiveIn(qty=900, total_cost_cents=6300000,
                                                    supplier_id=sup["Naivasha Wholesalers"], supplier_ref="NW-8812"),
                bursar)
    ops.receive(items["Beans"], ops.ReceiveIn(qty=300, total_cost_cents=4500000,
                                              supplier_id=sup["Naivasha Wholesalers"], supplier_ref="NW-8813"), bursar)
    ops.receive(items["Cooking oil"], ops.ReceiveIn(qty=40, total_cost_cents=1240000, paid_from="petty_cash"), bursar)
    ops.receive(items["Exercise books"], ops.ReceiveIn(qty=1000, total_cost_cents=3500000, paid_from="bank"), bursar)
    ops.receive(items["Chalk"], ops.ReceiveIn(qty=12, total_cost_cents=480000, paid_from="petty_cash"), bursar)
    for name, qty, to, code in (("Maize flour", 780, "Kitchen", "LUN"), ("Beans", 210, "Kitchen", "LUN"),
                                ("Cooking oil", 28, "Kitchen", "LUN"), ("Exercise books", 880, "Grade 7 East", "ACT"),
                                ("Chalk", 5, "Staffroom", None)):
        ops.issue(items[name], ops.IssueIn(qty=qty, issued_to=to, vote_head_id=vh.get(code)), bursar)

    # ---- pocket money
    for i, l in enumerate(learners[:15]):
        ops.wallet_txn(ops.WalletIn(learner_id=l.id, kind="deposit", amount_cents=rnd_amount(i)), bursar)
        if i % 2 == 0:
            ops.wallet_txn(ops.WalletIn(learner_id=l.id, kind="spend", amount_cents=15000 + 5000 * (i % 3),
                                        note="Tuck shop"), bursar)
    db.commit()


def rnd_amount(i: int) -> int:
    return [50000, 100000, 30000, 80000, 150000][i % 5]


def defaults_age(grade_name: str) -> int:
    from .services.kemis import expected_age
    return expected_age(grade_name) or 10


if __name__ == "__main__":
    if not get_settings().debug and "--even-though-live" not in sys.argv:
        sys.exit("This is not a debug installation: the demo school would add accounts, one of them an ElimuBora "
                 "admin, with a password that is written in the README. To do it anyway: --even-though-live")
    run()
