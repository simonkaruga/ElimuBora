import hashlib
import hmac
from datetime import date, timedelta

from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import AssistantSession, Exam, PlatformUser, QuizAttempt, StkRequest, User
from app.security import hash_password
from app.services import assistant, billing
from tests.conftest import School, unique_phone


def as_token(client, token) -> School:
    s = object.__new__(School)
    s.c, s.token, s.h = client, token, {"Authorization": f"Bearer {token}"}
    return s


def parent_session(client, phone) -> School:
    code = client.post("/api/auth/otp/request", json={"phone": phone}).json()["debug_code"]
    r = client.post("/api/auth/otp/verify", json={"phone": phone, "code": code})
    assert r.status_code == 200, r.text
    return as_token(client, r.json()["token"])


def learner_login(school, client, learner):
    acc = school.post("/api/lms/learner-accounts", {"learner_ids": [learner["id"]]})
    pin = acc["accounts"][0]["pin"]
    r = client.post("/api/auth/learner-login", json={"school_code": acc["school_code"],
                                                     "admission_no": learner["admission_no"], "pin": pin})
    assert r.status_code == 200, r.text
    return as_token(client, r.json()["token"]), acc["school_code"], pin


# ------------------------------------------------------------------ LMS

def test_learner_pin_login_and_lockout(school, client):
    l = school.learner("L100", first="Zawadi")
    me, code, pin = learner_login(school, client, l)
    assert me.get("/api/lms/my")["learner"]["first_name"] == "Zawadi"
    assert client.get("/api/finance/invoices", headers=me.h).status_code == 403  # a learner is not staff
    bad = {"school_code": code, "admission_no": "L100", "pin": "000000" if pin != "000000" else "111111"}
    for _ in range(5):
        assert client.post("/api/auth/learner-login", json=bad).status_code == 401
    good = {**bad, "pin": pin}
    assert client.post("/api/auth/learner-login", json=good).status_code == 423  # locked even with the right PIN
    pin2 = school.post("/api/lms/learner-accounts", {"learner_ids": [l["id"]]})["accounts"][0]["pin"]
    assert client.post("/api/auth/learner-login", json={**good, "pin": pin2}).status_code == 200


def _quiz(school, grade_id, **extra):
    return school.post("/api/lms/quizzes", {
        "grade_id": grade_id, "title": "Fractions check", "max_attempts": 2, **extra,
        "questions": [
            {"kind": "single", "prompt": "1/2 + 1/4 = ?", "options": ["3/4", "2/6", "1"], "answer": [0], "points": 2},
            {"kind": "multi", "prompt": "Which equal 1/2?", "options": ["2/4", "3/6", "2/3"], "answer": [0, 1]},
            {"kind": "truefalse", "prompt": "0.5 = 1/2", "options": ["True", "False"], "answer": [0]},
            {"kind": "short", "prompt": "3/4 as a decimal", "answer": ["0.75", ".75"]},
        ]})


