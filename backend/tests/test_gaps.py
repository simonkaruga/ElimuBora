"""Learner photos, the bus's live position, salaries paid to phones (M-Pesa B2C) and KRA eTIMS invoices."""
from datetime import date, timedelta

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import BusTrip, EtimsInvoice, SalaryPayout, Tenant
from app.routers.bus import today as bus_today  # trips are by the date in Kenya, not the server clock
from app.services import ledger, payouts
from app.util import now
from tests.conftest import unique_phone
from tests.test_phase3 import colleague
from tests.test_phase4 import parent_session
from tests.test_phase7 import staff

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100


def tid(s):
    return s.get("/api/auth/me")["school"]["id"]


# ================================================================== photos

def test_photo_on_the_learner_and_the_id_card(school, client):
    l = school.learner("PH1")
    assert school.get(f"/api/learners/{l['id']}")["has_photo"] is False
    up = lambda data, name="p.jpg": client.put(f"/api/learners/{l['id']}/photo", headers=school.h,  # noqa: E731
                                               files={"file": (name, data, "image/jpeg")})
    assert up(b"<html><script>alert(1)</script>", "evil.jpg").status_code == 422  # judged by content, not name
    assert up(b"\xff\xd8\xff" + b"\x00" * (2 * 1024 * 1024)).status_code == 413
    assert up(JPEG).status_code == 200
    r = client.get(f"/api/learners/{l['id']}/photo", headers=school.h)
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-content-type-options"] == "nosniff"
    listed = {x["id"]: x["has_photo"] for x in school.get("/api/learners?q=PH1")["items"]}
    assert listed == {l["id"]: True}
    assert up(PNG, "p.png").status_code == 200  # replaced, not added
    assert client.get(f"/api/learners/{l['id']}/photo", headers=school.h).headers["content-type"] == "image/png"
    assert school.get("/api/lms/storage")["by_kind"]["photos"] == {"files": 1, "bytes": len(PNG)}
    cards = school.get("/api/learners/id-cards")["cards"]
    assert next(c for c in cards if c["id"] == l["id"])["photo"] is True
    other = school.learner("PH2")
    assert next(c for c in school.get("/api/learners/id-cards")["cards"] if c["id"] == other["id"])["photo"] is False
    # another school cannot see it
    from tests.conftest import School
    stranger = School(client)
    assert client.get(f"/api/learners/{l['id']}/photo", headers=stranger.h).status_code == 404
    assert client.delete(f"/api/learners/{l['id']}/photo", headers=school.h).status_code == 200
    assert client.get(f"/api/learners/{l['id']}/photo", headers=school.h).status_code == 404


# ================================================================== the bus on a map

def test_parent_sees_the_bus_while_the_trip_runs(school, client):
    v = school.post("/api/ops/vehicles", {"reg_no": "KDB 002B", "capacity": 10})
    r = school.post("/api/ops/routes", {"name": "Hill", "vehicle_id": v["id"], "term_fee_cents": 0,
                                        "stops": [{"name": "Gate", "pickup_time": "06:30"}]})
    phone = unique_phone()
    l = school.learner("BL1", first="Rider", guardian_phone=phone)
    school.post("/api/ops/routes/assign", {"learner_id": l["id"], "route_id": r["id"],
                                           "stop_id": r["stops"][0]["id"], "direction": "both"})
    parent = parent_session(client, phone)
    assert parent.get(f"/api/parent/children/{l['id']}/bus")["live"] is None
    _, driver, _ = staff(school, client, "Bus Driver", role="staff")
    driver.post("/api/ops/bus/location", {"route_id": r["id"], "direction": "morning", "lat": -1.29207,
                                          "lng": 36.82195, "accuracy_m": 12})
    live = parent.get(f"/api/parent/children/{l['id']}/bus")["live"]
    assert live["lat"] == -1.29207 and live["direction"] == "morning" and "openstreetmap.org" in live["map_url"]
    assert driver.get(f"/api/ops/bus/{r['id']}/morning")["live"]["accuracy_m"] == 12
    # a phone that stopped sharing long ago is not shown as if it were now
    with SessionLocal() as db:
        t = db.scalar(select(BusTrip).where(BusTrip.route_id == r["id"]))
        t.last_seen_at = now() - timedelta(hours=1)
        db.commit()
    assert parent.get(f"/api/parent/children/{l['id']}/bus")["live"] is None
    driver.post("/api/ops/bus/location", {"route_id": r["id"], "direction": "morning", "lat": 91, "lng": 0},
                expect=422)
    # once the trip is finished the position is gone and cannot be sent
    driver.post("/api/ops/bus/check", {"route_id": r["id"], "direction": "morning", "day": str(bus_today()),
                                       "learner_id": l["id"], "event": "boarded"})
    driver.post("/api/ops/bus/finish", {"route_id": r["id"], "direction": "morning", "day": str(bus_today())})
    driver.post("/api/ops/bus/location", {"route_id": r["id"], "direction": "morning", "lat": -1.3, "lng": 36.8},
                expect=409)
    assert parent.get(f"/api/parent/children/{l['id']}/bus")["live"] is None


