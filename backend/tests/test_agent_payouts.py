"""Agents' commission sent by M-Pesa B2C from Avinaya's own shortcode (simulate mode here)."""
import uuid
from datetime import date

from sqlalchemy import select

from app.db import SessionLocal
from app.models import AgentCommission, AgentPayout, PlatformInvoice, PlatformUser, Tenant, User
from app.services import payouts

from tests.conftest import School, unique_phone
from tests.test_phase4 import _platform_user


def _commission(client, amount_cents=131250) -> tuple[int, int]:
    """A due commission for a new agent on a new school: (commission id, agent's platform id)."""
    school = School(client)
    with SessionLocal() as db:
        tid = db.scalar(select(Tenant.id).where(Tenant.phone == "254" + school.phone[1:]))
        u = User(full_name="Grace Agent", phone="254" + unique_phone()[1:])
        db.add(u)
        db.flush()
        agent = PlatformUser(user_id=u.id, role="agent", agent_code=f"AG{uuid.uuid4().hex[:6].upper()}")
        inv = PlatformInvoice(tenant_id=tid, number=f"EB-T-{uuid.uuid4().hex[:8]}", period="2027-T1", plan="core",
                              learners=300, rate_cents=3500, amount_cents=1050000, issued_on=date.today(),
                              due_on=date.today())
        db.add_all([agent, inv])
        db.flush()
        c = AgentCommission(agent_id=agent.id, tenant_id=tid, invoice_id=inv.id, amount_cents=amount_cents)
        db.add(c)
        db.commit()
        return c.id, agent.id


def test_commission_paid_by_mpesa_once(client):
    admin = _platform_user(client, "admin")
    cid, _ = _commission(client)
    p = admin.post(f"/api/platform/commissions/{cid}/pay-mpesa")
    # simulate mode: Safaricom's answer comes at once; whole shillings only
    assert p["status"] == "paid" and p["amount_cents"] == 131200 and p["receipt"]
    row = next(c for c in admin.get("/api/platform/commissions") if c["id"] == cid)
    assert row["status"] == "paid" and row["paid_on"] and row["payout"]["status"] == "paid"
    assert "already paid" in admin.post(f"/api/platform/commissions/{cid}/pay-mpesa", expect=409)["detail"]
    # an agent cannot pay themselves
    agent = _platform_user(client, "agent", agent_code=f"AG{uuid.uuid4().hex[:6].upper()}")
    assert client.post(f"/api/platform/commissions/{cid}/pay-mpesa", headers=agent.h).status_code == 403


def test_failed_and_timed_out_payouts(client, monkeypatch):
    admin = _platform_user(client, "admin")
    cid, _ = _commission(client)
    # Safaricom accepts the request but the result never comes in this test
    monkeypatch.setattr(payouts, "_agent_result", lambda db, res: None)
    p = admin.post(f"/api/platform/commissions/{cid}/pay-mpesa")
    assert p["status"] == "sent"
    assert "under way" in admin.post(f"/api/platform/commissions/{cid}/pay-mpesa", expect=409)["detail"]
    monkeypatch.undo()

    # then the timeout: unknown, never sent again on its own, settled from the statement
    with SessionLocal() as db:
        row = db.get(AgentPayout, p["id"])
        payouts.handle_timeout(db, {"Result": {"OriginatorConversationID": row.originator_id}})
        db.commit()
        assert db.get(AgentPayout, p["id"]).status == "unknown"
    assert "under way" in admin.post(f"/api/platform/commissions/{cid}/pay-mpesa", expect=409)["detail"]
    admin.post(f"/api/platform/agent-payouts/{p['id']}/settle", {"outcome": "paid"}, expect=409)  # needs the receipt
    done = admin.post(f"/api/platform/agent-payouts/{p['id']}/settle", {"outcome": "paid", "receipt": "sxa123"})
    assert done["status"] == "paid" and done["receipt"] == "SXA123"
    with SessionLocal() as db:
        assert db.get(AgentCommission, cid).status == "paid"

    # a failure from Safaricom leaves the commission due, so it can be tried again
    cid2, _ = _commission(client)
    monkeypatch.setattr(payouts, "_agent_result", lambda db, res: None)
    p2 = admin.post(f"/api/platform/commissions/{cid2}/pay-mpesa")
    monkeypatch.undo()
    with SessionLocal() as db:
        row = db.get(AgentPayout, p2["id"])
        payouts.handle_result(db, payouts.simulated_result(row, success=False))
        db.commit()
        assert db.get(AgentPayout, p2["id"]).status == "failed" and db.get(AgentCommission, cid2).status == "due"
    assert admin.post(f"/api/platform/commissions/{cid2}/pay-mpesa")["status"] == "paid"


def test_an_agent_without_a_phone_is_refused(client):
    admin = _platform_user(client, "admin")
    cid, aid = _commission(client)
    with SessionLocal() as db:
        db.get(User, db.get(PlatformUser, aid).user_id).phone = None
        db.commit()
    assert "no phone" in admin.post(f"/api/platform/commissions/{cid}/pay-mpesa", expect=409)["detail"]