def test_quiz_grading_attempts_and_results(school, client):
    l = school.learner("Q1", first="Baraka")
    other = school.learner("Q2", first="Imani")
    z = _quiz(school, school.grade()["id"])
    school.post(f"/api/lms/quizzes/{z['id']}/publish")
    me, _, _ = learner_login(school, client, l)
    quiz = next(q for q in me.get("/api/lms/my")["quizzes"] if q["id"] == z["id"])
    assert quiz["can_start"] and quiz["total_points"] == 5
    st = me.post(f"/api/lms/my/quizzes/{z['id']}/start")
    qs = st["quiz"]["questions"]
    assert all("answer" not in q for q in qs)  # answers never go to the learner before submitting
    ids = [str(q["id"]) for q in qs]
    res = me.post(f"/api/lms/my/attempts/{st['attempt_id']}/submit", {"answers": {
        ids[0]: [0], ids[1]: [1, 0], ids[2]: [1], ids[3]: [" 0.750 "]}})
    assert res["score"] == 4 and res["max_score"] == 5  # true/false wrong; "0.750" equals 0.75
    assert res["review"][2]["earned"] == 0
    me.post(f"/api/lms/my/attempts/{st['attempt_id']}/submit", {"answers": {}}, expect=409)
    st2 = me.post(f"/api/lms/my/quizzes/{z['id']}/start")
    me.post(f"/api/lms/my/attempts/{st2['attempt_id']}/submit", {"answers": {ids[1]: [0]}})  # partial multi = 0
    me.post(f"/api/lms/my/quizzes/{z['id']}/start", expect=409)  # 2 attempts used
    r = school.get(f"/api/lms/quizzes/{z['id']}/results")
    rows = {x["learner_id"]: x for x in r["roster"]}
    assert rows[l["id"]]["score"] == 4 and rows[l["id"]]["attempts"] == 2 and rows[other["id"]]["score"] is None
    assert r["taken"] == 1 and r["items"][2]["correct"] == 0
    r2 = client.put(f"/api/lms/quizzes/{z['id']}", headers=school.h,
                    json={"grade_id": school.grade()["id"], "title": "Changed", "questions": []})
    assert r2.status_code == 409  # cannot change a quiz once learners have sat it


def test_quiz_late_submission_only_counts_autosaved_answers(school, client):
    l = school.learner("Q3", first="Neema")
    z = _quiz(school, school.grade()["id"], time_limit_minutes=10)
    school.post(f"/api/lms/quizzes/{z['id']}/publish")
    me, _, _ = learner_login(school, client, l)
    st = me.post(f"/api/lms/my/quizzes/{z['id']}/start")
    ids = [str(q["id"]) for q in st["quiz"]["questions"]]
    assert st["deadline"]
    me.post(f"/api/lms/my/attempts/{st['attempt_id']}/submit", {"answers": {ids[0]: [0]}, "final": False})
    with SessionLocal() as db:  # the clock runs out
        a = db.get(QuizAttempt, st["attempt_id"])
        a.started_at = a.started_at - timedelta(minutes=30)
        db.commit()
    res = me.post(f"/api/lms/my/attempts/{st['attempt_id']}/submit",
                  {"answers": {ids[0]: [0], ids[2]: [0], ids[3]: ["0.75"]}})
    assert res["late"] is True and res["score"] == 2  # only the autosaved first answer counts


def test_homework_submit_mark_and_parent_view(school, client):
    phone = unique_phone()
    l = school.learner("H1", first="Tumaini", guardian_phone=phone)
    a = school.post("/api/lms/assignments", {"grade_id": school.grade()["id"], "title": "Read chapter 3",
                                             "due_on": (date.today() + timedelta(days=3)).isoformat(),
                                             "max_score": 20, "sms_parents": True})
    me, _, _ = learner_login(school, client, l)
    hw = next(h for h in me.get("/api/lms/my")["homework"] if h["id"] == a["id"])
    assert hw["status"] == "pending"
    me.post(f"/api/lms/my/assignments/{a['id']}/submit", {"answer": "The river floods in April."})
    roster = school.get(f"/api/lms/assignments/{a['id']}")
    assert any(r["learner_id"] == l["id"] and r["answer"] for r in roster["roster"])
    school.post(f"/api/lms/assignments/{a['id']}/mark", [{"learner_id": l["id"], "score": 17, "feedback": "Good"}])
    school.post(f"/api/lms/assignments/{a['id']}/mark", [{"learner_id": l["id"], "score": 25}], expect=422)
    me.post(f"/api/lms/my/assignments/{a['id']}/submit", {"answer": "edit"}, expect=409)
    parent = parent_session(client, phone)
    view = parent.get(f"/api/lms/child/{l['id']}")
    hw = next(h for h in view["homework"] if h["id"] == a["id"])
    assert hw["status"] == "marked" and hw["score"] == 17
    other = School(client).learner("H2")
    assert client.get(f"/api/lms/child/{other['id']}", headers=parent.h).status_code == 404