# ================================================================== salaries to phones

def payroll(school):
    school.post("/api/hr/staff", {"full_name": "Mary Mpesa", "employer": "bom", "basic_salary_cents": 3000050,
                                  "pay_method": "mpesa", "mpesa_phone": "0712345678"})
    school.post("/api/hr/staff", {"full_name": "Brian Bank", "employer": "bom", "basic_salary_cents": 4000000,
                                  "pay_method": "bank", "bank_name": "KCB", "bank_account": "123"})
    school.post("/api/hr/staff", {"full_name": "No Number", "employer": "bom", "basic_salary_cents": 2000000,
                                  "pay_method": "mpesa"})
    run = school.post("/api/hr/payroll/runs", {"period": date.today().replace(day=1).isoformat()})
    head = colleague(school)
    return run, head


def test_salaries_go_to_phones_once_and_the_books_follow(school, client):
    run, head = payroll(school)
    head.post(f"/api/hr/payroll/runs/{run['id']}/mpesa-payouts", expect=409)  # not approved yet
    head.post(f"/api/hr/payroll/runs/{run['id']}/approve")
    _, bursar, _ = staff(school, client, "The Bursar", role="bursar")
    bursar.post(f"/api/hr/payroll/runs/{run['id']}/mpesa-payouts", expect=403)  # can edit phones, so cannot send
    out = head.post(f"/api/hr/payroll/runs/{run['id']}/mpesa-payouts")
    assert out["sent"] == 1 and out["skipped"] == ["No Number: no M-Pesa number"]
    (p,) = out["payouts"]
    assert p["status"] == "paid" and p["phone"] == "254712345678" and p["receipt"]
    assert p["amount_cents"] % 100 == 0  # whole shillings; the cents stay owed and go with the rest
    again = head.post(f"/api/hr/payroll/runs/{run['id']}/mpesa-payouts")
    assert again["sent"] == 0 and len(again["payouts"]) == 1
    with SessionLocal() as db:
        assert ledger.balance_of(db, tid(school), "1010") == -p["amount_cents"]
    net = school.get(f"/api/hr/payroll/runs/{run['id']}")["totals"]["net_cents"]
    school.post(f"/api/hr/payroll/runs/{run['id']}/pay", {"method": "bank"})
    with SessionLocal() as db:
        assert ledger.balance_of(db, tid(school), "2150") == 0  # nothing owed and nothing paid twice
        assert ledger.balance_of(db, tid(school), "1020") == -(net - p["amount_cents"])
    head.post(f"/api/hr/payroll/runs/{run['id']}/mpesa-payouts", expect=409)  # paid: no more payouts


