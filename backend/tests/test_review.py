"""Faults found in a review of the whole system, each pinned here so it stays fixed."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from sqlalchemy import func, select, text

from app.config import get_settings
from app.db import SessionLocal
from app.models import Account, ErrorEvent, JournalEntry, Message, Payment, Tenant, VoteHead
from app.routers.insights import NUM, _num
from app.services import jobs, ledger, messaging
from tests.conftest import School, confirm_phone, unique_phone
from tests.test_phase5 import as_token
from tests.test_phase7 import staff


def signup(client, phone, password, name="Fake Academy"):
    return client.post("/api/auth/signup", json={"school_name": name, "full_name": "Some One", "phone": phone,
                                                 "password": password})


def login(client, phone, password):
    return client.post("/api/auth/login", json={"identifier": phone, "password": password})


def tenant_id(s: School) -> int:
    return s.get("/api/auth/me")["school"]["id"]


def both(fn, n=2):
    """Run the same request n times at the same moment; return the status codes."""
    with ThreadPoolExecutor(n) as ex:
        return sorted(r.status_code for r in ex.map(lambda _: fn(), range(n)))


# ------------------------------------------------------------------ taking over an account

@pytest.mark.parametrize("signed_in_before", [True, False])
def test_signing_up_with_a_parents_phone_does_not_open_their_account(school, client, signed_in_before):
    phone = unique_phone()
    school.learner("TK1", guardian_phone=phone)
    otp = lambda: client.post("/api/auth/otp/verify", json={  # noqa: E731
        "phone": phone, "code": client.post("/api/auth/otp/request", json={"phone": phone}).json()["debug_code"]})
    if signed_in_before:
        assert otp().status_code == 200
    thief = signup(client, phone, "thief-password").json()
    otp()  # the parent signs in, which links them to the school
    again = login(client, phone, "thief-password").json()
    for s in (thief, again):
        assert [m["role"] for m in s["memberships"]] == ["director"]
        t = as_token(client, s["token"])
        assert [m["role"] for m in t.get("/api/auth/me")["memberships"]] == ["director"]
        with SessionLocal() as db:
            mid = db.scalar(text("SELECT m.id FROM memberships m JOIN users u ON u.id = m.user_id "
                                 "WHERE u.phone = :p AND m.role = 'parent'"), {"p": "254" + phone[1:]})
        assert client.post(f"/api/auth/use/{mid}", headers=t.h).status_code == 403
        t.post("/api/auth/mfa/setup", {"password": "thief-password"}, expect=409)  # nor lock the owner out
    # the owner of the phone takes the account back with an SMS code, and then it opens everything
    code = client.post("/api/auth/password/reset/request", json={"phone": phone}).json()["debug_code"]
    client.post("/api/auth/password/reset", json={"phone": phone, "code": code, "new_password": "my-own-password"})
    assert client.get("/api/auth/me", headers=t.h).status_code == 401
    assert {m["role"] for m in login(client, phone, "my-own-password").json()["memberships"]} == {"director", "parent"}


def test_a_password_set_by_one_school_does_not_open_another(school, client):
    phone, fake = unique_phone(), School(client)
    fake.post("/api/setup/staff", {"full_name": "Tr Real", "phone": phone, "role": "teacher", "password": "set-by-fake"})
    r = school.post("/api/setup/staff", {"full_name": "Tr Real", "phone": phone, "role": "bursar",
                                         "password": "set-by-real"})
    assert r["own_password"] is True
    s = login(client, phone, "set-by-fake").json()
    assert [m["role"] for m in s["memberships"]] == ["teacher"]
    t = as_token(client, s["token"])
    t.post("/api/auth/phone/confirm", {"code": "000000"}, expect=400)
    confirm_phone(t)
    assert {m["role"] for m in t.get("/api/auth/me")["memberships"]} == {"teacher", "bursar"}


def test_signup_cannot_be_used_to_guess_a_password(school, client):
    for _ in range(10):
        assert signup(client, school.phone, "wrong-guess").status_code == 409
    assert signup(client, school.phone, "password123").status_code == 429


def test_gateway_callbacks_need_the_secret(school, client):
    phone = unique_phone()
    school.learner("US1", guardian_phone=phone)
    body = {"phoneNumber": phone, "text": "1"}
    assert client.post("/api/ussd", data=body).status_code == 403
    assert client.post("/api/ussd?token=nope", data=body).status_code == 403
    assert client.post("/api/messages/delivery-report", data={"status": "Success"}).status_code == 403
    with SessionLocal() as db:
        db.add(Message(tenant_id=tenant_id(school), to_phone="254700000000", body="x", status="failed"))
        db.commit()
    ok = client.post(f"/api/messages/delivery-report?token={get_settings().inbound_sms_token}", data={"status": "Success"})
    assert ok.status_code == 200
    assert school.get("/api/messages?status=delivered")["total"] == 0  # no id: matches nothing


def test_a_principal_cannot_reopen_the_books_through_the_school_profile(school, client):
    _, principal, _ = staff(school, client, "Pat Principal", "principal")
    with SessionLocal() as db:
        db.get(Tenant, tenant_id(school)).settings = {"books_closed_through": "2026-01-31"}
        db.commit()
    principal.patch("/api/setup/school", {"settings": {"books_closed_through": None, "allow_self_approval": True}})
    assert school.get("/api/setup/school")["settings"] == {"books_closed_through": "2026-01-31"}
    r = client.patch("/api/setup/school", headers=school.h, json={"settings": {"library_max_loans": "many"}})
    assert r.status_code == 422


# ------------------------------------------------------------------ money posted twice, or half posted

def test_a_double_click_pays_the_payroll_once(school, client):
    school.patch("/api/setup/school", {})
    with SessionLocal() as db:
        db.get(Tenant, tenant_id(school)).settings = {"allow_self_approval": True}
        db.commit()
    school.post("/api/hr/staff", {"full_name": "Paid Person", "employer": "bom", "basic_salary_cents": 5000000})
    run = school.post("/api/hr/payroll/runs", {"period": "2026-11-01"})
    assert both(lambda: client.post(f"/api/hr/payroll/runs/{run['id']}/approve", headers=school.h)) == [200, 409]
    pay = lambda: client.post(f"/api/hr/payroll/runs/{run['id']}/pay", headers=school.h, json={"method": "bank"})  # noqa: E731
    assert both(pay) == [200, 409]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.tenant_id == tenant_id(school), JournalEntry.source_type == "payroll_pay")) == 1


def test_two_people_generating_invoices_bill_once(school, client):
    school.fee_structure()
    for i in range(4):
        school.learner(f"GI{i}")
    body = {"term_id": school.term()["id"]}
    assert both(lambda: client.post("/api/finance/invoices/generate", headers=school.h, json=body), 3) == [200] * 3
    assert school.get("/api/finance/invoices")["total"] == 4


def test_a_bad_statement_row_leaves_nothing_behind(school):
    l = school.learner("ST1")
    with SessionLocal() as db:
        db.get(Tenant, tenant_id(school)).settings = {"books_closed_through": "2026-06-30"}
        db.commit()
    long = "NARRATION " * 20
    csv_text = (f"Reference,Date,Details,Credit\nBK1,2026-05-02,ST1,5000\nBK2,2026-12-02,{long},700\n"
                "BK3,2026-12-03,ST1,900\n")
    r = school.post("/api/finance/statements/import", data={"method": "bank", "dry_run": "false"},
                    files={"file": ("s.csv", csv_text, "text/csv")})
    assert r["new"] == 2 and len(r["errors"]) == 1 and "closed" in r["errors"][0]["error"]
    with SessionLocal() as db:
        rows = db.scalars(select(Payment).where(Payment.tenant_id == tenant_id(school))).all()
        assert {p.reference for p in rows} == {"BK2", "BK3"}
        for p in rows:
            assert db.scalar(select(func.count()).select_from(JournalEntry).where(
                JournalEntry.source_type == "payment", JournalEntry.source_id == p.id)) == 1
    assert school.get(f"/api/learners/{l['id']}/statement")["balance_cents"] == -90000


def test_a_voided_payment_can_be_recorded_again_but_never_comes_back_by_itself(school, client):
    a, b = school.learner("VD1"), school.learner("VD2")
    pay = {"learner_id": a["id"], "amount_cents": 500000, "method": "mpesa", "reference": "VOIDED1"}
    p = school.post("/api/finance/payments", pay)
    school.post("/api/finance/payments", {**pay, "learner_id": b["id"]}, expect=409)
    school.post(f"/api/finance/payments/{p['id']}/void", {"reason": "wrong child"})
    r = client.post(f"/api/mpesa/c2b/confirmation?token={get_settings().mpesa_callback_token}", json={
        "TransID": "VOIDED1", "TransAmount": "5000", "BusinessShortCode": school.paybill, "BillRefNumber": "VD1"})
    assert r.status_code == 200 and school.get(f"/api/learners/{a['id']}/statement")["balance_cents"] == 0
    school.post("/api/finance/payments", {**pay, "learner_id": b["id"]})
    school.post("/api/finance/payments", {**pay, "learner_id": b["id"]}, expect=409)
    assert school.get(f"/api/learners/{b['id']}/statement")["balance_cents"] == -500000


def test_voiding_a_bill_takes_the_goods_and_vouchers_with_it(school):
    sup = school.post("/api/accounting/suppliers", {"name": "Maize Millers"})
    item = school.post("/api/ops/stock", {"name": "Maize", "unit": "kg"})
    buy = {"qty": 10, "total_cost_cents": 100000, "supplier_id": sup["id"]}
    school.post(f"/api/ops/stock/{item['id']}/receive", buy)
    bill = school.get("/api/accounting/bills?status=open")[0]
    v = school.post("/api/accounting/vouchers", {"bill_id": bill["id"], "description": "Maize", "amount_cents": 100000})
    why = {"reason": "never delivered"}
    school.post(f"/api/accounting/bills/{bill['id']}/void", why, expect=409)  # a voucher would still pay it
    school.post(f"/api/accounting/vouchers/{v['id']}/cancel", why)
    school.post(f"/api/accounting/bills/{bill['id']}/void", why)
    with SessionLocal() as db:
        assert ledger.balance_of(db, tenant_id(school), "1040") == 0
    school.post(f"/api/ops/stock/{item['id']}/issue", {"qty": 1, "issued_to": "Kitchen"}, expect=422)  # none left
    school.post(f"/api/ops/stock/{item['id']}/receive", buy)
    school.post(f"/api/ops/stock/{item['id']}/issue", {"qty": 5, "issued_to": "Kitchen"})
    bill = school.get("/api/accounting/bills?status=open")[0]
    school.post(f"/api/accounting/bills/{bill['id']}/void", why, expect=409)  # half of it is eaten


def test_fee_income_accounts_never_collide_with_the_standard_ones(school):
    school.fee_structure()
    with SessionLocal() as db:
        t = tenant_id(school)
        ledger.ensure_standard_accounts(db, t)
        # an id ending in 999, so the old naming ("4" + id) would have clashed with 4999; 999 itself may already be
        # taken when every test shares one database
        vid = 999 if db.get(VoteHead, 999) is None else (db.scalar(select(func.max(VoteHead.id))) // 1000 + 1) * 1000 + 999
        vh = VoteHead(id=vid, tenant_id=t, code="ZZZ", name=f"Number {vid}")
        db.add(vh)
        db.flush()
        assert ledger.income_account_for(db, t, vid).code not in {c for c, *_ in ledger.STANDARD_ACCOUNTS}
        assert db.scalar(select(func.count()).select_from(Account).where(Account.vote_head_id == vid)) == 1
        db.rollback()


def test_a_payment_that_cannot_be_saved_is_reported(school, client):
    with SessionLocal() as db:
        db.execute(text("DELETE FROM error_events"))
        db.get(Tenant, tenant_id(school)).settings = {"books_closed_through": str(date.today() + timedelta(days=1))}
        db.commit()
    r = client.post(f"/api/mpesa/c2b/confirmation?token={get_settings().mpesa_callback_token}", json={
        "TransID": "LOST1", "TransAmount": "5000", "BusinessShortCode": school.paybill, "BillRefNumber": "X"})
    assert r.json()["ResultCode"] == 0
    with SessionLocal() as db:
        assert db.scalar(select(ErrorEvent.place)) == "mpesa c2b confirmation"


# ------------------------------------------------------------------ bulk messages

def test_an_interrupted_bulk_sms_carries_on_where_it_stopped(school, monkeypatch):
    monkeypatch.setattr(get_settings(), "inline_job_limit", 0)
    for i in range(4):
        school.learner(f"BK{i}")
    r = school.post("/api/messages/bulk", {"body": "School opens on Monday"})
    real, calls = messaging.send, []

    def dies_on_the_third(*a, **kw):
        calls.append(1)
        if len(calls) == 3:
            raise KeyboardInterrupt  # the server is switched off
        return real(*a, **kw)

    monkeypatch.setattr(messaging, "send", dies_on_the_third)
    with pytest.raises(KeyboardInterrupt):
        jobs.run_pending()
    monkeypatch.setattr(messaging, "send", real)
    assert school.get("/api/messages?kind=notice")["total"] == 2
    assert jobs.run_pending() == 0  # still looks alive
    with SessionLocal() as db:
        db.execute(text("UPDATE jobs SET beat_at = now() - interval '1 hour', started_at = now() - interval '1 hour' "
                        "WHERE id = :i"), {"i": r["job"]["id"]})
        db.commit()
    assert jobs.run_pending() == 1
    msgs = school.get("/api/messages?kind=notice")
    assert msgs["total"] == 4 and len({m["to"] for m in msgs["items"]}) == 4
    with SessionLocal() as db:
        assert db.get(jobs.Job, r["job"]["id"]).result["messages"] == 4


def test_a_notice_with_sms_at_a_big_school(school, monkeypatch):
    monkeypatch.setattr(get_settings(), "inline_job_limit", 0)
    school.learner("NT1")
    r = school.post("/api/messages/notices", {"title": "Closing", "body": "On Friday", "also_sms": True})
    assert r["job"]["status"] == "queued" and r["sms_sent"] == 0
    assert len(school.get("/api/messages/notices")) == 1


def test_amounts_in_questions():
    import re
    for said, means in (("5000 kes", 5000), ("5k", 5000), ("5 k", 5000), ("elfu", None), ("5,000 kwa", 5000), ("2 elfu", 2000)):
        m = re.search(NUM, said)
        assert (m and _num(m.group(1), m.group(2))) == means, said