def test_lms_is_isolated_between_schools(school, client):
    a = school.post("/api/lms/assignments", {"grade_id": school.grade()["id"], "title": "Ours",
                                             "due_on": date.today().isoformat()})
    other = School(client)
    assert client.get(f"/api/lms/assignments/{a['id']}", headers=other.h).status_code == 404
    l2 = other.learner("ISO1")
    me, _, _ = learner_login(other, client, l2)
    assert all(h["title"] != "Ours" for h in me.get("/api/lms/my")["homework"])
    assert client.post(f"/api/lms/my/assignments/{a['id']}/submit", headers=me.h,
                       json={"answer": "x"}).status_code == 404


# ------------------------------------------------------------------ assistant

def _fees(school, phone, adm="A1", first="Wanjiru"):
    school.fee_structure()
    l = school.learner(adm, first=first, guardian_phone=phone)
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    return l


def test_assistant_balance_in_english_and_swahili(school, client):
    phone = unique_phone()
    _fees(school, phone)
    with SessionLocal() as db:
        out = assistant.reply(db, phone, "What is my balance?")
        assert out["intent"] == "balance" and "12,000" in out["reply"] and "Wanjiru" in out["reply"]
        out = assistant.reply(db, phone, "Habari, salio la karo ni ngapi?")
        assert out["intent"] == "balance" and "Salio" in out["reply"]
        assert db.scalar(select(AssistantSession).where(AssistantSession.phone.like("%" + phone[1:]))).lang == "sw"
        out = assistant.reply(db, phone, "menu")
        assert out["intent"] == "help"
        assert assistant.reply(db, "0799999999", "balance")["intent"] == "unknown_phone"
        db.commit()


def test_assistant_pay_sends_stk_and_picks_child(school, client):
    phone = unique_phone()
    _fees(school, phone, "P1", "Akinyi")
    school.learner("P2", first="Otieno", guardian_phone=phone)
    with SessionLocal() as db:
        out = assistant.reply(db, phone, "nataka kulipa elfu mbili")
        assert out["intent"] == "pick_child"  # two children: ask which
        out = assistant.reply(db, phone, "1")
        assert out["intent"] == "pay" and "2,000" in out["reply"]
        stk = db.scalars(select(StkRequest).order_by(StkRequest.id.desc())).first()
        assert stk.amount_cents == 200000
        assert assistant.reply(db, phone, "pay 5")["reply"].startswith(("The smallest", "Kiwango"))
        out = assistant.reply(db, phone, "balance for Otieno")
        assert "Otieno" in out["reply"]
        db.commit()
    assert assistant.parse_amount("pay 5k") == 500000
    assert assistant.parse_amount("2,500") == 250000


def test_assistant_simulator_and_stats(school, client):
    phone = unique_phone()
    _fees(school, phone, "S1", "Mumbi")
    out = school.post("/api/assistant/try", {"phone": phone, "text": "pay 1000"})
    assert out["intent"] == "pay"
    with SessionLocal() as db:  # the simulator never sends a real M-Pesa prompt
        assert db.scalar(select(StkRequest).where(StkRequest.phone.like("%" + phone[1:]))) is None
    other = School(client)
    r = client.post("/api/assistant/try", headers=other.h, json={"phone": phone, "text": "balance"})
    assert r.status_code == 404  # another school's parent
    stats = school.get("/api/assistant/stats")
    assert stats["by_intent"].get("pay") == 1