def test_safaricom_answers_late_twice_or_not_at_all(school, client):
    run, head = payroll(school)
    head.post(f"/api/hr/payroll/runs/{run['id']}/approve")
    # a payout that Safaricom accepted but has not answered yet
    from app.models import PayrollRun
    with SessionLocal() as db:
        r = db.get(PayrollRun, run["id"])
        slip = next(s for s in r.payslips if s.staff.full_name == "Mary Mpesa")
        p = SalaryPayout(tenant_id=r.tenant_id, run_id=r.id, payslip_id=slip.id, phone="254712345678",
                         amount_cents=3000000, status="sent", originator_id="EB-test-1", conversation_id="AG_1")
        db.add(p)
        db.commit()
        pid = p.id
    assert head.post(f"/api/hr/payroll/runs/{run['id']}/mpesa-payouts")["sent"] == 0  # never sent twice
    school.post(f"/api/hr/payroll/runs/{run['id']}/pay", {"method": "bank"}, expect=409)  # still waiting
    token = {"token": "dev-callback-token"}
    assert client.post("/api/mpesa/b2c/timeout", params=token, json={"Result": {
        "OriginatorConversationID": "EB-test-1"}}).status_code == 200
    with SessionLocal() as db:
        assert db.get(SalaryPayout, pid).status == "unknown"
    head.post(f"/api/hr/mpesa-payouts/{pid}/resolve", {"outcome": "paid"}, expect=409)  # needs the receipt
    body = {"Result": {"ResultCode": 0, "ResultDesc": "ok", "OriginatorConversationID": "EB-test-1",
                       "ConversationID": "AG_1", "ResultParameters": {"ResultParameter": [
                           {"Key": "TransactionReceipt", "Value": "SLATE1234"}]}}}
    assert client.post("/api/mpesa/b2c/result", params={"token": "wrong"}, json=body).status_code == 403
    for _ in range(2):  # a late result still counts, and only once
        assert client.post("/api/mpesa/b2c/result", params=token, json=body).status_code == 200
    with SessionLocal() as db:
        p = db.get(SalaryPayout, pid)
        assert p.status == "paid" and p.receipt == "SLATE1234"
        assert ledger.balance_of(db, tid(school), "1010") == -3000000
    head.post(f"/api/hr/mpesa-payouts/{pid}/resolve", {"outcome": "failed"}, expect=409)  # already settled


def test_a_failed_payout_can_be_sent_again(school):
    run, head = payroll(school)
    head.post(f"/api/hr/payroll/runs/{run['id']}/approve")
    from app.models import PayrollRun
    with SessionLocal() as db:
        r = db.get(PayrollRun, run["id"])
        slip = next(s for s in r.payslips if s.staff.full_name == "Mary Mpesa")
        p = SalaryPayout(tenant_id=r.tenant_id, run_id=r.id, payslip_id=slip.id, phone="254712345678",
                         amount_cents=3000000, status="sent", originator_id="EB-test-2")
        db.add(p)
        db.commit()
        payouts.handle_result(db, payouts.simulated_result(p, success=False))
        db.commit()
        assert p.status == "failed"
    out = head.post(f"/api/hr/payroll/runs/{run['id']}/mpesa-payouts")
    assert out["sent"] == 1 and [x["status"] for x in out["payouts"]] == ["failed", "paid"]


# ================================================================== KRA eTIMS

def etims_on(school, head=None, **kw):
    return (head or school).put("/api/etims/settings", {"on": True, "tin": "P051234567X", "bhf_id": "00",
                                                       "device_serial": "SIM001", **kw})


