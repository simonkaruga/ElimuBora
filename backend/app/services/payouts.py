"""Salaries straight to staff phones through M-Pesa B2C (CommandID SalaryPayment).

The money only counts as paid when Safaricom's result says so: the request is answered at once, the result comes
later to /api/mpesa/b2c/result. A timeout is not a failure (the money may have moved), so such a payout is marked
"unknown" and is never sent again until someone checks the M-Pesa statement and says what happened.
mpesa_env=simulate sends nothing and completes each payout through the same result handler.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (AgentCommission, AgentPayout, PayrollRun, PlatformUser, SalaryPayout, SchoolPayoutKeys,
                      User)
from ..security import unseal
from ..util import normalize_phone, now
from . import ledger, mpesa

OPEN = ("sending", "sent", "unknown")  # a payslip with one of these is not paid again


class PayoutError(ValueError):
    pass


@dataclass
class Keys:
    """Who pays: the school's own B2C shortcode, or the server's (ELIMU_MPESA_B2C_*)."""
    shortcode: str
    initiator: str
    credential: str
    auth: tuple[str, str] | None = None  # the school's Daraja app; None: the server's
    own: bool = False


def keys_for(db: Session | None, tenant_id: int | None) -> Keys | None:
    """The school's own keys when it has saved them (and they still open with this server's secret key),
    else the server's, else None."""
    if db is not None and tenant_id is not None:
        row = db.get(SchoolPayoutKeys, tenant_id)
        if row is not None:
            secret, cred = unseal(row.sealed_consumer_secret), unseal(row.sealed_credential)
            if secret is None or cred is None:
                return None  # sealed under another secret key: the school must enter them again
            return Keys(row.shortcode, row.initiator, cred, (row.consumer_key, secret), own=True)
    s = get_settings()
    if s.mpesa_b2c_shortcode and s.mpesa_b2c_initiator and s.mpesa_b2c_security_credential:
        return Keys(s.mpesa_b2c_shortcode, s.mpesa_b2c_initiator, s.mpesa_b2c_security_credential)
    return None


def available(db: Session | None = None, tenant_id: int | None = None) -> bool:
    return get_settings().mpesa_env == "simulate" or keys_for(db, tenant_id) is not None


def payout_out(p: SalaryPayout) -> dict:
    return {"id": p.id, "payslip_id": p.payslip_id, "phone": p.phone, "amount_cents": p.amount_cents,
            "status": p.status, "receipt": p.receipt, "result": p.result_desc, "created_at": p.created_at,
            "done_at": p.done_at}


def _request(p, remarks: str, keys: Keys | None, command: str = "SalaryPayment") -> tuple[str | None, str]:
    """Ask Safaricom to send the money. Returns (ConversationID, OriginatorConversationID)."""
    s = get_settings()
    if s.mpesa_env == "simulate":
        return f"AG_SIM_{uuid.uuid4().hex[:12]}", p.originator_id
    if keys is None:
        raise PayoutError("M-Pesa salary payments are not set up")
    r = httpx.post(f"{mpesa._base()}/mpesa/b2c/v3/paymentrequest", timeout=20,
                   headers={"Authorization": f"Bearer {mpesa._token(keys.auth)}"},
                   json={"OriginatorConversationID": p.originator_id, "InitiatorName": keys.initiator,
                         "SecurityCredential": keys.credential, "CommandID": command,
                         "Amount": p.amount_cents // 100, "PartyA": keys.shortcode, "PartyB": p.phone,
                         "Remarks": remarks[:100], "QueueTimeOutURL": mpesa.callback_url("b2c/timeout"),
                         "ResultURL": mpesa.callback_url("b2c/result"), "Occasion": remarks[:100]})
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400 or str(data.get("ResponseCode")) != "0":
        raise PayoutError(data.get("errorMessage") or data.get("ResponseDescription") or f"Safaricom said {r.status_code}")
    return data.get("ConversationID"), data.get("OriginatorConversationID") or p.originator_id