def test_whatsapp_webhook_verify_and_signature(school, client, monkeypatch):
    s = get_settings()
    r = client.get("/api/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token":
                                                    s.whatsapp_verify_token, "hub.challenge": "42"})
    assert r.status_code == 200 and r.text == "42"
    assert client.get("/api/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "no",
                                                       "hub.challenge": "1"}).status_code == 403
    phone = unique_phone()
    _fees(school, phone, "W1", "Kamau")
    body = (b'{"entry":[{"changes":[{"value":{"messages":[{"from":"254' + phone[1:].encode() +
            b'","type":"text","text":{"body":"balance"}}]}}]}]}')
    monkeypatch.setattr(s, "whatsapp_app_secret", "topsecret")
    assert client.post("/api/whatsapp/webhook", content=body,
                       headers={"content-type": "application/json"}).status_code == 403
    sig = "sha256=" + hmac.new(b"topsecret", body, hashlib.sha256).hexdigest()
    r = client.post("/api/whatsapp/webhook", content=body,
                    headers={"content-type": "application/json", "x-hub-signature-256": sig})
    assert r.status_code == 200 and r.json()["handled"] == 1
    r = client.post(f"/api/sms/inbound?token={s.inbound_sms_token}", data={"from": phone, "text": "risiti"})
    assert r.status_code == 200
    assert client.post("/api/sms/inbound?token=bad", data={"from": phone, "text": "x"}).status_code == 403
    log = school.get("/api/assistant/log")
    assert {x["channel"] for x in log} >= {"whatsapp", "sms"}


# ------------------------------------------------------------------ insights

def _exam(school, learners_scores, name):
    subjects = {s["code"]: s for s in school.get("/api/setup/subjects")}
    scheme = next(x for x in school.get("/api/setup/grading-schemes") if x["kind"] == "cbe")
    exam = school.post("/api/academics/exams", {"term_id": school.term()["id"], "grade_id": school.grade()["id"],
                                               "grading_scheme_id": scheme["id"], "name": name})
    for code in ("MAT", "ENG"):
        school.put(f"/api/academics/exams/{exam['id']}/marks", {"subject_id": subjects[code]["id"], "marks": [
            {"learner_id": l["id"], "score": sc[code]} for l, sc in learners_scores]})
    return exam


def test_ask_the_data_and_early_warnings(school, client):
    school.fee_structure()
    a = school.learner("E1", first="Achieng")
    b = school.learner("E2", first="Bahati")
    c = school.learner("E3", first="Chege")
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    first = _exam(school, [(a, {"MAT": 70, "ENG": 70}), (b, {"MAT": 80, "ENG": 75}), (c, {"MAT": 90, "ENG": 90})],
                  "Opener")
    with SessionLocal() as db:  # make the opener older than the mid-term
        e = db.get(Exam, first["id"])
        e.created_at = e.created_at - timedelta(days=30)
        db.commit()
    _exam(school, [(a, {"MAT": 30, "ENG": 35}), (b, {"MAT": 85, "ENG": 80}), (c, {"MAT": 95, "ENG": 30})], "Mid")
    stream = school.stream()
    for i in range(6):
        day = date.today() - timedelta(days=i + 1)
        school.post("/api/attendance", {"stream_id": stream["id"], "day": day.isoformat(), "notify_absent": False,
                                        "marks": [{"learner_id": a["id"], "status": "absent" if i < 3 else "present"},
                                                  {"learner_id": b["id"], "status": "present"},
                                                  {"learner_id": c["id"], "status": "present"}]})
    r = school.post("/api/insights/ask", {"question": "Grade 7 learners below 40% in maths"})
    assert [x["name"].split()[0] for x in r["learners"]] == ["Achieng"]
    assert "Mathematics" in " ".join(r["understood"]) or "MAT" in str(r["filters"])
    r = school.post("/api/insights/ask", {"question": "who owes over KES 5,000"})
    assert r["filters"]["balance_above_cents"] == 500000 and r["count"] == 3
    r = school.post("/api/insights/ask", {"question": "attendance below 90%"})
    assert [x["name"].split()[0] for x in r["learners"]] == ["Achieng"]
    r = school.post("/api/insights/ask", {"question": "wanafunzi wanaofeli english"})
    assert {x["name"].split()[0] for x in r["learners"]} == {"Achieng", "Chege"}
    assert client.post("/api/insights/ask", headers=school.h, json={"question": "hello there"}).status_code == 422
    w = school.get("/api/insights/early-warnings")
    names = {x["name"].split()[0]: x for x in w["learners"]}
    assert set(names) == {"Achieng", "Chege"}  # Bahati only owes fees: one signal is not a warning
    assert {r["kind"] for r in names["Chege"]["reasons"]} == {"falling", "fees"}
    assert {r["kind"] for r in names["Achieng"]["reasons"]} == {"attendance", "low_marks", "falling", "fees"}
    assert names["Achieng"]["level"] == "high"
    watch = school.get("/api/insights/early-warnings?min_signals=1")
    assert {x["name"].split()[0] for x in watch["learners"]} == {"Achieng", "Bahati", "Chege"}  # all owe fees
    t = school.get("/api/insights/trends")
    assert len(t["collections"]) == 12 and len(t["attendance"]) == 12 and t["exam_means"]


