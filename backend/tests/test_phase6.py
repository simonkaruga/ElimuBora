"""Phase 6: plans that switch features, trials, ElimuBora's invoices and M-Pesa payments, read-only when unpaid."""
from datetime import date, timedelta

from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import Message, PlatformInvoice, Tenant
from app.services import billing
from tests.conftest import School, unique_phone
from tests.test_phase4 import _platform_user

TODAY = date.today()


def tenant_id(s: School) -> int:
    return s.get("/api/auth/me")["school"]["id"]


def add_learners(s: School, n: int) -> list[dict]:
    g = next(g for g in s.get("/api/setup/grades") if g["name"] == "Grade 4")
    return [s.post("/api/learners", {"admission_no": f"P6{i}", "first_name": "Ann", "last_name": f"L{i}",
                                     "grade_id": g["id"], "guardians": []}) for i in range(n)]


def put(s: School, **cols) -> int:
    """Set tenant columns directly (end a trial, choose a plan)."""
    tid = tenant_id(s)
    with SessionLocal() as db:
        t = db.get(Tenant, tid)
        for k, v in cols.items():
            setattr(t, k, v)
        db.commit()
    return tid


def bill(tid: int, on: date = TODAY):
    with SessionLocal() as db:
        inv = billing.issue_invoice(db, db.get(Tenant, tid), on)
        db.commit()
        return inv.id if inv else None


def age(tid: int, days_overdue: int) -> None:
    with SessionLocal() as db:
        for i in db.scalars(select(PlatformInvoice).where(PlatformInvoice.tenant_id == tid)):
            i.due_on = TODAY - timedelta(days=days_overdue)
        db.commit()


def status(s: School, path: str, method="GET", **kw) -> int:
    return s.c.request(method, path, headers=s.h, **kw).status_code


def c2b(client, ref: str, amount: int, trans: str, shortcode: str | None = None):
    r = client.post(f"/api/mpesa/c2b/confirmation?token={get_settings().mpesa_callback_token}", json={
        "TransID": trans, "TransTime": "20260110120000", "TransAmount": str(amount), "MSISDN": "254711000111",
        "BusinessShortCode": shortcode or get_settings().platform_paybill, "BillRefNumber": ref, "FirstName": "PAT"})
    assert r.status_code == 200


def test_every_api_path_is_placed_in_a_plan_on_purpose():
    """A new router must be added here (every plan) or to billing.RULES, so nothing paid slips out for free."""
    in_every_plan = ("auth", "setup", "learners", "attendance", "academics", "messages", "parent", "dashboard",
                     "audit", "export", "onboarding", "jobs", "subscription", "platform", "health", "ussd", "sms",
                     "whatsapp", "mpesa", "paystack", "errors", "admissions", "senior", "welfare", "etims", "site", "public")
    loose = {p for p in app.openapi()["paths"]
             if billing.feature_for(p.replace("{learner_id}", "1").replace("{exam_id}", "1")) is None
             and p.split("/")[2] not in in_every_plan}
    assert loose == set()


def test_plans_switch_features_on_and_off(school):
    assert school.get("/api/auth/me")["billing"]["status"] == "trial"
    assert status(school, "/api/accounting/accounts") == 200  # the trial opens everything
    put(school, trial_ends_on=TODAY - timedelta(days=1), plan="free")
    for path in ("/api/finance/arrears", "/api/accounting/accounts", "/api/hr/staff", "/api/insights/trends",
                 "/api/ops/routes", "/api/branches", "/api/group", "/api/setup/fee-structures"):
        assert status(school, path) == 402, path
    for path in ("/api/learners", "/api/academics/exams", "/api/messages/notices", "/api/dashboard",
                 "/api/export/all.zip", "/api/subscription", "/api/setup/vote-heads", "/api/onboarding"):
        assert status(school, path) == 200, path
    put(school, plan="core")
    assert status(school, "/api/finance/arrears") == 200
    r = school.c.get("/api/hr/staff", headers=school.h)
    assert r.status_code == 402 and "Complete" in r.json()["detail"]


