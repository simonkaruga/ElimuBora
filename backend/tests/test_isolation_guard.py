"""One school never sees or changes another's data, and inside a school each person sees what their job needs:
the database guard on every table, the newest features probed from a second school, and each role probed."""
from datetime import datetime

from sqlalchemy import text

from app.db import SessionLocal
from app.services.mpesa import EAT
from tests.conftest import School
from tests.test_phase7 import staff
from tests.test_gate import record, serial, zk_line, zk_post

# Tables that carry tenant_id but are deliberately readable before a school is chosen (see migration 0002).
NOT_SCHOOL_SCOPED = {"memberships", "assistant_sessions", "agent_leads"}
# Tables with no tenant_id. Each is ElimuBora's own data, sign-in plumbing, or a child row reached only through
# a parent that is scoped and checked in the router. A new table must be added here on purpose, or carry tenant_id.
NO_TENANT_COLUMN = {
    "agent_payouts", "alembic_version", "auth_throttle", "backup_runs", "error_events", "grade_bands", "otp_codes",
    "payment_plan_instalments", "platform_allocations", "platform_users", "push_devices", "push_outbox",
    "quiz_questions", "route_stops", "rubric_levels", "system_status", "tenants", "user_mfa", "users",
}

JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 300


def test_every_school_table_is_locked_to_its_school_in_the_database():
    with SessionLocal() as db:
        rows = db.execute(text("""
            SELECT c.relname,
                   EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'tenant_id'
                           AND NOT a.attisdropped) AS scoped,
                   c.relrowsecurity, c.relforcerowsecurity,
                   EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname = 'public' AND p.tablename = c.relname
                           AND p.policyname = 'tenant_isolation') AS policy
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r'""")).all()
    unlocked = [r.relname for r in rows if r.scoped and r.relname not in NOT_SCHOOL_SCOPED
                and not (r.relrowsecurity and r.relforcerowsecurity and r.policy)]
    assert unlocked == [], f"school tables without row-level security: {unlocked}"
    unplaced = sorted(r.relname for r in rows if not r.scoped and r.relname not in NO_TENANT_COLUMN)
    assert unplaced == [], f"new tables with no tenant_id: add tenant_id, or list them here on purpose: {unplaced}"


def test_a_second_school_cannot_reach_the_firsts_photos_gate_or_bus(school, client):
    a, b = school, School(client)
    neema = a.learner("ISO-1", "Neema")
    lid = neema["id"]
    assert client.put(f"/api/learners/{lid}/photo", headers=a.h,
                      files={"file": ("p.jpg", JPEG, "image/jpeg")}).status_code == 200

    # passport photos: not readable, replaceable or removable from another school
    assert b.c.get(f"/api/learners/{lid}/photo", headers=b.h).status_code == 404
    assert b.c.put(f"/api/learners/{lid}/photo", headers=b.h,
                   files={"file": ("x.jpg", JPEG, "image/jpeg")}).status_code == 404
    assert b.c.delete(f"/api/learners/{lid}/photo", headers=b.h).status_code == 404
    assert client.get(f"/api/learners/{lid}/photo").status_code == 401  # and never without signing in
    assert all(x["id"] != lid for x in b.get("/api/learners?q=ISO-1")["items"])

    # the gate: B's guard typing A's admission number finds nobody, and A's scans stay out of B's log
    r = b.c.post("/api/gate/scan", json={"code": "ISO-1"}, headers=b.h)
    assert r.status_code == 404
    assert a.post("/api/gate/scan", {"code": "ISO-1"})["id"] == lid
    day = datetime.now(EAT).date().isoformat()
    assert b.get(f"/api/gate/log?day={day}")["scans"] == []

    # A's scanner and key: invisible to B, and B cannot change them or take a new key
    d = a.post("/api/gate/devices", {"name": "A reader", "kind": "reader"})
    assert b.get("/api/gate/devices") == []
    assert b.c.post(f"/api/gate/devices/{d['id']}/new-key", headers=b.h).status_code == 404
    assert b.c.delete(f"/api/gate/devices/{d['id']}", headers=b.h).status_code == 404
    assert b.c.put(f"/api/gate/devices/{d['id']}", json={"name": "mine", "kind": "reader"},
                   headers=b.h).status_code == 404

    # B's fingerprint scanner sending A's admission number does not mark A's learner
    b2 = b.learner("ISO-2", "Baraka")
    sn = serial()
    b.post("/api/gate/devices", {"name": "B gate", "kind": "zkteco", "serial_no": sn})
    with SessionLocal() as db:
        db.execute(text("DELETE FROM attendance_records WHERE learner_id = :l"), {"l": lid})
        db.commit()
    now = datetime.now(EAT).replace(second=0, microsecond=0)
    assert zk_post(client, sn, [zk_line("ISO-1", now), zk_line("ISO-2", now)]).text == "OK: 2"
    assert record(lid) is None and record(b2["id"]).status in ("present", "late")
    assert b.get(f"/api/gate/log?day={day}")["unknown"] == ["ISO-1"]

    # bus stops: B cannot place a pin on A's route
    v = a.post("/api/ops/vehicles", {"reg_no": "KDA 909Z", "capacity": 10})
    route = a.post("/api/ops/routes", {"name": "Town", "vehicle_id": v["id"], "term_fee_cents": 0,
                                       "stops": [{"name": "Market", "pickup_time": "06:30"}]})
    stop = route["stops"][0]["id"]
    assert b.c.put(f"/api/ops/routes/{route['id']}/stops/{stop}/location", json={"lat": -0.7, "lng": 36.4},
                   headers=b.h).status_code == 404

    # cover photo: each school changes only its own
    assert client.put("/api/site/cover", headers=a.h,
                      files={"file": ("c.jpg", JPEG, "image/jpeg")}).status_code == 200
    b.c.delete("/api/site/cover", headers=b.h)
    assert a.get("/api/auth/me")["school"]["cover"] and b.get("/api/auth/me")["school"]["cover"] is None