def test_invoices_are_signed_in_order_and_voids_become_credit_notes(school):
    head = colleague(school)
    assert school.c.put("/api/etims/settings", headers=school.h, json={"on": True, "tin": "bad"}).status_code == 422
    conf = etims_on(school, head)
    assert conf["on"] and conf["registered"] and conf["cu_id"].startswith("KRACU0SIM")
    vh = school.vote_heads()
    l = school.learner("ET1")
    school.post("/api/finance/invoices", {"learner_id": l["id"], "kind": "adhoc", "lines": [
        {"vote_head_id": vh["TUI"]["id"], "description": "Tuition", "amount_cents": 3000000},
        {"vote_head_id": vh["ACT"]["id"], "description": "Activity", "amount_cents": 1000000},
        {"vote_head_id": None, "description": "Sibling discount", "amount_cents": -400000}]})
    second = school.post("/api/finance/invoices", {"learner_id": l["id"], "kind": "adhoc", "lines": [
        {"vote_head_id": vh["ACT"]["id"], "description": "Trip", "amount_cents": 250000}]})
    rows = school.get("/api/etims/invoices")
    assert [(r["invc_no"], r["status"]) for r in rows] == [(2, "queued"), (1, "queued")]
    with SessionLocal() as db:
        first = db.scalar(select(EtimsInvoice).where(EtimsInvoice.invc_no == 1,
                                                     EtimsInvoice.tenant_id == tid(school)))
        body = first.payload
    assert body["totAmt"] == 36000.0 and body["taxblAmtA"] == 36000.0 and body["totTaxAmt"] == 0  # fees: exempt
    assert [i["dcAmt"] for i in body["itemList"]] == [3000.0, 1000.0]  # the discount shared over the fees
    assert sum(i["totAmt"] for i in body["itemList"]) == body["totAmt"]
    assert body["rcptTyCd"] == "S" and body["taxRtB"] == 16
    out = school.post("/api/etims/send")
    assert out["signed"] == 2 and out["queued"] == 0
    signed = school.get(f"/api/etims/invoices/{second['id']}")[0]
    assert signed["cu_invoice_no"].endswith("/2") and signed["signature"]
    assert signed["verify_url"].startswith("https://etims.kra.go.ke/") and "P051234567X00" in signed["verify_url"]
    school.post(f"/api/finance/invoices/{second['id']}/void", {"reason": "Trip cancelled"})
    nc = school.get(f"/api/etims/invoices/{second['id']}")
    assert [(r["label"], r["invc_no"], r["org_invc_no"]) for r in nc] == [("NS", 2, None), ("NC", 3, 2)]
    # opening balances are not sales
    school.post("/api/finance/invoices", {"learner_id": l["id"], "kind": "opening_balance", "lines": [
        {"vote_head_id": None, "description": "Brought forward", "amount_cents": 500000}]})
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(EtimsInvoice)
                         .where(EtimsInvoice.tenant_id == tid(school))) == 3


def test_kra_down_holds_the_line_until_it_is_back(school, monkeypatch):
    from app.services import etims
    head = colleague(school)
    etims_on(school, head)
    l = school.learner("ET2")
    for amt in (100000, 200000):
        school.post("/api/finance/invoices", {"learner_id": l["id"], "kind": "adhoc", "lines": [
            {"vote_head_id": None, "description": "Fees", "amount_cents": amt}]})
    calls = []

    def down(t, row):
        calls.append(row.invc_no)
        raise etims.EtimsError("KRA could not be reached (ConnectError)")
    monkeypatch.setattr(etims, "_sign", down)
    out = school.post("/api/etims/send")
    assert out["signed"] == 0 and out["queued"] == 2 and "could not be reached" in out["error"]
    assert calls == [1]  # number 2 never goes before number 1
    with SessionLocal() as db:
        assert etims.send_tenant(db, tid(school))["signed"] == 0  # and waits before trying again
    assert calls == [1]
    monkeypatch.undo()
    assert school.post("/api/etims/send")["signed"] == 2


def test_etims_off_queues_nothing(school):
    l = school.learner("ET3")
    school.post("/api/finance/invoices", {"learner_id": l["id"], "kind": "adhoc", "lines": [
        {"vote_head_id": None, "description": "Fees", "amount_cents": 100000}]})
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(EtimsInvoice)
                         .where(EtimsInvoice.tenant_id == tid(school))) == 0
        assert (db.get(Tenant, tid(school)).settings or {}).get("etims") is None
