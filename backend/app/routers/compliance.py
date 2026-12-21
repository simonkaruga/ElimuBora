from datetime import date, timedelta

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..deps import ADMIN, FINANCE, Ctx, require, require_duty
from ..models import CapitationRate, CapitationReceipt, Learner, PendingBill, Term, VoteHead
from ..services import balances, kemis

router = APIRouter(prefix="/api/compliance", tags=["compliance"])


# ---------------------------------------------------------------- KEMIS register

@router.get("/kemis/report")
def kemis_report(ctx: Ctx = Depends(require_duty((*ADMIN, "deputy"), "office"))):
    return kemis.report(ctx.db, ctx.tenant)


@router.get("/kemis/export.csv")
def kemis_export(include_errors: bool = False, ctx: Ctx = Depends(require_duty((*ADMIN, "deputy"), "office"))):
    data = kemis.export_csv(ctx.db, ctx.tenant, only_ready=not include_errors)
    return StreamingResponse(iter([data]), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename=kemis-{ctx.tenant.slug}.csv"})


# ---------------------------------------------------------------- capitation

class RateIn(BaseModel):
    term_id: int
    rates: list[dict]  # [{vote_head_id, amount_per_learner_cents}]


@router.put("/capitation/rates")
def set_rates(body: RateIn, ctx: Ctx = Depends(require(*FINANCE))):
    ctx.get(Term, body.term_id)
    for r in body.rates:
        ctx.get(VoteHead, int(r["vote_head_id"]))
        row = ctx.db.scalar(select(CapitationRate).where(CapitationRate.tenant_id == ctx.tenant_id,
                                                         CapitationRate.term_id == body.term_id,
                                                         CapitationRate.vote_head_id == int(r["vote_head_id"])))
        amt = int(r.get("amount_per_learner_cents") or 0)
        if row is None and amt:
            ctx.db.add(CapitationRate(tenant_id=ctx.tenant_id, term_id=body.term_id,
                                      vote_head_id=int(r["vote_head_id"]), amount_per_learner_cents=amt))
        elif row is not None:
            if amt:
                row.amount_per_learner_cents = amt
            else:
                ctx.db.delete(row)
    ctx.db.commit()
    return {"ok": True}


class CapReceiptIn(BaseModel):
    term_id: int
    vote_head_id: int
    amount_cents: int = Field(gt=0)
    received_on: date
    reference: str | None = None


@router.post("/capitation/receipts")
def add_cap_receipt(body: CapReceiptIn, ctx: Ctx = Depends(require(*FINANCE))):
    ctx.get(Term, body.term_id), ctx.get(VoteHead, body.vote_head_id)
    r = CapitationReceipt(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(r)
    ctx.db.commit()
    return {"id": r.id}


@router.get("/capitation")
def capitation(term_id: int, ctx: Ctx = Depends(require(*FINANCE, "deputy"))):
    """Expected (eligible learners × rate) vs received, per vote head."""
    ctx.get(Term, term_id)
    eligible = ctx.db.scalar(select(func.count()).where(
        Learner.tenant_id == ctx.tenant_id, Learner.status == "active", Learner.is_capitation_eligible)) or 0
    eligible_with_upi = ctx.db.scalar(select(func.count()).where(
        Learner.tenant_id == ctx.tenant_id, Learner.status == "active", Learner.is_capitation_eligible,
        Learner.upi.is_not(None), Learner.upi != "")) or 0
    rates = {r.vote_head_id: r.amount_per_learner_cents for r in ctx.db.scalars(
        select(CapitationRate).where(CapitationRate.tenant_id == ctx.tenant_id, CapitationRate.term_id == term_id))}
    received = dict(ctx.db.execute(select(CapitationReceipt.vote_head_id, func.sum(CapitationReceipt.amount_cents))
                                   .where(CapitationReceipt.tenant_id == ctx.tenant_id,
                                          CapitationReceipt.term_id == term_id)
                                   .group_by(CapitationReceipt.vote_head_id)).all())
    rows = []
    for vh in ctx.db.scalars(select(VoteHead).where(VoteHead.tenant_id == ctx.tenant_id).order_by(VoteHead.priority)):
        rate = rates.get(vh.id, 0)
        got = int(received.get(vh.id, 0))
        if not rate and not got:
            continue
        expected = rate * eligible
        rows.append({"vote_head_id": vh.id, "vote_head": vh.name, "rate_cents": rate, "expected_cents": expected,
                     "received_cents": got, "shortfall_cents": expected - got})
    receipts = [{"id": r.id, "vote_head_id": r.vote_head_id, "amount_cents": r.amount_cents,
                 "received_on": r.received_on, "reference": r.reference}
                for r in ctx.db.scalars(select(CapitationReceipt).where(
                    CapitationReceipt.tenant_id == ctx.tenant_id, CapitationReceipt.term_id == term_id)
                    .order_by(CapitationReceipt.received_on))]
    exp = sum(r["expected_cents"] for r in rows)
    got = sum(r["received_cents"] for r in rows)
    return {"eligible_learners": eligible, "eligible_with_upi": eligible_with_upi,
            "at_risk_learners": eligible - eligible_with_upi, "rate_per_learner_cents": sum(rates.values()),
            "expected_cents": exp, "received_cents": got, "shortfall_cents": exp - got,
            "percent_received": round(got / exp * 100, 1) if exp else None, "vote_heads": rows, "receipts": receipts}


# ---------------------------------------------------------------- pending bills and cash flow

class BillIn(BaseModel):
    supplier: str
    description: str
    amount_cents: int = Field(gt=0)
    due_on: date | None = None
    vote_head_id: int | None = None


@router.post("/bills")
def add_bill(body: BillIn, ctx: Ctx = Depends(require(*FINANCE))):
    b = PendingBill(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(b)
    ctx.db.commit()
    return {"id": b.id}


@router.get("/bills")
def list_bills(status: str | None = "unpaid", ctx: Ctx = Depends(require(*FINANCE))):
    q = select(PendingBill).where(PendingBill.tenant_id == ctx.tenant_id)
    if status:
        q = q.where(PendingBill.status == status)
    today = date.today()
    return [{"id": b.id, "supplier": b.supplier, "description": b.description, "amount_cents": b.amount_cents,
             "due_on": b.due_on, "status": b.status, "vote_head_id": b.vote_head_id,
             "age_days": (today - b.created_at.date()).days, "overdue": bool(b.due_on and b.due_on < today)}
            for b in ctx.db.scalars(q.order_by(PendingBill.due_on.nulls_last()))]


@router.post("/bills/{bill_id}/paid")
def mark_bill_paid(bill_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    b = ctx.get(PendingBill, bill_id)
    b.status = "paid"
    ctx.db.commit()
    return {"ok": True}


@router.get("/cashflow")
def cashflow(weeks: int = 8, ctx: Ctx = Depends(require(*FINANCE))):
    """A simple forward view: fees likely to come in (outstanding × recent collection rate), capitation still
    owed for the current term, and pending bills falling due, week by week."""
    from ..models import Invoice, Payment
    today = date.today()
    weeks = max(1, min(weeks, 26))
    outstanding = sum(v for v in balances.balances_for(ctx.db, ctx.tenant_id).values() if v > 0)
    since = today - timedelta(days=28)
    collected_4w = ctx.db.scalar(select(func.coalesce(func.sum(Payment.amount_cents), 0)).where(
        Payment.tenant_id == ctx.tenant_id, Payment.status == "matched", Payment.amount_cents > 0,
        func.date(Payment.received_at) >= since)) or 0
    weekly_fees = int(collected_4w) // 4
    term = ctx.db.scalar(select(Term).where(Term.tenant_id == ctx.tenant_id, Term.is_current))
    cap_owed = 0
    if term:
        cap = capitation(term.id, ctx)
        cap_owed = max(cap["shortfall_cents"], 0)
    from ..models import SupplierBill
    from ..services import ledger
    # (amount, due date): informal pending bills plus supplier bills entered in accounting
    bills = [(b.amount_cents, b.due_on) for b in ctx.db.scalars(select(PendingBill).where(
        PendingBill.tenant_id == ctx.tenant_id, PendingBill.status == "unpaid"))]
    bills += [(b.amount_cents - b.paid_cents, b.due_on) for b in ctx.db.scalars(select(SupplierBill).where(
        SupplierBill.tenant_id == ctx.tenant_id, SupplierBill.status.in_(("unpaid", "part_paid"))))]
    cash_now = sum(ledger.balance_of(ctx.db, ctx.tenant_id, c) for c in ("1000", "1005", "1010", "1020"))
    rows, remaining, running = [], outstanding, cash_now
    for w in range(weeks):
        start, end = today + timedelta(days=7 * w), today + timedelta(days=7 * w + 6)
        fees = min(weekly_fees, remaining)
        remaining -= fees
        due = sum(a for a, d in bills if d and start <= d <= end) + (
            sum(a for a, d in bills if (not d or d < today)) if w == 0 else 0)
        running += fees - due
        rows.append({"week_start": start, "expected_fees_cents": fees, "bills_due_cents": due,
                     "net_cents": fees - due, "closing_cash_cents": running})
    invoiced = ctx.db.scalar(select(func.coalesce(func.sum(Invoice.total_cents), 0)).where(
        Invoice.tenant_id == ctx.tenant_id, Invoice.status == "open")) or 0
    return {"outstanding_fees_cents": outstanding, "weekly_collection_rate_cents": weekly_fees,
            "capitation_owed_cents": cap_owed, "pending_bills_cents": sum(a for a, _ in bills),
            "cash_now_cents": cash_now,
            "lifetime_invoiced_cents": int(invoiced), "weeks": rows}