def send_run(db: Session, run: PayrollRun, user_id: int) -> dict:
    """Send every M-Pesa salary of an approved payroll that is not sent yet. Commits as it goes, one payout at a
    time, so a crash part way never leaves a payout that was sent but not written down."""
    if not available(db, run.tenant_id):
        raise PayoutError("M-Pesa salary payments are not set up. Add the school's payout keys under Settings, "
                          "or use the bulk payment file.")
    if run.status != "approved":
        raise PayoutError("Approve the payroll first" if run.status == "draft" else "This payroll is already paid")
    return _send_all(db, run, user_id)


def _claim(db: Session, run_id: int, payslip_id: int) -> bool:
    """True when this payslip has no payout that is paid or may be on its way. The run's row lock makes two
    senders take turns; the partial unique index on payouts is the last word."""
    db.execute(select(PayrollRun.id).where(PayrollRun.id == run_id).with_for_update())
    return db.scalar(select(SalaryPayout.id).where(SalaryPayout.payslip_id == payslip_id,
                                                   SalaryPayout.status != "failed")) is None


def _send_all(db: Session, run: PayrollRun, user_id: int) -> dict:
    sent, skipped, failed = 0, [], []
    remarks = f"Salary {run.period:%b %Y}"
    keys = keys_for(db, run.tenant_id)
    for slip in sorted(run.payslips, key=lambda s: s.staff.full_name):
        staff = slip.staff
        if staff.pay_method != "mpesa":
            continue
        phone, amount = normalize_phone(staff.mpesa_phone or staff.phone or ""), slip.net_cents // 100 * 100
        if not phone or amount < 100:
            skipped.append(f"{staff.full_name}: {'no M-Pesa number' if not phone else 'nothing to pay'}")
            continue
        if not _claim(db, run.id, slip.id):
            db.rollback()
            continue
        p = SalaryPayout(tenant_id=run.tenant_id, run_id=run.id, payslip_id=slip.id, phone=phone,
                         amount_cents=amount, status="sending", originator_id=f"EB{run.tenant_id}-{uuid.uuid4().hex}",
                         requested_by=user_id)
        db.add(p)
        try:
            db.commit()  # written down before the money moves
        except IntegrityError:
            db.rollback()
            continue
        try:
            p.conversation_id, p.originator_id = _request(p, remarks, keys)
            p.status = "sent"
        except PayoutError as exc:
            p.status, p.result_desc, p.done_at = "failed", str(exc)[:300], now()
            failed.append(f"{staff.full_name}: {exc}")
        except httpx.HTTPError:  # no answer: it may have gone through
            p.status, p.result_desc = "unknown", "No answer from Safaricom. Check the M-Pesa statement."
            failed.append(f"{staff.full_name}: no answer from Safaricom")
        db.commit()
        if p.status == "sent":
            sent += 1
            if get_settings().mpesa_env == "simulate":
                handle_result(db, simulated_result(p))
                db.commit()
    return {"sent": sent, "skipped": skipped, "failed": failed}


def _find(db: Session, res: dict) -> SalaryPayout | None:
    ids = [i for i in (res.get("OriginatorConversationID"), res.get("ConversationID")) if i]
    if not ids:
        return None
    return db.scalar(select(SalaryPayout).where(SalaryPayout.originator_id.in_(ids) |
                                                SalaryPayout.conversation_id.in_(ids)).with_for_update())


def _paid(db: Session, p: SalaryPayout, receipt: str | None, desc: str | None) -> None:
    p.status, p.receipt, p.result_desc, p.done_at = "paid", (receipt or "")[:30] or None, (desc or "")[:300], now()
    run = db.get(PayrollRun, p.run_id)
    ledger.post(db, p.tenant_id, datetime.now(mpesa.EAT).date(), f"Salary to {p.phone} {run.period:%B %Y} {p.receipt or ''}"
                .strip(), "payroll_b2c", p.id,
                [(ledger.account(db, p.tenant_id, "2150"), p.amount_cents, 0),
                 (ledger.account(db, p.tenant_id, ledger.PAY_ACCOUNT["mpesa"]), 0, p.amount_cents)])