def test_each_role_sees_only_what_its_job_needs(school, client):
    l = school.learner("PRIV-1", "Akinyi", medical_notes="Asthmatic: inhaler in the bag")
    school.post("/api/welfare/conduct", {"learner_id": l["id"], "category": "Fighting", "severity": "major",
                                         "description": "Fought at break"})
    school.post("/api/welfare/clinic", {"learner_id": l["id"], "complaint": "Cough", "notify": False})
    _, teacher, _ = staff(school, client, "Tr Priv", "teacher")
    _, bursar, _ = staff(school, client, "Bursar Priv", "bursar")
    guard_uid, guard, _ = staff(school, client, "Guard Priv", "staff")
    nurse_uid, nurse, _ = staff(school, client, "Nurse Priv", "staff")
    office_uid, office, _ = staff(school, client, "Office Priv", "staff")
    members = {s["user_id"]: s for s in school.get("/api/setup/staff")}
    for uid, duty in ((nurse_uid, "nurse"), (office_uid, "office")):
        school.put(f"/api/setup/staff/{members[uid]['membership_id']}/duties", {"duties": [duty]})
    code = lambda who, path: who.c.get(path, headers=who.h).status_code  # noqa: E731

    # sick bay: leaders and the nurse only
    assert code(school, "/api/welfare/clinic") == 200 and code(nurse, "/api/welfare/clinic") == 200
    for who in (teacher, bursar, guard, office):
        assert code(who, "/api/welfare/clinic") == 403
    assert guard.c.post("/api/welfare/clinic", json={"learner_id": l["id"], "complaint": "x" * 3},
                        headers=guard.h).status_code == 403

    # discipline: leaders and teachers, not the bursar or the gate
    assert code(teacher, "/api/welfare/conduct") == 200
    for who in (bursar, guard, nurse):
        assert code(who, "/api/welfare/conduct") == 403 and code(who, "/api/welfare/conduct/summary") == 403

    # the learner register export (birth certificates, UPIs, parents): leaders and the office only
    assert code(office, "/api/compliance/kemis/export.csv") == 200
    for who in (teacher, bursar, guard, nurse):
        assert code(who, "/api/compliance/kemis/export.csv") == 403 and code(who, "/api/compliance/kemis/report") == 403

    # medical notes on the learner record: teachers and the nurse, not the bursar or the gate
    notes = lambda who: who.get(f"/api/learners/{l['id']}")["medical_notes"]  # noqa: E731
    assert notes(teacher) == notes(nurse) == "Asthmatic: inhaler in the bag"
    assert notes(bursar) is None and notes(guard) is None
    assert all(x["medical_notes"] is None for x in guard.get("/api/learners?q=PRIV-1")["items"])
    # ...and saving the form without seeing them does not wipe them
    full = school.get(f"/api/learners/{l['id']}")
    body = {k: full[k] for k in ("admission_no", "first_name", "last_name", "grade_id", "stream_id", "gender",
                                 "date_of_birth", "upi", "is_boarder") if k in full}
    r = bursar.c.patch(f"/api/learners/{l['id']}", json={**body, "medical_notes": None}, headers=bursar.h)
    assert r.status_code == 200, r.text
    assert notes(teacher) == "Asthmatic: inhaler in the bag"

    # salaries and ID numbers: finance only; a teacher sees names and jobs
    school.post("/api/hr/staff", {"full_name": "Paid Person", "staff_no": "PP-1", "basic_salary_cents": 5_000_000,
                                  "id_number": "12345678"})
    seen = {s["full_name"]: s for s in teacher.get("/api/hr/staff")}["Paid Person"]
    assert "basic_salary_cents" not in seen and "id_number" not in seen
    assert {s["full_name"]: s for s in bursar.get("/api/hr/staff")}["Paid Person"]["basic_salary_cents"] == 5_000_000

    # duties: only for staff logins, only known ones, set only by the head
    tm = next(s for s in school.get("/api/setup/staff") if s["full_name"] == "Tr Priv")["membership_id"]
    assert school.c.put(f"/api/setup/staff/{tm}/duties", json={"duties": ["nurse"]}, headers=school.h).status_code == 422
    gm = members[guard_uid]["membership_id"]
    assert school.c.put(f"/api/setup/staff/{gm}/duties", json={"duties": ["god"]}, headers=school.h).status_code == 422
    assert guard.c.put(f"/api/setup/staff/{gm}/duties", json={"duties": ["nurse"]}, headers=guard.h).status_code == 403
    assert nurse.get("/api/auth/me")["active"]["duties"] == ["nurse"]