def test_free_plan_sends_codes_but_not_school_sms(school):
    from app.services import messaging
    tid = put(school, trial_ends_on=None, plan="free")
    with SessionLocal() as db:
        assert messaging.send(db, tid, "0712345678", "Absent today", kind="absence") is None
        assert messaging.send(db, tid, "0712345678", "Code 123", kind="otp") is not None
        db.get(Tenant, tid).plan = "core"
        assert messaging.send(db, tid, "0712345678", "Absent today", kind="absence") is not None


def test_unpaid_invoice_warns_then_locks_and_payment_unlocks(school, client):
    add_learners(school, 2)
    tid = put(school, trial_ends_on=None, plan="core")
    assert bill(tid) and bill(tid) is None
    assert school.get("/api/auth/me")["billing"]["status"] == "active"
    age(tid, get_settings().grace_days)
    b = school.get("/api/auth/me")["billing"]
    assert b["status"] == "past_due" and not b["read_only"] and b["locks_on"] == str(TODAY)
    notice = {"title": "Closing day", "body": "Friday"}
    school.post("/api/messages/notices", notice)
    age(tid, get_settings().grace_days + 1)
    assert school.get("/api/auth/me")["billing"]["read_only"]
    r = client.post("/api/messages/notices", json=notice, headers=school.h)
    assert r.status_code == 402 and "Read-only" in r.json()["detail"]
    assert status(school, "/api/learners") == 200 and status(school, "/api/export/all.zip") == 200
    # parents' money still lands at the school while it is locked
    c2b(client, "P60", 500, "LOCKPAY" + str(tid), shortcode=school.paybill)
    assert any(p["reference"] == "LOCKPAY" + str(tid) for p in _items(school.get("/api/finance/payments")))
    # pay ElimuBora by M-Pesa prompt: a cancelled prompt changes nothing, a paid one unlocks at once
    req = school.post("/api/subscription/pay", {"phone": school.phone})
    assert req["amount_cents"] == 2 * billing.PLANS["core"]["rate_cents"]
    url = f"/api/subscription/pay/{req['checkout_request_id']}"
    assert school.post(url + "/simulate?success=false")["status"] == "failed"
    assert school.get("/api/auth/me")["billing"]["read_only"]
    req = school.post("/api/subscription/pay", {"phone": school.phone})
    url = f"/api/subscription/pay/{req['checkout_request_id']}"
    assert school.post(url + "/simulate")["status"] == "success"
    assert school.get(url)["status"] == "success"
    school.post("/api/messages/notices", notice)
    sub = school.get("/api/subscription")
    assert sub["invoices"][0]["status"] == "paid" and sub["unpaid_cents"] == 0
    school.post("/api/subscription/pay", {"phone": school.phone}, expect=409)  # nothing owed


def _items(r):
    return r["items"] if isinstance(r, dict) else r


def test_paybill_payments_part_pay_credit_and_unmatched(client):
    s = School(client)
    admin = _platform_user(client, "admin")
    add_learners(s, 4)  # 4 x KES 100 = 400
    tid = put(s, trial_ends_on=None, plan="core")
    bill(tid)
    inv = s.get("/api/subscription")["invoices"][0]
    c2b(client, inv["number"].lower(), 300, f"PB{tid}A")
    c2b(client, inv["number"], 300, f"PB{tid}A")  # Safaricom repeats a callback: counted once
    i = s.get("/api/subscription")["invoices"][0]
    assert (i["status"], i["paid_cents"], i["left_cents"]) == ("unpaid", 30000, 10000)
    c2b(client, "no such school", 190, f"PB{tid}B")
    p = next(x for x in admin.get("/api/platform/payments?unmatched=true") if x["reference"] == f"PB{tid}B")
    admin.post(f"/api/platform/payments/{p['id']}/assign", {"tenant_id": tid})
    admin.post(f"/api/platform/payments/{p['id']}/assign", {"tenant_id": tid}, expect=409)
    sub = s.get("/api/subscription")
    assert sub["invoices"][0]["status"] == "paid" and sub["credit_cents"] == 9000
    # credit is spent on the next invoice as it is issued
    r = s.post("/api/subscription/plan", {"plan": "complete"})
    assert r["takes_effect"] == "now" and r["invoice"]["amount_cents"] == 4 * 8000
    assert r["invoice"]["left_cents"] == 4 * 8000 - 9000
    # voiding gives the money back as credit
    admin.post(f"/api/platform/invoices/{r['invoice']['id']}/void")
    assert s.get("/api/subscription")["credit_cents"] == 9000
    # another school sees none of it, and a used reference is refused
    other = School(client)
    assert other.get("/api/subscription")["payments"] == []
    admin.post("/api/platform/payments", {"tenant_id": tid, "amount_cents": 100, "reference": f"PB{tid}A"}, expect=409)