def handle_result(db: Session, body: dict) -> SalaryPayout | None:
    res = body.get("Result") or {}
    p = _find(db, res)
    if p is None:
        return _agent_result(db, res)
    if p is None or p.status in ("paid", "failed"):
        return p  # not ours, or already handled: Safaricom may send the same result twice
    if str(res.get("ResultCode")) == "0":
        params = {i.get("Key"): i.get("Value") for i in
                  (res.get("ResultParameters") or {}).get("ResultParameter", []) if isinstance(i, dict)}
        _paid(db, p, str(params.get("TransactionReceipt") or res.get("TransactionID") or ""), res.get("ResultDesc"))
    else:
        p.status, p.result_desc, p.done_at = "failed", str(res.get("ResultDesc") or "Failed")[:300], now()
    db.flush()
    return p


def handle_timeout(db: Session, body: dict) -> SalaryPayout | None:
    p = _find(db, body.get("Result") or body) or _find_agent(db, body.get("Result") or body)
    if p is not None and p.status == "sent":
        p.status, p.result_desc = "unknown", "Safaricom timed out. Check the M-Pesa statement before paying again."
        db.flush()
    return p


def resolve(db: Session, p: SalaryPayout, outcome: str, receipt: str | None) -> None:
    """Someone checked the M-Pesa statement for a payout whose result never came."""
    if p.status not in ("unknown", "sending"):  # sending: the server stopped between writing it down and asking
        raise PayoutError("Only a payout whose result is unknown can be settled by hand")
    if outcome == "paid":
        if not receipt:
            raise PayoutError("Enter the M-Pesa receipt from the statement")
        _paid(db, p, receipt, "Confirmed from the M-Pesa statement")
    else:
        p.status, p.result_desc, p.done_at = "failed", "Not on the M-Pesa statement", now()


def paid_total(db: Session, run_id: int) -> tuple[int, int]:
    """(cents already paid to phones, payouts still waiting for an answer)."""
    rows = db.scalars(select(SalaryPayout).where(SalaryPayout.run_id == run_id)).all()
    return sum(p.amount_cents for p in rows if p.status == "paid"), sum(1 for p in rows if p.status in OPEN)


def simulated_result(p: SalaryPayout, success: bool = True) -> dict:
    return {"Result": {"ResultType": 0, "ResultCode": 0 if success else 2001,
                       "ResultDesc": "The service request is processed successfully." if success else
                       "The initiator information is invalid.",
                       "OriginatorConversationID": p.originator_id, "ConversationID": p.conversation_id,
                       "TransactionID": "S" + uuid.uuid4().hex[:9].upper(),
                       "ResultParameters": {"ResultParameter": [
                           {"Key": "TransactionAmount", "Value": p.amount_cents / 100},
                           {"Key": "TransactionReceipt", "Value": "S" + uuid.uuid4().hex[:9].upper()},
                           {"Key": "ReceiverPartyPublicName", "Value": f"{p.phone} - Staff"}]}}}


# ----------------------------------------------------------------------------------------- agents' commission

def _find_agent(db: Session, res: dict) -> AgentPayout | None:
    ids = [i for i in (res.get("OriginatorConversationID"), res.get("ConversationID")) if i]
    if not ids:
        return None
    return db.scalar(select(AgentPayout).where(AgentPayout.originator_id.in_(ids) |
                                               AgentPayout.conversation_id.in_(ids)).with_for_update())


