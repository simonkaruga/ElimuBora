"""Recording, matching, voiding and refunding payments from every channel."""
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Learner, Payment, Tenant
from ..util import audit, kes, next_number, normalize_phone, normalize_ref, now
from . import balances, ledger, messaging


class PaymentError(ValueError):
    pass


class PocketMoney(PaymentError):
    """This M-Pesa code is already in the books as pocket money."""


def find_learner_by_ref(db: Session, tenant_id: int, bill_ref: str | None) -> Learner | None:
    """Exact admission-number match after normalising typos like 'adm 0123' or '123/'.

    Only an unambiguous exact match is auto-applied; anything fuzzier goes to the exceptions queue
    where the bursar confirms a suggestion (people decide about money).
    """
    key = normalize_ref(bill_ref)
    if not key:
        return None
    direct = db.scalars(select(Learner).where(Learner.tenant_id == tenant_id,
                                              func.upper(Learner.admission_no) == str(bill_ref).strip().upper())).all()
    if len(direct) == 1:
        return direct[0]
    learners = db.scalars(select(Learner).where(Learner.tenant_id == tenant_id)).all()
    hits = [l for l in learners if normalize_ref(l.admission_no) == key]
    return hits[0] if len(hits) == 1 else None


def record(db: Session, tenant_id: int, *, amount_cents: int, method: str, learner_id: int | None = None,
           reference: str | None = None, bill_ref: str | None = None, payer_name: str | None = None,
           payer_phone: str | None = None, received_at: datetime | None = None, raw: dict | None = None,
           user_id: int | None = None, notes: str | None = None, in_kind_description: str | None = None,
           match_source: str | None = None, notify: bool = True, after_void: bool = False) -> tuple[Payment, bool]:
    """Returns (payment, created). Idempotent on (method, reference): a repeated callback is a no-op.
    after_void: a person is recording again money whose first receipt was voided (it went to the wrong learner).
    Callbacks and statement imports never do, or a voided receipt would come back with the next statement."""
    if amount_cents <= 0:
        raise PaymentError("Amount must be positive")
    reference = (reference or "").strip() or None
    if reference:
        existing = db.scalar(select(Payment).where(Payment.tenant_id == tenant_id, Payment.method == method,
                                                   Payment.reference == reference)
                             .order_by((Payment.status == "voided")).limit(1))  # a live one first
        if existing and not (after_void and existing.status == "voided"):
            return existing, False
        if method == "mpesa":
            from . import wallet
            t = wallet.find_mpesa(db, tenant_id, reference)
            if t:
                who = db.get(Learner, t.learner_id)
                raise PocketMoney(f"{reference} was already received as pocket money for {who.full_name}")
    if learner_id is None and bill_ref:
        learner = find_learner_by_ref(db, tenant_id, bill_ref)
        if learner:
            learner_id, match_source = learner.id, "auto"
    p = Payment(tenant_id=tenant_id, learner_id=learner_id, method=method, amount_cents=amount_cents,
                reference=reference, bill_ref=bill_ref, payer_name=payer_name,
                payer_phone=normalize_phone(payer_phone) or payer_phone, received_at=received_at or now(),
                raw_payload=raw, created_by=user_id, notes=notes, in_kind_description=in_kind_description,
                status="matched" if learner_id else "unmatched",
                match_source=(match_source or "manual") if learner_id else None,
                receipt_no=f"RCT-{next_number(db, tenant_id, 'receipt'):06d}")
    db.add(p)
    db.flush()
    ledger.post_payment(db, p)
    if learner_id:
        balances.reallocate(db, learner_id)
        if notify:
            send_receipt_sms(db, p)
    audit(db, tenant_id, user_id, "payment.recorded", "payment", p.id, method=method, amount_cents=amount_cents,
          reference=reference, learner_id=learner_id)
    return p, True


def assign(db: Session, payment: Payment, learner_id: int, user_id: int | None, source: str = "manual") -> Payment:
    if payment.status != "unmatched":
        raise PaymentError("Only unmatched payments can be assigned")
    payment.learner_id = learner_id
    payment.status = "matched"
    payment.match_source = source
    db.flush()
    ledger.post_suspense_release(db, payment)
    balances.reallocate(db, learner_id)
    send_receipt_sms(db, payment)
    audit(db, payment.tenant_id, user_id, "payment.assigned", "payment", payment.id,
          learner_id=learner_id, source=source)
    return payment


def void(db: Session, payment: Payment, reason: str, user_id: int | None) -> Payment:
    if payment.status == "voided":
        raise PaymentError("Already voided")
    if not reason.strip():
        raise PaymentError("A reason is required to void a receipt")
    payment.status = "voided"
    payment.void_reason = reason
    payment.voided_at = now()
    ledger.reverse(db, payment.tenant_id, "payment", payment.id, date.today(), f"Void {payment.receipt_no}: {reason}")
    if payment.learner_id:
        balances.reallocate(db, payment.learner_id)
    audit(db, payment.tenant_id, user_id, "payment.voided", "payment", payment.id, reason=reason)
    return payment


def refund(db: Session, tenant_id: int, learner_id: int, amount_cents: int, method: str, reference: str | None,
           reason: str, user_id: int | None) -> Payment:
    credit = -balances.balance(db, learner_id)
    if amount_cents <= 0 or amount_cents > credit:
        raise PaymentError(f"Refund must be between 1 and the learner's credit of {kes(max(credit, 0))}")
    p = Payment(tenant_id=tenant_id, learner_id=learner_id, kind="refund", method=method,
                amount_cents=-amount_cents, reference=reference, status="matched", match_source="manual",
                notes=reason, created_by=user_id, received_at=now(),
                receipt_no=f"RFD-{next_number(db, tenant_id, 'refund'):06d}")
    db.add(p)
    db.flush()
    ledger.post_payment(db, p)
    balances.reallocate(db, learner_id)
    audit(db, tenant_id, user_id, "payment.refunded", "payment", p.id, amount_cents=amount_cents, reason=reason)
    return p


def send_receipt_sms(db: Session, p: Payment) -> None:
    learner = db.get(Learner, p.learner_id)
    tenant = db.get(Tenant, p.tenant_id)
    bal = balances.balance(db, learner.id)
    bal_txt = f"Balance {kes(bal)}" if bal > 0 else (f"Credit {kes(-bal)}" if bal < 0 else "Fully paid")
    body = (f"{tenant.name}: received {kes(p.amount_cents)} for {learner.first_name} {learner.last_name} "
            f"({learner.admission_no}). Receipt {p.receipt_no}. {bal_txt}. Thank you.")
    phones = messaging.guardian_phones(db, learner.id, primary_only=True)
    if p.payer_phone and normalize_phone(p.payer_phone) and normalize_phone(p.payer_phone) not in phones:
        phones.append(normalize_phone(p.payer_phone))
    for phone in phones:
        messaging.send(db, p.tenant_id, phone, body, kind="receipt", learner_id=learner.id)