def test_downgrade_waits_for_next_term_and_upgrades_number_across_schools(client):
    a, b = School(client), School(client)
    for s in (a, b):
        add_learners(s, 1)
        bill(put(s, trial_ends_on=None, plan="core"))
    tid = tenant_id(a)
    # issued inside each school's own row-level-security scope: the numbers must still be unique
    na = a.post("/api/subscription/plan", {"plan": "complete"})["invoice"]["number"]
    nb = b.post("/api/subscription/plan", {"plan": "complete"})["invoice"]["number"]
    assert na != nb
    r = a.post("/api/subscription/plan", {"plan": "core"})
    assert r["takes_effect"] == "next_term"
    me = a.get("/api/auth/me")["billing"]
    assert me["plan"] == "complete" and me["pending_plan"] == "core" and "hr" in me["features"]
    with SessionLocal() as db:  # the next term starts
        for i in db.scalars(select(PlatformInvoice).where(PlatformInvoice.tenant_id == tid)):
            i.period = "2000-T1"
        db.commit()
    bill(tid)
    me = a.get("/api/auth/me")["billing"]
    assert me["plan"] == "core" and me["pending_plan"] is None and "hr" not in me["features"]
    assert a.get("/api/subscription")["invoices"][0]["rate_cents"] == billing.PLANS["core"]["rate_cents"]


def test_voided_term_is_waived_and_sweep_survives(school, client):
    admin = _platform_user(client, "admin")
    add_learners(school, 1)
    tid = put(school, trial_ends_on=None, plan="core")
    admin.post(f"/api/platform/invoices/{bill(tid)}/void")
    assert bill(tid) is None
    admin.post("/api/platform/invoices/generate")
    assert len(school.get("/api/subscription")["invoices"]) == 1


def test_sweep_reminds_once_per_stage(school):
    add_learners(school, 1)
    tid = put(school, trial_ends_on=TODAY + timedelta(days=3), plan="core")

    def sms() -> int:
        with SessionLocal() as db:
            billing.sweep(db)
            return db.scalar(select(func.count()).select_from(Message).where(
                Message.kind == "billing", Message.to_phone == "254" + school.phone[1:]))
    assert (sms(), sms()) == (1, 1)  # the trial is ending
    put(school, trial_ends_on=None)
    assert (sms(), sms()) == (2, 2)  # invoice issued
    age(tid, 1)
    assert (sms(), sms()) == (3, 3)  # overdue
    age(tid, 60)
    assert (sms(), sms()) == (4, 4)  # locked


def test_a_school_cannot_lift_its_own_suspension(school, client):
    admin = _platform_user(client, "admin")
    admin.patch(f"/api/platform/schools/{tenant_id(school)}", {"status": "suspended"})
    assert status(school, "/api/setup/school", "PATCH", json={"settings": {"platform_status": "active"}}) == 402
    admin.patch(f"/api/platform/schools/{tenant_id(school)}", {"status": "active"})
    school.patch("/api/setup/school", {"settings": {"platform_status": "churned", "require_mfa": True, "motto": "x",
                                                    "reminder_template": "Pay {balance}"}})
    with SessionLocal() as db:
        st = db.get(Tenant, tenant_id(school)).settings
    assert st["platform_status"] == "active" and "require_mfa" not in st and "motto" not in st
    assert st["reminder_template"] == "Pay {balance}"
    assert status(school, "/api/setup/school", "PATCH",
                  json={"mpesa_shortcode": get_settings().platform_paybill}) == 422


def test_only_the_right_roles_touch_billing(school, client):
    assert client.get("/api/platform/payments", headers=school.h).status_code == 403
    agent_like = _platform_user(client, "agent", agent_code="P6" + unique_phone()[-6:])
    assert client.get("/api/platform/payments", headers=agent_like.h).status_code == 403
