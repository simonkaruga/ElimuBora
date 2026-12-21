from datetime import date, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..models import (Discount, Enrollment, FeeStructure, Invoice, InvoiceLine, Learner, LearnerOptionalItem,
                      Term)
from . import balances, etims, ledger
from ..util import next_number


def _invoice_number(db: Session, tenant_id: int) -> str:
    return f"INV-{next_number(db, tenant_id, 'invoice'):06d}"


def create_invoice(db: Session, tenant_id: int, learner_id: int, lines: list[tuple[int | None, str, int]],
                   kind: str, term_id: int | None = None, issued_on: date | None = None,
                   due_on: date | None = None, memo: str | None = None) -> Invoice:
    issued_on = issued_on or date.today()
    inv = Invoice(tenant_id=tenant_id, learner_id=learner_id, term_id=term_id, kind=kind, memo=memo,
                  number=_invoice_number(db, tenant_id), issued_on=issued_on,
                  due_on=due_on or issued_on + timedelta(days=14))
    for vh_id, desc, amt in lines:
        inv.lines.append(InvoiceLine(tenant_id=tenant_id, vote_head_id=vh_id, description=desc, amount_cents=amt))
    inv.total_cents = sum(a for _, _, a in lines)
    db.add(inv)
    db.flush()
    ledger.post_invoice(db, inv)
    balances.reallocate(db, learner_id)
    etims.queue_invoice(db, inv)
    return inv


def _route_fee(db: Session, learner_id: int) -> int | None:
    from ..models import LearnerRoute, Route, RouteStop
    lr = db.scalar(select(LearnerRoute).where(LearnerRoute.learner_id == learner_id))
    if lr is None:
        return None
    stop = db.get(RouteStop, lr.stop_id) if lr.stop_id else None
    if stop is not None and stop.fee_cents is not None:
        return stop.fee_cents
    route = db.get(Route, lr.route_id)
    return route.term_fee_cents or None


def term_lines(db: Session, learner: Learner, structure: FeeStructure, term_id: int) -> list[tuple]:
    optional = set(db.scalars(select(LearnerOptionalItem.vote_head_id).where(
        LearnerOptionalItem.learner_id == learner.id)))
    lines = []
    transport_fee = _route_fee(db, learner.id)
    for item in structure.items:
        if item.vote_head.is_optional and item.vote_head_id not in optional:
            continue
        amount = item.amount_cents
        if item.vote_head.code == "TRN" and transport_fee is not None:
            amount = transport_fee  # the learner's route/stop decides the transport charge
        lines.append((item.vote_head_id, item.vote_head.name, amount))
    if transport_fee and not any(i.vote_head.code == "TRN" for i in structure.items):
        from ..models import VoteHead
        trn = db.scalar(select(VoteHead).where(VoteHead.tenant_id == learner.tenant_id, VoteHead.code == "TRN"))
        if trn is not None:
            lines.append((trn.id, trn.name, transport_fee))
    gross = sum(a for _, _, a in lines)
    discounts = db.scalars(select(Discount).where(
        Discount.learner_id == learner.id, Discount.is_active,
        (Discount.term_id.is_(None)) | (Discount.term_id == term_id)))
    for d in discounts:
        base = gross if d.vote_head_id is None else sum(a for v, _, a in lines if v == d.vote_head_id)
        amt = d.amount_cents if d.amount_cents else round(base * (d.percent or 0) / 100)
        amt = min(amt, base)
        if amt > 0:
            lines.append((d.vote_head_id, f"Less: {d.name}", -amt))
    return lines


def generate_term_invoices(db: Session, tenant_id: int, term_id: int, grade_id: int | None = None) -> dict:
    """Bill every active learner for the term. Safe to run again: learners already billed are skipped."""
    # two people (or a double click) generating at once: the second waits, then finds everyone billed
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"invoice:{tenant_id}:{term_id}"})
    term = db.get(Term, term_id)
    structures = {s.grade_id: s for s in db.scalars(
        select(FeeStructure).where(FeeStructure.tenant_id == tenant_id, FeeStructure.term_id == term_id))}
    q = select(Learner).where(Learner.tenant_id == tenant_id, Learner.status == "active")
    if grade_id:
        q = q.where(Learner.grade_id == grade_id)
    already = set(db.scalars(select(Invoice.learner_id).where(
        Invoice.tenant_id == tenant_id, Invoice.term_id == term_id, Invoice.kind == "term",
        Invoice.status == "open")))
    created = skipped = no_structure = 0
    for learner in db.scalars(q):
        if learner.id in already:
            skipped += 1
            continue
        structure = structures.get(learner.grade_id)
        if structure is None:
            no_structure += 1
            continue
        if db.scalar(select(Enrollment.id).where(Enrollment.learner_id == learner.id,
                                                 Enrollment.term_id == term_id)) is None:
            db.add(Enrollment(tenant_id=tenant_id, learner_id=learner.id, term_id=term_id,
                              grade_id=learner.grade_id, stream_id=learner.stream_id))
        lines = term_lines(db, learner, structure, term_id)
        if not lines:
            continue
        create_invoice(db, tenant_id, learner.id, lines, "term", term_id=term_id, issued_on=term.start_date,
                       due_on=term.start_date + timedelta(days=14), memo=f"{structure.name}")
        created += 1
    return {"created": created, "skipped_already_billed": skipped, "skipped_no_fee_structure": no_structure}


def void_invoice(db: Session, invoice: Invoice, reason: str) -> None:
    invoice.status = "void"
    invoice.memo = f"{invoice.memo or ''} [VOID: {reason}]".strip()
    ledger.reverse(db, invoice.tenant_id, "invoice", invoice.id, date.today(), f"Void invoice {invoice.number}")
    balances.reallocate(db, invoice.learner_id)
    etims.queue_credit(db, invoice)