def test_branches_group_overview_and_onboarding(school, client):
    ob = school.get("/api/onboarding")
    assert not ob["complete"] and any(s["key"] == "mpesa" and s["done"] for s in ob["steps"])
    l = school.learner("B1")
    br = school.post("/api/branches", {"name": "Annex campus"})
    school.post("/api/branches", {"name": "annex campus"}, expect=409)
    assert school.post(f"/api/branches/{br['id']}/assign", {"learner_ids": [l["id"]]})["assigned"] == 1
    g = school.get("/api/group/overview")
    assert len(g["schools"]) == 1 and g["branches"][0]["learners"] == 1
    # the same director signs up a second school: the group view shows both
    r = client.post("/api/auth/signup", json={"school_name": "Second Campus Academy", "full_name": "Dir Ector",
                                              "phone": school.phone, "password": "password123"})
    assert r.status_code == 200, r.text
    g = school.get("/api/group/overview")
    assert len(g["schools"]) == 2
    other = School(client)
    assert client.post(f"/api/branches/{br['id']}/assign", headers=other.h,
                       json={"learner_ids": [l["id"]]}).status_code == 404


# ------------------------------------------------------------------ platform

def _platform_user(client, role, **extra) -> School:
    phone = unique_phone()
    with SessionLocal() as db:
        u = User(full_name=f"Platform {role}", phone="254" + phone[1:], password_hash=hash_password("password123"))
        db.add(u)
        db.flush()
        db.add(PlatformUser(user_id=u.id, role=role, **extra))
        db.commit()
    r = client.post("/api/platform/login", json={"identifier": phone, "password": "password123"})
    assert r.status_code == 200, r.text
    return as_token(client, r.json()["token"])