def _agent_paid(db: Session, p: AgentPayout, receipt: str | None, desc: str | None) -> None:
    p.status, p.receipt, p.result_desc, p.done_at = "paid", (receipt or "")[:30] or None, (desc or "")[:300], now()
    c = db.get(AgentCommission, p.commission_id)
    c.status, c.paid_on = "paid", datetime.now(mpesa.EAT).date()


def _agent_result(db: Session, res: dict) -> AgentPayout | None:
    p = _find_agent(db, res)
    if p is None or p.status in ("paid", "failed"):
        return p
    if str(res.get("ResultCode")) == "0":
        params = {i.get("Key"): i.get("Value") for i in
                  (res.get("ResultParameters") or {}).get("ResultParameter", []) if isinstance(i, dict)}
        _agent_paid(db, p, str(params.get("TransactionReceipt") or res.get("TransactionID") or ""), res.get("ResultDesc"))
    else:
        p.status, p.result_desc, p.done_at = "failed", str(res.get("ResultDesc") or "Failed")[:300], now()
    db.flush()
    return p


def agent_payout_out(p: AgentPayout) -> dict:
    return {"id": p.id, "commission_id": p.commission_id, "phone": p.phone, "amount_cents": p.amount_cents,
            "status": p.status, "receipt": p.receipt, "result": p.result_desc, "created_at": p.created_at,
            "done_at": p.done_at}


def pay_commission(db: Session, commission_id: int, user_id: int) -> AgentPayout:
    """Send one commission to the agent's phone from Avinaya's shortcode. Written down before the money moves;
    a commission with a payout under way or done cannot be sent again."""
    c = db.get(AgentCommission, commission_id, with_for_update=True)
    if c is None:
        raise PayoutError("Commission not found")
    if c.status == "paid":
        raise PayoutError("This commission is already paid")
    if db.scalar(select(AgentPayout.id).where(AgentPayout.commission_id == c.id, AgentPayout.status != "failed")):
        raise PayoutError("A payment for this commission is already under way: wait for its result")
    keys = keys_for(None, None)  # Avinaya's own B2C account, never a school's
    if get_settings().mpesa_env != "simulate" and keys is None:
        raise PayoutError("Avinaya's M-Pesa B2C account is not set up (ELIMU_MPESA_B2C_*)")
    agent = db.get(PlatformUser, c.agent_id)
    user = db.get(User, agent.user_id) if agent else None
    phone = normalize_phone(user.phone or "") if user else None
    amount = c.amount_cents // 100 * 100  # M-Pesa pays whole shillings
    if not phone:
        raise PayoutError("The agent has no phone number")
    if amount < 100:
        raise PayoutError("Nothing to pay")
    p = AgentPayout(commission_id=c.id, agent_id=c.agent_id, phone=phone, amount_cents=amount,
                    originator_id=f"EBA-{uuid.uuid4().hex}", requested_by=user_id)
    db.add(p)
    db.commit()
    try:
        p.conversation_id, p.originator_id = _request(p, f"ElimuBora commission {c.id}", keys, "BusinessPayment")
        p.status = "sent"
    except PayoutError as exc:
        p.status, p.result_desc, p.done_at = "failed", str(exc)[:300], now()
    except httpx.HTTPError:
        p.status, p.result_desc = "unknown", "No answer from Safaricom. Check the M-Pesa statement."
    db.commit()
    if p.status == "sent" and get_settings().mpesa_env == "simulate":
        _agent_result(db, simulated_result(p)["Result"])
        db.commit()
    return p


def resolve_agent(db: Session, p: AgentPayout, outcome: str, receipt: str | None) -> None:
    if p.status not in ("unknown", "sending"):
        raise PayoutError("Only a payout whose result is unknown can be settled by hand")
    if outcome == "paid":
        if not receipt:
            raise PayoutError("Enter the M-Pesa receipt from the statement")
        _agent_paid(db, p, receipt, "Confirmed from the M-Pesa statement")
    else:
        p.status, p.result_desc, p.done_at = "failed", "Not on the M-Pesa statement", now()
