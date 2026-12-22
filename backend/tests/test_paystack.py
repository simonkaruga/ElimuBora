"""Parents pay fees by card or Airtel Money through the school's own Paystack account."""
import httpx

from app.db import SessionLocal
from app.models import CardCharge, Payment
from app.services import paystack
from tests.conftest import School, unique_phone

PK, SK = "pk_test_" + "a1" * 12, "sk_test_" + "b2" * 12


def _parent(client, school: School):
    phone = unique_phone()
    school.fee_structure()
    kid = school.learner(f"C{phone[-4:]}", first="Amani", guardian_phone=phone)
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    code = client.post("/api/auth/otp/request", json={"phone": phone}).json()["debug_code"]
    token = client.post("/api/auth/otp/verify", json={"phone": phone, "code": code}).json()["token"]
    return kid, {"Authorization": f"Bearer {token}"}


def test_keys_are_sealed_and_parents_pay_by_airtel(client):
    school = School(client)
    kid, h = _parent(client, school)
    assert client.get("/api/parent/children", headers=h).json()["school"]["card"] is False
    r = client.post("/api/parent/card", json={"learner_id": kid["id"], "amount_cents": 50000}, headers=h)
    assert r.status_code == 422 and "card" in r.json()["detail"]

    assert school.c.put("/api/setup/paystack-keys", json={"public_key": PK, "secret_key": "sk_live_" + "b2" * 12},
                        headers=school.h).status_code == 422  # test and live keys mixed
    out = school.put("/api/setup/paystack-keys", {"public_key": PK, "secret_key": SK})
    assert out["set"] and not out["live"] and "/api/paystack/webhook/" in out["webhook_url"]
    assert SK not in str(school.get("/api/setup/paystack-keys"))
    assert client.get("/api/parent/children", headers=h).json()["school"]["card"] is True

    charge = client.post("/api/parent/card", json={"learner_id": kid["id"], "amount_cents": 50000}, headers=h).json()
    assert charge["status"] == "pending" and charge["simulated"] and charge["reference"] in charge["authorization_url"]
    assert client.get(f"/api/parent/card/{charge['reference']}", headers=h).json()["status"] == "pending"
    done = client.post(f"/api/paystack/simulate/{charge['reference']}?channel=airtel", headers=h).json()
    assert done["status"] == "success" and done["method"] == "airtel" and done["receipt_no"].startswith("RCT-")
    again = client.post(f"/api/paystack/simulate/{charge['reference']}?channel=airtel", headers=h).json()
    assert again["receipt_no"] == done["receipt_no"]  # a repeat never pays twice
    assert client.get("/api/parent/children", headers=h).json()["children"][0]["balance_cents"] == 1200000 - 50000
    pays = [p for p in school.get("/api/finance/payments")["items"] if p["reference"] == charge["reference"]]
    assert len(pays) == 1 and pays[0]["method"] == "airtel" and pays[0]["amount_cents"] == 50000

    other = School(client)
    _, h2 = _parent(client, other)
    assert client.get(f"/api/parent/card/{charge['reference']}", headers=h2).status_code == 404


def test_declined_card_records_nothing(client):
    school = School(client)
    kid, h = _parent(client, school)
    school.put("/api/setup/paystack-keys", {"public_key": PK, "secret_key": SK})
    charge = client.post("/api/parent/card", json={"learner_id": kid["id"], "amount_cents": 20000}, headers=h).json()
    done = client.post(f"/api/paystack/simulate/{charge['reference']}?success=false", headers=h).json()
    assert done["status"] == "failed" and "receipt_no" not in done
    assert client.get("/api/parent/children", headers=h).json()["children"][0]["balance_cents"] == 1200000


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._body, self.content = code, body, b"x"

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("bad", request=None, response=None)


def test_live_mode_trusts_only_paystack_verify(client, monkeypatch):
    school = School(client)
    kid, h = _parent(client, school)
    hook = school.put("/api/setup/paystack-keys", {"public_key": PK, "secret_key": SK})["webhook_url"].rsplit("/", 1)[1]
    monkeypatch.setattr(paystack, "simulated", lambda: False)
    sent = {}

    def post(url, json=None, headers=None, timeout=None):
        sent.update(url=url, json=json, auth=headers["Authorization"])
        return _Resp(200, {"status": True, "data": {"authorization_url": "https://checkout.paystack.com/x1"}})

    verify = {"status": "success", "amount": 30000, "currency": "KES", "channel": "card",
              "customer": {"first_name": "Jane", "last_name": "Wanjiru"}, "gateway_response": "Approved"}
    calls = []

    def get(url, headers=None, timeout=None):
        calls.append(url)
        assert headers["Authorization"] == f"Bearer {SK}"
        return _Resp(200, {"status": True, "data": dict(verify)})

    monkeypatch.setattr(paystack.httpx, "post", post)
    monkeypatch.setattr(paystack.httpx, "get", get)
    charge = client.post("/api/parent/card", json={"learner_id": kid["id"], "amount_cents": 30000}, headers=h).json()
    assert charge["authorization_url"] == "https://checkout.paystack.com/x1"
    assert sent["json"]["amount"] == 30000 and sent["json"]["currency"] == "KES" and sent["auth"] == f"Bearer {SK}"
    assert sent["json"]["channels"] == ["card", "mobile_money"] and sent["json"]["callback_url"].endswith("/")

    # A webhook to a made-up URL does nothing; the body of a real one is not believed, only Paystack's verify.
    assert client.post("/api/paystack/webhook/nope", json={"event": "charge.success",
                                                           "data": {"reference": charge["reference"]}}).status_code == 200
    assert calls == []
    body = {"event": "charge.success", "data": {"reference": charge["reference"], "amount": 99999999}}
    client.post(f"/api/paystack/webhook/{hook}", json=body)
    client.post(f"/api/paystack/webhook/{hook}", json=body)  # Paystack retries
    st = client.get(f"/api/parent/card/{charge['reference']}", headers=h).json()
    assert st["status"] == "success" and st["method"] == "card"
    with SessionLocal() as db:
        pays = db.query(Payment).filter(Payment.reference == charge["reference"]).all()
        assert len(pays) == 1 and pays[0].amount_cents == 30000 and pays[0].payer_name == "Jane Wanjiru"

    # Paystack reports a different amount: nothing is recorded and Avinaya is told.
    verify["amount"] = 100
    second = client.post("/api/parent/card", json={"learner_id": kid["id"], "amount_cents": 30000}, headers=h).json()
    client.post(f"/api/paystack/webhook/{hook}", json={"event": "charge.success",
                                                       "data": {"reference": second["reference"]}})
    with SessionLocal() as db:
        c = db.query(CardCharge).filter(CardCharge.reference == second["reference"]).one()
        assert c.status == "failed" and c.payment_id is None
        assert db.query(Payment).filter(Payment.reference == second["reference"]).count() == 0