def test_agent_signup_invoice_and_commission(client):
    admin = _platform_user(client, "admin")
    agent = admin.post("/api/platform/agents", {"full_name": "Grace Agent", "phone": unique_phone(),
                                                "password": "password123", "commission_pct": 10})
    r = client.post("/api/platform/login", json={"identifier": agent["phone"], "password": "password123"})
    ag = as_token(client, r.json()["token"])
    ag.post("/api/platform/agent/leads", {"school_name": "Hillside Academy", "learners_estimate": 300})
    # self-serve signup with the agent's code
    phone = unique_phone()
    r = client.post("/api/auth/signup", json={"school_name": "Hillside Academy", "full_name": "Head Teacher",
                                              "phone": phone, "password": "password123",
                                              "agent_code": agent["agent_code"].lower()})
    assert r.status_code == 200, r.text
    s = as_token(client, r.json()["token"])
    bad = client.post("/api/auth/signup", json={"school_name": "Nope School", "full_name": "X Y", "phone":
                                                unique_phone(), "password": "password123", "agent_code": "ZZZ999"})
    assert bad.status_code == 422
    leads = ag.get("/api/platform/agent/leads")
    assert leads[0]["status"] == "signed"  # the lead converts by name
    # a school token cannot open the platform, nor a platform token a school
    assert client.get("/api/platform/overview", headers=s.h).status_code == 403
    assert client.get("/api/platform/overview", headers=ag.h).status_code == 403
    assert client.get("/api/finance/invoices", headers=admin.h).status_code == 403
    # bill the school: 3 learners on Core
    s.post("/api/setup/streams", {"grade_id": next(g for g in s.get("/api/setup/grades")
                                                   if g["name"] == "Grade 4")["id"], "name": "North"})
    g4 = next(g for g in s.get("/api/setup/grades") if g["name"] == "Grade 4")
    for i in range(3):
        s.post("/api/learners", {"admission_no": f"HS{i}", "first_name": "K", "last_name": f"L{i}",
                                 "grade_id": g4["id"], "stream_id": g4["streams"][0]["id"]})
    admin.post("/api/platform/invoices/generate")
    sub = s.get("/api/subscription")
    assert sub["invoices"] == [] and sub["billing"]["status"] == "trial"  # nothing is billed during the free trial
    school_id = next(x["id"] for x in admin.get("/api/platform/schools") if x["slug"] == sub["account"])
    admin.patch(f"/api/platform/schools/{school_id}", {"trial_ends_on": None})
    admin.post("/api/platform/invoices/generate")
    again = admin.post("/api/platform/invoices/generate")
    sub = s.get("/api/subscription")
    assert len(sub["invoices"]) == 1 and sub["invoices"][0]["amount_cents"] == 3 * billing.PLANS["core"]["rate_cents"]
    assert again["issued"] == 0  # one invoice per school per period
    paid = admin.post(f"/api/platform/invoices/{sub['invoices'][0]['id']}/paid", {"reference": "QWE123"})
    assert paid["commission_cents"] == round(3 * billing.PLANS["core"]["rate_cents"] * 0.10)
    admin.post(f"/api/platform/invoices/{sub['invoices'][0]['id']}/paid", {}, expect=409)
    mine = ag.get("/api/platform/agent/commissions")
    assert mine["due_cents"] == paid["commission_cents"]
    schools = ag.get("/api/platform/agent/schools")
    assert schools[0]["name"] == "Hillside Academy" and schools[0]["learners"] == 3
    assert "phone" not in schools[0]  # agents see a summary, not the school's records
    cid = mine["items"][0]["id"]
    admin.post(f"/api/platform/commissions/{cid}/paid")
    assert ag.get("/api/platform/agent/commissions")["paid_cents"] == paid["commission_cents"]
    ov = admin.get("/api/platform/overview")
    assert ov["paying_schools"] >= 1


def test_agent_assisted_signup_and_plan_rules(client):
    admin = _platform_user(client, "admin")
    agent = admin.post("/api/platform/agents", {"full_name": "Otis Field", "phone": unique_phone(),
                                                "password": "password123"})
    ag = as_token(client, client.post("/api/platform/login", json={"identifier": agent["phone"],
                                                                   "password": "password123"}).json()["token"])
    phone = unique_phone()
    made = ag.post("/api/platform/agent/signup", {"school_name": "Lakeview Primary", "full_name": "Mary Head",
                                                  "phone": phone, "password": "temporary123", "plan": "free"})
    assert made["plan"] == "free"
    r = client.post("/api/auth/login", json={"identifier": phone, "password": "temporary123"})
    s = as_token(client, r.json()["token"])
    s.post("/api/subscription/plan", {"plan": "complete"})
    assert s.get("/api/subscription")["plan"]["code"] == "complete"
    admin.patch(f"/api/platform/schools/{made['tenant_id']}", {"status": "suspended"})
    assert admin.post("/api/platform/invoices/generate")  # suspended schools are not billed
    assert s.get("/api/subscription")["invoices"] == []
    admin.post("/api/platform/agents", {"full_name": "Too Much", "phone": unique_phone(), "password": "password123",
                                        "commission_pct": 30}, expect=422)


def test_concurrent_quiz_starts_make_one_attempt(school, client):
    from concurrent.futures import ThreadPoolExecutor
    l = school.learner("C1", first="Pili")
    z = _quiz(school, school.grade()["id"])
    school.post(f"/api/lms/quizzes/{z['id']}/publish")
    me, _, _ = learner_login(school, client, l)
    with ThreadPoolExecutor(4) as ex:
        ids = list(ex.map(lambda _: client.post(f"/api/lms/my/quizzes/{z['id']}/start", headers=me.h)
                          .json()["attempt_id"], range(4)))
    assert len(set(ids)) == 1
