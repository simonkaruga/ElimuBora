"""Pocket money: the balance held for a learner, and deposits from the office or straight from M-Pesa."""
from datetime import date

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..models import Learner, Payment, Tenant, WalletTxn
from ..util import audit, kes
from . import billing, ledger, messaging, payments

PREFIX = "PM"  # paybill account "PM" + admission number means pocket money, not fees


def balance(db: Session, learner_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(WalletTxn.amount_cents), 0)).where(
        WalletTxn.learner_id == learner_id)) or 0)


def account_ref(learner: Learner) -> str:
    return f"{PREFIX}{learner.admission_no}"


def learner_for_ref(db: Session, tenant_id: int, bill_ref: str | None) -> Learner | None:
    """The learner when a paybill account number means pocket money ('PM123', 'pm 123'). An admission number that
    itself starts with PM is fees, as before."""
    ref = (bill_ref or "").strip()
    if not ref.upper().startswith(PREFIX) or payments.find_learner_by_ref(db, tenant_id, ref):
        return None
    if not billing.allows(db.get(Tenant, tenant_id), "operations"):
        return None
    return payments.find_learner_by_ref(db, tenant_id, ref[len(PREFIX):].lstrip(" -/."))


def one_at_a_time(db: Session, tenant_id: int, reference: str) -> None:
    """Safaricom reports one payment twice, as the prompt's result and as a paybill payment, perhaps in the same
    second. Whoever comes second waits here until the first is saved, then finds it."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"mpesa:{tenant_id}:{reference}"})


def find_mpesa(db: Session, tenant_id: int, reference: str | None) -> WalletTxn | None:
    if not reference:
        return None
    return db.scalar(select(WalletTxn).where(WalletTxn.tenant_id == tenant_id, WalletTxn.method == "mpesa",
                                             WalletTxn.kind == "deposit", WalletTxn.reference == reference))


def deposit(db: Session, learner: Learner, amount_cents: int, method: str, reference: str | None = None,
            note: str | None = None, user_id: int | None = None, notify: bool = True) -> WalletTxn:
    """Dr cash or M-Pesa, Cr pocket money held for learners."""
    tenant_id, today = learner.tenant_id, date.today()
    t = WalletTxn(tenant_id=tenant_id, learner_id=learner.id, kind="deposit", amount_cents=amount_cents, method=method,
                  reference=reference, note=note, txn_date=today, created_by=user_id)
    db.add(t)
    db.flush()
    ledger.post(db, tenant_id, today, f"Pocket money deposit: {learner.full_name}", "wallet", t.id,
                [(ledger.account(db, tenant_id, ledger.PAY_ACCOUNT[method]), amount_cents, 0),
                 (ledger.account(db, tenant_id, "2300"), 0, amount_cents)])
    if notify:
        school = db.get(Tenant, tenant_id).name
        for phone in messaging.guardian_phones(db, learner.id, primary_only=True):
            messaging.send(db, tenant_id, phone, f"{school}: {kes(amount_cents)} pocket money received for "
                                                 f"{learner.first_name}. Balance {kes(balance(db, learner.id))}.",
                           kind="wallet", learner_id=learner.id)
    return t


def from_mpesa(db: Session, learner: Learner, amount_cents: int, reference: str, note: str | None = None,
               user_id: int | None = None, notify: bool = True, certain: bool = False) -> tuple[WalletTxn, bool]:
    """Returns (deposit, created). One deposit per M-Pesa code, whichever way and however often it is reported.
    certain: Safaricom itself says this code is a top-up, so even a fee receipt made from it is wrong."""
    one_at_a_time(db, learner.tenant_id, reference)
    existing = find_mpesa(db, learner.tenant_id, reference)
    if existing:
        return existing, False
    p = db.scalar(select(Payment).where(Payment.tenant_id == learner.tenant_id, Payment.method == "mpesa",
                                        Payment.reference == reference)
                  .order_by(Payment.status == "voided").limit(1))  # a live receipt first
    if p is not None and p.status != "voided":
        # it came in as a paybill payment first: the same money must not count twice
        if not certain and p.status != "unmatched":
            raise payments.PaymentError(f"{reference} was already receipted for fees as {p.receipt_no}")
        if not certain and p.amount_cents != amount_cents:
            raise payments.PaymentError(f"{reference} was for {kes(p.amount_cents)}")
        payments.void(db, p, "Pocket money top-up, not fees", user_id)
    t = deposit(db, learner, amount_cents, "mpesa", reference, note, user_id, notify)
    audit(db, learner.tenant_id, user_id, "wallet.topup", "learner", learner.id, amount_cents=amount_cents,
          reference=reference)
    return t, True