def test_marks_reports_and_the_schools_money_stay_with_those_who_need_them(school, client):
    _, teacher, _ = staff(school, client, "Tr Marks", "teacher")
    _, bursar, _ = staff(school, client, "Bursar Marks", "bursar")
    _, guard, _ = staff(school, client, "Guard Marks", "staff")
    office_uid, office, _ = staff(school, client, "Office Marks", "staff")
    m = next(s for s in school.get("/api/setup/staff") if s["user_id"] == office_uid)["membership_id"]
    school.put(f"/api/setup/staff/{m}/duties", {"duties": ["office"]})
    term = school.term()["id"]
    code = lambda who, path: who.c.get(path, headers=who.h).status_code  # noqa: E731
    ask = lambda who: who.c.post("/api/insights/query", json={}, headers=who.h).status_code  # noqa: E731

    results = ["/api/academics/exams/1/sheet?subject_id=1", "/api/academics/exams/1/analysis",
               "/api/academics/tasks/1/sheet", "/api/lms/quizzes/1/results", "/api/lms/assignments/1",
               "/api/insights/early-warnings", "/api/insights/trends"]
    for path in results:  # a gate guard and the office never reach a child's marks (403 before any lookup)
        assert code(guard, path) == 403 and code(office, path) == 403, path
    for path in results[:5]:  # nor does the bursar
        assert code(bursar, path) == 403, path
    assert ask(guard) == 403 and ask(office) == 403
    assert ask(teacher) == 200 and ask(bursar) == 200  # the bursar asks "who owes over KES 10,000"
    cards = f"/api/academics/report-cards?term_id={term}"
    assert code(guard, cards) == 403 and code(bursar, cards) == 403
    assert code(office, cards) == 200 and code(teacher, cards) == 200  # the office prints them

    # the dashboard: the school's money for leaders and the bursar only
    for who in (teacher, guard, office):
        d = who.get("/api/dashboard")
        assert d["money"] is False and "collected_term_cents" not in d and "owing_by_grade" not in d
        assert "capitation" not in d and "sms_spend_term_cents" not in d
    for who in (school, bursar):
        d = who.get("/api/dashboard")
        assert d["money"] is True and "collected_term_cents" in d and "owing_by_grade" in d
