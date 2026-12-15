"""Learner balances and allocation of payments to invoice lines / vote heads.

Allocation is derived data: it is rebuilt for a learner whenever their invoices or payments change.
Order: oldest invoice first (arrears first), then vote-head priority inside each invoice.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..models import Invoice, InvoiceLine, Payment, PaymentAllocation, VoteHead


@dataclass
class Bucket:
    invoice_id: int
    vote_head_id: int | None
    due_on: date
    amount: int
    paid: int = 0

    @property
    def outstanding(self) -> int:
        return self.amount - self.paid


@dataclass
class LearnerPosition:
    invoiced: int = 0
    paid: int = 0
    buckets: list[Bucket] = field(default_factory=list)

    @property
    def balance(self) -> int:
        return self.invoiced - self.paid


def _build_buckets(rows) -> list[Bucket]:
    rows = sorted(rows, key=lambda r: (r[1], r[0], r[4], r[3] or 0))
    buckets, credit = [], 0
    for inv_id, _issued, due, vh_id, _prio, amt in rows:
        amt = int(amt)
        if amt > 0:
            buckets.append(Bucket(inv_id, vh_id, due, amt))
        else:
            credit += -amt  # a discount bigger than its vote head spills over to the rest
    for b in buckets:  # apply spilled discount credit oldest-first
        take = min(credit, b.outstanding)
        b.amount -= take
        credit -= take
    return [b for b in buckets if b.amount > 0]


def _bucket_rows(db: Session, learner_filter):
    return db.execute(
        select(Invoice.learner_id, Invoice.id, Invoice.issued_on, Invoice.due_on, InvoiceLine.vote_head_id,
               func.coalesce(VoteHead.priority, 999), func.sum(InvoiceLine.amount_cents))
        .join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
        .outerjoin(VoteHead, VoteHead.id == InvoiceLine.vote_head_id)
        .where(learner_filter, Invoice.status == "open")
        .group_by(Invoice.learner_id, Invoice.id, Invoice.issued_on, Invoice.due_on, InvoiceLine.vote_head_id,
                  VoteHead.priority)).all()


def _buckets(db: Session, learner_id: int) -> list[Bucket]:
    return _build_buckets([r[1:] for r in _bucket_rows(db, Invoice.learner_id == learner_id)])


def positions_for(db: Session, tenant_id: int, learner_ids: list[int]) -> dict[int, LearnerPosition]:
    """Positions (balance plus per-vote-head buckets) for many learners in three queries."""
    if not learner_ids:
        return {}
    ids = list(learner_ids)
    grouped: dict[int, list] = defaultdict(list)
    for r in _bucket_rows(db, Invoice.learner_id.in_(ids)):
        grouped[r[0]].append(r[1:])
    bals = balances_for(db, tenant_id, ids)
    alloc = db.execute(
        select(Payment.learner_id, PaymentAllocation.invoice_id, PaymentAllocation.vote_head_id,
               func.sum(PaymentAllocation.amount_cents))
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .where(Payment.learner_id.in_(ids), Payment.status == "matched")
        .group_by(Payment.learner_id, PaymentAllocation.invoice_id, PaymentAllocation.vote_head_id)).all()
    paid_map = {(lid, i, v): int(a) for lid, i, v, a in alloc}
    out = {}
    for lid in ids:
        buckets = _build_buckets(grouped.get(lid, []))
        for b in buckets:
            b.paid = paid_map.get((lid, b.invoice_id, b.vote_head_id), 0)
        pos = LearnerPosition(buckets=buckets)
        pos.invoiced, pos.paid = bals.get(lid, 0), 0  # balance is what callers need; see position() for totals
        out[lid] = pos
    return out


def position(db: Session, learner_id: int) -> LearnerPosition:
    buckets = _buckets(db, learner_id)
    invoiced = db.scalar(
        select(func.coalesce(func.sum(Invoice.total_cents), 0))
        .where(Invoice.learner_id == learner_id, Invoice.status == "open")) or 0
    paid = db.scalar(
        select(func.coalesce(func.sum(Payment.amount_cents), 0))
        .where(Payment.learner_id == learner_id, Payment.status == "matched")) or 0
    pos = LearnerPosition(invoiced=int(invoiced), paid=int(paid), buckets=buckets)
    alloc = db.execute(
        select(PaymentAllocation.invoice_id, PaymentAllocation.vote_head_id, func.sum(PaymentAllocation.amount_cents))
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .where(Payment.learner_id == learner_id, Payment.status == "matched")
        .group_by(PaymentAllocation.invoice_id, PaymentAllocation.vote_head_id)).all()
    paid_map = {(i, v): int(a) for i, v, a in alloc}
    for b in buckets:
        b.paid = paid_map.get((b.invoice_id, b.vote_head_id), 0)
    return pos


def balance(db: Session, learner_id: int) -> int:
    return position(db, learner_id).balance


def balances_for(db: Session, tenant_id: int, learner_ids: list[int] | None = None) -> dict[int, int]:
    """Balances for many learners in two queries."""
    inv = select(Invoice.learner_id, func.sum(Invoice.total_cents)).where(
        Invoice.tenant_id == tenant_id, Invoice.status == "open").group_by(Invoice.learner_id)
    pay = select(Payment.learner_id, func.sum(Payment.amount_cents)).where(
        Payment.tenant_id == tenant_id, Payment.status == "matched",
        Payment.learner_id.is_not(None)).group_by(Payment.learner_id)
    if learner_ids is not None:
        inv = inv.where(Invoice.learner_id.in_(learner_ids))
        pay = pay.where(Payment.learner_id.in_(learner_ids))
    out: dict[int, int] = defaultdict(int)
    for lid, amt in db.execute(inv):
        out[lid] += int(amt)
    for lid, amt in db.execute(pay):
        out[lid] -= int(amt)
    return out


def reallocate(db: Session, learner_id: int) -> None:
    payments = db.scalars(
        select(Payment).where(Payment.learner_id == learner_id, Payment.status == "matched")
        .order_by(Payment.received_at, Payment.id)).all()
    pay_ids = [p.id for p in payments]
    if pay_ids:
        db.execute(delete(PaymentAllocation).where(PaymentAllocation.payment_id.in_(pay_ids)))
    buckets = _buckets(db, learner_id)
    # Refunds consume credit; net them against the latest receipts so allocations stay non-negative.
    pool = [[p, p.amount_cents] for p in payments if p.amount_cents > 0]
    refunds = -sum(p.amount_cents for p in payments if p.amount_cents < 0)
    for item in reversed(pool):
        take = min(refunds, item[1])
        item[1] -= take
        refunds -= take
    i = 0
    for p, available in pool:
        while available > 0 and i < len(buckets):
            b = buckets[i]
            take = min(available, b.outstanding)
            if take > 0:
                db.add(PaymentAllocation(tenant_id=p.tenant_id, payment_id=p.id, invoice_id=b.invoice_id,
                                         vote_head_id=b.vote_head_id, amount_cents=take))
                b.paid += take
                available -= take
            if b.outstanding <= 0:
                i += 1
    db.flush()


def ageing_bucket(days_overdue: int) -> str:
    if days_overdue <= 0:
        return "current"
    if days_overdue <= 30:
        return "1_30"
    if days_overdue <= 90:
        return "31_90"
    if days_overdue <= 365:
        return "91_365"
    return "over_365"


AGEING_KEYS = ["current", "1_30", "31_90", "91_365", "over_365"]

__all__ = ["position", "positions_for", "balance", "balances_for", "reallocate", "ageing_bucket", "AGEING_KEYS"]
