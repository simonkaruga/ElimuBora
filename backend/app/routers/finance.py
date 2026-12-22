import csv
import io
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..deps import FINANCE, STAFF, Ctx, require
from ..models import (Account, Grade, Invoice, JournalEntry, JournalLine, Learner, Payment, PaymentAllocation,
                      PaymentPlan, PaymentPlanInstalment, Pledge, Term, VoteHead)
from ..services import balances, invoicing, jobs, ledger, matching, messaging, payments, wallet
from ..services.importer import _date, _money
from ..util import audit, kes

router = APIRouter(prefix="/api/finance", tags=["finance"])


def _err(exc: Exception):
    raise HTTPException(422, str(exc))


# ------------------------------------------------------------------ invoices

def invoice_out(inv: Invoice, learner: Learner | None = None) -> dict:
    return {"id": inv.id, "number": inv.number, "learner_id": inv.learner_id,
            "learner": learner.full_name if learner else None,
            "admission_no": learner.admission_no if learner else None,
            "term": f"{inv.term.name} {inv.term.academic_year.year}" if inv.term else None, "kind": inv.kind,
            "issued_on": inv.issued_on, "due_on": inv.due_on, "total_cents": inv.total_cents, "status": inv.status,
            "memo": inv.memo, "lines": [{"vote_head_id": l.vote_head_id, "description": l.description,
                                         "amount_cents": l.amount_cents} for l in inv.lines]}


class GenerateIn(BaseModel):
    term_id: int
    grade_id: int | None = None


@router.post("/invoices/generate")
def generate_invoices(body: GenerateIn, ctx: Ctx = Depends(require(*FINANCE))):
    ctx.get(Term, body.term_id)
    if body.grade_id:
        ctx.get(Grade, body.grade_id)
    size = ctx.db.scalar(select(func.count(Learner.id)).where(
        Learner.tenant_id == ctx.tenant_id, Learner.status == "active",
        *([Learner.grade_id == body.grade_id] if body.grade_id else [])))
    if queued := jobs.maybe_queue(ctx, "invoices.generate", body, size):
        return queued
    result = invoicing.generate_term_invoices(ctx.db, ctx.tenant_id, body.term_id, body.grade_id)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "invoices.generated", "term", body.term_id, **result)
    ctx.db.commit()
    return result


@router.get("/invoices")
def list_invoices(term_id: int | None = None, learner_id: int | None = None, status: str | None = None,
                  limit: int = 100, offset: int = 0, ctx: Ctx = Depends(require(*STAFF))):
    q = select(Invoice, Learner).join(Learner, Learner.id == Invoice.learner_id).where(
        Invoice.tenant_id == ctx.tenant_id)
    if term_id:
        q = q.where(Invoice.term_id == term_id)
    if learner_id:
        q = q.where(Invoice.learner_id == learner_id)
    if status:
        q = q.where(Invoice.status == status)
    total = ctx.db.scalar(select(func.count()).select_from(q.subquery()))
    rows = ctx.db.execute(q.order_by(Invoice.id.desc()).limit(min(limit, 500)).offset(offset)).all()
    return {"total": total, "items": [invoice_out(i, l) for i, l in rows]}


class AdhocLine(BaseModel):
    vote_head_id: int | None = None
    description: str
    amount_cents: int


class AdhocIn(BaseModel):
    learner_id: int
    term_id: int | None = None
    lines: list[AdhocLine] = Field(min_length=1)
    memo: str | None = None
    kind: str = Field("adhoc", pattern="^(adhoc|opening_balance)$")


@router.post("/invoices")
def create_adhoc_invoice(body: AdhocIn, ctx: Ctx = Depends(require(*FINANCE))):
    l = ctx.get(Learner, body.learner_id)
    for ln in body.lines:
        if ln.vote_head_id:
            ctx.get(VoteHead, ln.vote_head_id)
    inv = invoicing.create_invoice(ctx.db, ctx.tenant_id, l.id,
                                   [(x.vote_head_id, x.description, x.amount_cents) for x in body.lines],
                                   body.kind, term_id=body.term_id, memo=body.memo)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "invoice.created", "invoice", inv.id, total=inv.total_cents)
    ctx.db.commit()
    return invoice_out(inv, l)


class VoidIn(BaseModel):
    reason: str = Field(min_length=3)


@router.post("/invoices/{invoice_id}/void")
def void_invoice(invoice_id: int, body: VoidIn, ctx: Ctx = Depends(require("director", "principal", "bursar"))):
    inv = ctx.get(Invoice, invoice_id)
    if inv.status == "void":
        raise HTTPException(409, "Already void")
    invoicing.void_invoice(ctx.db, inv, body.reason)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "invoice.voided", "invoice", inv.id, reason=body.reason)
    ctx.db.commit()
    return invoice_out(inv)


# ------------------------------------------------------------------ payments

def payment_out(p: Payment) -> dict:
    l = p.learner
    return {"id": p.id, "receipt_no": p.receipt_no, "kind": p.kind, "method": p.method,
            "amount_cents": p.amount_cents, "reference": p.reference, "bill_ref": p.bill_ref,
            "payer_name": p.payer_name, "payer_phone": p.payer_phone, "received_at": p.received_at,
            "status": p.status, "match_source": p.match_source, "learner_id": p.learner_id,
            "learner": l.full_name if l else None, "admission_no": l.admission_no if l else None,
            "grade": l.grade.name if l and l.grade else None, "notes": p.notes,
            "in_kind_description": p.in_kind_description, "void_reason": p.void_reason}


@router.get("/payments")
def list_payments(status: str | None = None, method: str | None = None, learner_id: int | None = None,
                  date_from: date | None = None, date_to: date | None = None, q: str | None = None,
                  limit: int = 100, offset: int = 0, ctx: Ctx = Depends(require(*FINANCE))):
    stmt = select(Payment).where(Payment.tenant_id == ctx.tenant_id)
    if status:
        stmt = stmt.where(Payment.status == status)
    if method:
        stmt = stmt.where(Payment.method == method)
    if learner_id:
        stmt = stmt.where(Payment.learner_id == learner_id)
    if date_from:
        stmt = stmt.where(Payment.received_at >= datetime.combine(date_from, time.min, timezone.utc))
    if date_to:
        stmt = stmt.where(Payment.received_at < datetime.combine(date_to + timedelta(days=1), time.min, timezone.utc))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Payment.reference.ilike(like) | Payment.receipt_no.ilike(like) |
                          Payment.payer_name.ilike(like) | Payment.bill_ref.ilike(like) |
                          Payment.payer_phone.ilike(like))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    total_amount = ctx.db.scalar(select(func.coalesce(func.sum(stmt.subquery().c.amount_cents), 0)))
    rows = ctx.db.scalars(stmt.order_by(Payment.received_at.desc(), Payment.id.desc())
                          .limit(min(limit, 500)).offset(offset)).all()
    return {"total": total, "total_amount_cents": int(total_amount or 0), "items": [payment_out(p) for p in rows]}


class PaymentIn(BaseModel):
    learner_id: int | None = None
    amount_cents: int = Field(gt=0)
    method: str = Field(pattern="^(mpesa|card|airtel|bank|eft|cash|cheque|in_kind|bursary|grant|ecitizen)$")
    reference: str | None = None
    payer_name: str | None = None
    payer_phone: str | None = None
    received_on: date | None = None
    notes: str | None = None
    in_kind_description: str | None = None
    send_sms: bool = True


@router.post("/payments")
def record_payment(body: PaymentIn, ctx: Ctx = Depends(require(*FINANCE))):
    """Receipt a payment at the bursar's desk: cash, cheque, EFT, in kind, bursary or grant."""
    if body.learner_id:
        ctx.get(Learner, body.learner_id)
    if body.method == "in_kind" and not body.in_kind_description:
        raise HTTPException(422, "Describe what was received in kind, e.g. '10 bags of maize'")
    if body.method in ("cheque", "eft", "bank", "mpesa") and not body.reference:
        raise HTTPException(422, "Enter the transaction or cheque reference")
    received = datetime.combine(body.received_on, datetime.now().time(), timezone.utc) if body.received_on else None
    try:
        p, created = payments.record(
            ctx.db, ctx.tenant_id, amount_cents=body.amount_cents, method=body.method, learner_id=body.learner_id,
            reference=body.reference, payer_name=body.payer_name, payer_phone=body.payer_phone,
            received_at=received, user_id=ctx.user.id, notes=body.notes,
            in_kind_description=body.in_kind_description, notify=body.send_sms, after_void=True)
    except payments.PaymentError as exc:
        _err(exc)
    if not created:
        raise HTTPException(409, f"Reference {body.reference} was already receipted as {p.receipt_no}")
    ctx.db.commit()
    out = payment_out(p)
    if p.learner_id:
        out["new_balance_cents"] = balances.balance(ctx.db, p.learner_id)
    return out


@router.get("/payments/{payment_id}")
def get_payment(payment_id: int, ctx: Ctx = Depends(require(*STAFF, "parent"))):
    p = ctx.get(Payment, payment_id)
    if ctx.role == "parent":
        from .parent import my_learner_ids
        if p.learner_id not in my_learner_ids(ctx):
            raise HTTPException(404, "Payment not found")
    out = payment_out(p)
    allocs = ctx.db.execute(select(PaymentAllocation, VoteHead).outerjoin(
        VoteHead, VoteHead.id == PaymentAllocation.vote_head_id).where(PaymentAllocation.payment_id == p.id)).all()
    out["allocations"] = [{"vote_head": vh.name if vh else "Balance brought forward", "amount_cents": a.amount_cents}
                          for a, vh in allocs]
    out["school"] = {"name": ctx.tenant.name, "phone": ctx.tenant.phone, "address": ctx.tenant.address,
                     "paybill": ctx.tenant.mpesa_shortcode}
    if p.learner_id:
        out["balance_after_cents"] = balances.balance(ctx.db, p.learner_id)
    return out


@router.get("/unmatched")
def unmatched_queue(ctx: Ctx = Depends(require(*FINANCE))):
    """The exceptions queue: every payment that did not land on a learner, with ranked suggestions."""
    rows = ctx.db.scalars(select(Payment).where(Payment.tenant_id == ctx.tenant_id, Payment.status == "unmatched")
                          .order_by(Payment.received_at)).all()
    return [{**payment_out(p), "suggestions": matching.suggest(ctx.db, p)} for p in rows]


class AssignIn(BaseModel):
    learner_id: int
    from_suggestion: bool = False


@router.post("/payments/{payment_id}/assign")
def assign_payment(payment_id: int, body: AssignIn, ctx: Ctx = Depends(require(*FINANCE))):
    p = ctx.get(Payment, payment_id, lock=True)
    ctx.get(Learner, body.learner_id)
    try:
        payments.assign(ctx.db, p, body.learner_id, ctx.user.id, "suggestion" if body.from_suggestion else "manual")
    except payments.PaymentError as exc:
        _err(exc)
    ctx.db.commit()
    return payment_out(p)


@router.post("/payments/{payment_id}/void")
def void_payment(payment_id: int, body: VoidIn, ctx: Ctx = Depends(require("director", "principal", "bursar"))):
    p = ctx.get(Payment, payment_id, lock=True)
    try:
        payments.void(ctx.db, p, body.reason, ctx.user.id)
    except payments.PaymentError as exc:
        _err(exc)
    ctx.db.commit()
    return payment_out(p)


class RefundIn(BaseModel):
    learner_id: int
    amount_cents: int = Field(gt=0)
    method: str = Field(pattern="^(mpesa|bank|eft|cash|cheque)$")
    reference: str | None = None
    reason: str = Field(min_length=3)


@router.post("/refunds")
def refund(body: RefundIn, ctx: Ctx = Depends(require("director", "principal", "bursar"))):
    ctx.get(Learner, body.learner_id, lock=True)  # two refunds at once must not both see the same credit
    try:
        p = payments.refund(ctx.db, ctx.tenant_id, body.learner_id, body.amount_cents, body.method, body.reference,
                            body.reason, ctx.user.id)
    except payments.PaymentError as exc:
        _err(exc)
    ctx.db.commit()
    return payment_out(p)


# ------------------------------------------------------------------ statement import (M-Pesa, bank, eCitizen)

STATEMENT_COLUMNS = {
    "reference": ["receiptno", "receipt", "transactionid", "transid", "reference", "ref", "bankreference",
                  "transactionreference", "paymentreference", "ecitizenref", "billref"],
    "date": ["completiontime", "date", "transactiondate", "valuedate", "postingdate", "paymentdate", "initiationtime"],
    "amount": ["paidin", "credit", "amount", "creditamount", "deposit", "amountpaid"],
    "account": ["accountno", "account", "billrefnumber", "narrative", "details", "description", "admissionno",
                "accountreference", "narration"],
    "payer": ["otherpartyinfo", "payer", "name", "customername", "paidby", "sender", "remitter"],
    "phone": ["phone", "msisdn", "mobile", "phonenumber"],
}


def _norm(h) -> str:
    return "".join(ch for ch in str(h or "").lower() if ch.isalnum())


@router.post("/statements/import")
def import_statement(file: UploadFile = File(...), method: str = Form(...), dry_run: bool = Form(True),
                           ctx: Ctx = Depends(require(*FINANCE))):
    """Import an M-Pesa, bank or eCitizen statement (CSV/XLSX). Already-receipted references are skipped,
    so the same statement can be loaded daily to catch any missed M-Pesa callbacks."""
    if method not in ("mpesa", "bank", "ecitizen"):
        raise HTTPException(422, "method must be mpesa, bank or ecitizen")
    content = file.file.read()
    from openpyxl import load_workbook
    if (file.filename or "").lower().endswith(".xlsx"):
        rows = list(load_workbook(io.BytesIO(content), read_only=True, data_only=True).active.iter_rows(values_only=True))
    else:
        rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig", errors="replace"))))
    # Find the header row (statements often start with a few lines of bank letterhead).
    header_idx, colmap = None, {}
    for idx, r in enumerate(rows[:30]):
        norm = [_norm(c) for c in r]
        found = {}
        for key, aliases in STATEMENT_COLUMNS.items():
            for i, h in enumerate(norm):
                if h in aliases and key not in found:
                    found[key] = i
        if {"reference", "amount"} <= found.keys():
            header_idx, colmap = idx, found
            break
    if header_idx is None:
        raise HTTPException(422, "Could not find reference and amount columns in this statement")
    result = {"rows": 0, "new": 0, "matched": 0, "unmatched": 0, "duplicates": 0, "skipped": 0, "errors": []}
    for n, r in enumerate(rows[header_idx + 1:], start=header_idx + 2):
        get = lambda k: r[colmap[k]] if k in colmap and colmap[k] < len(r) else None  # noqa: E731
        ref, amt = get("reference"), get("amount")
        if not ref or amt in (None, "", "0", 0):
            result["skipped"] += 1
            continue
        result["rows"] += 1
        try:
            cents = _money(amt)
            if cents <= 0:
                result["skipped"] += 1
                continue
            d = get("date")
            when = None
            if isinstance(d, datetime):
                when = d.replace(tzinfo=timezone.utc)
            elif d:
                try:
                    when = datetime.combine(_date(str(d).split(" ")[0]), time(12), timezone.utc)
                except ValueError:
                    when = None
            text = lambda k, n: str(get(k) or "").strip()[:n] or None  # noqa: E731  (bank narrations can be long)
            account, ref = text("account", 80), str(ref).strip()[:80]
            learner = wallet.learner_for_ref(ctx.db, ctx.tenant_id, account) if method == "mpesa" else None
            if learner:  # paid to PM + admission number: pocket money
                with ctx.db.begin_nested():  # a row that fails leaves nothing behind
                    _t, created = wallet.from_mpesa(ctx.db, learner, cents, ref, note=f"Paybill {account}",
                                                    user_id=ctx.user.id, notify=not dry_run)
                result["new" if created else "duplicates"] += 1
                result["matched"] += created
                continue
            with ctx.db.begin_nested():
                p, created = payments.record(ctx.db, ctx.tenant_id, amount_cents=cents, method=method,
                                             reference=ref, bill_ref=account, payer_name=text("payer", 200),
                                             payer_phone=text("phone", 20), received_at=when,
                                             user_id=ctx.user.id, notify=not dry_run)
            if not created:
                result["duplicates"] += 1
            else:
                result["new"] += 1
                result["matched" if p.status == "matched" else "unmatched"] += 1
        except payments.PocketMoney:
            result["duplicates"] += 1
        except Exception as exc:
            result["errors"].append({"row": n, "error": str(exc)})
    if dry_run:
        ctx.db.rollback()
    else:
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "statement.imported", "tenant", ctx.tenant_id, method=method,
              **{k: v for k, v in result.items() if k != "errors"})
        ctx.db.commit()
    result["dry_run"] = dry_run
    return result


# ------------------------------------------------------------------ arrears

def _arrears_rows(ctx: Ctx, grade_id: int | None = None, min_balance_cents: int = 1) -> list[dict]:
    q = select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.status == "active")
    if grade_id:
        q = q.where(Learner.grade_id == grade_id)
    learners = {l.id: l for l in ctx.db.scalars(q)}
    bals = balances.balances_for(ctx.db, ctx.tenant_id, list(learners))
    plans = {p.learner_id: p for p in ctx.db.scalars(select(PaymentPlan).where(
        PaymentPlan.tenant_id == ctx.tenant_id, PaymentPlan.status == "active"))}
    owing = [lid for lid, bal in bals.items() if bal >= min_balance_cents and lid in learners]
    positions = balances.positions_for(ctx.db, ctx.tenant_id, owing)
    today = date.today()
    out = []
    for lid in owing:
        bal = bals[lid]
        pos = positions[lid]
        ageing = {k: 0 for k in balances.AGEING_KEYS}
        oldest = None
        for b in pos.buckets:
            if b.outstanding > 0:
                ageing[balances.ageing_bucket((today - b.due_on).days)] += b.outstanding
                oldest = min(oldest, b.due_on) if oldest else b.due_on
        l = learners[lid]
        plan = plans.get(lid)
        plan_info = None
        if plan:
            due_so_far = sum(i.amount_cents for i in plan.instalments if i.due_on <= today)
            paid_since = ctx.db.scalar(select(func.coalesce(func.sum(Payment.amount_cents), 0)).where(
                Payment.learner_id == lid, Payment.status == "matched", Payment.received_at >= plan.created_at)) or 0
            plan_info = {"id": plan.id, "total_cents": plan.total_cents, "due_to_date_cents": due_so_far,
                         "paid_since_cents": int(paid_since), "on_track": int(paid_since) >= due_so_far}
        out.append({"learner_id": lid, "admission_no": l.admission_no, "name": l.full_name,
                    "grade": l.grade.name if l.grade else None, "stream": l.stream.name if l.stream else None,
                    "balance_cents": bal, "ageing": ageing, "oldest_due": oldest, "plan": plan_info,
                    "cleared": bool(plan_info and plan_info["on_track"])})
    out.sort(key=lambda r: -r["balance_cents"])
    return out


@router.get("/arrears")
def arrears(grade_id: int | None = None, min_balance_cents: int = 1, ctx: Ctx = Depends(require(*FINANCE))):
    rows = _arrears_rows(ctx, grade_id, min_balance_cents)
    totals = {k: sum(r["ageing"][k] for r in rows) for k in balances.AGEING_KEYS}
    return {"count": len(rows), "total_cents": sum(r["balance_cents"] for r in rows), "ageing_totals": totals,
            "items": rows}


@router.get("/clearance")
def clearance(threshold_cents: int = 0, grade_id: int | None = None, ctx: Ctx = Depends(require(*STAFF))):
    """Term-start gate list: cleared if the balance is within the threshold or a payment plan is on track."""
    q = select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.status == "active")
    if grade_id:
        q = q.where(Learner.grade_id == grade_id)
    learners = ctx.db.scalars(q.order_by(Learner.admission_no)).all()
    bals = balances.balances_for(ctx.db, ctx.tenant_id, [l.id for l in learners])
    on_plan = {r["learner_id"] for r in _arrears_rows(ctx, grade_id) if r["cleared"]}
    return [{"learner_id": l.id, "admission_no": l.admission_no, "name": l.full_name,
             "grade": l.grade.name if l.grade else None, "balance_cents": bals.get(l.id, 0),
             "cleared": bals.get(l.id, 0) <= threshold_cents or l.id in on_plan,
             "reason": "Within threshold" if bals.get(l.id, 0) <= threshold_cents else (
                 "Payment plan on track" if l.id in on_plan else "Balance outstanding")} for l in learners]


class ReminderIn(BaseModel):
    grade_id: int | None = None
    min_balance_cents: int = 100
    learner_ids: list[int] | None = None
    template: str | None = None
    dry_run: bool = False


@router.post("/reminders")
def send_reminders(body: ReminderIn, ctx: Ctx = Depends(require(*FINANCE))):
    rows = _arrears_rows(ctx, body.grade_id, body.min_balance_cents)
    if body.learner_ids:
        rows = [r for r in rows if r["learner_id"] in set(body.learner_ids)]
    if not body.dry_run and (queued := jobs.maybe_queue(ctx, "reminders.send", body, len(rows))):
        return queued
    template = body.template or (ctx.tenant.settings or {}).get("reminder_template") or \
        "Dear parent, {school} fee balance for {learner} ({adm}) is {balance}."
    sent, cost = jobs.already_sent(ctx)
    preview = []
    for r in rows:
        text = messaging.render(template, school=ctx.tenant.name, learner=r["name"], adm=r["admission_no"],
                                balance=kes(r["balance_cents"]), paybill=ctx.tenant.mpesa_shortcode or "")
        phones = messaging.guardian_phones(ctx.db, r["learner_id"], primary_only=True)
        if len(preview) < 3:
            preview.append({"to": phones, "text": text})
        for ph in phones:
            if body.dry_run:
                cost += messaging.sms_cost(text)
                sent += 1
                continue
            m = jobs.send_once(ctx, ph, text, kind="reminder", learner_id=r["learner_id"])
            if m:
                sent += 1
                cost += m.cost_cents
    if not body.dry_run:
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "reminders.sent", "tenant", ctx.tenant_id, count=sent)
        ctx.db.commit()
    return {"learners": len(rows), "messages": sent, "cost_cents": cost, "dry_run": body.dry_run,
            "preview": preview}


# ------------------------------------------------------------------ payment plans and pledges

class InstalmentIn(BaseModel):
    due_on: date
    amount_cents: int = Field(gt=0)


class PlanIn(BaseModel):
    learner_id: int
    instalments: list[InstalmentIn] = Field(min_length=1)
    notes: str | None = None


@router.post("/plans")
def create_plan(body: PlanIn, ctx: Ctx = Depends(require(*FINANCE))):
    ctx.get(Learner, body.learner_id)
    for old in ctx.db.scalars(select(PaymentPlan).where(PaymentPlan.learner_id == body.learner_id,
                                                        PaymentPlan.status == "active")):
        old.status = "cancelled"
    plan = PaymentPlan(tenant_id=ctx.tenant_id, learner_id=body.learner_id, notes=body.notes,
                       total_cents=sum(i.amount_cents for i in body.instalments))
    for i in body.instalments:
        plan.instalments.append(PaymentPlanInstalment(due_on=i.due_on, amount_cents=i.amount_cents))
    ctx.db.add(plan)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "plan.created", "learner", body.learner_id, total=plan.total_cents)
    ctx.db.commit()
    return {"id": plan.id, "total_cents": plan.total_cents}


@router.get("/plans")
def list_plans(learner_id: int | None = None, ctx: Ctx = Depends(require(*FINANCE))):
    q = select(PaymentPlan, Learner).join(Learner).where(PaymentPlan.tenant_id == ctx.tenant_id)
    if learner_id:
        q = q.where(PaymentPlan.learner_id == learner_id)
    return [{"id": p.id, "learner_id": l.id, "learner": l.full_name, "admission_no": l.admission_no,
             "total_cents": p.total_cents, "status": p.status, "notes": p.notes, "created_at": p.created_at,
             "instalments": [{"due_on": i.due_on, "amount_cents": i.amount_cents} for i in p.instalments]}
            for p, l in ctx.db.execute(q.order_by(PaymentPlan.id.desc()))]


@router.post("/plans/{plan_id}/cancel")
def cancel_plan(plan_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    p = ctx.get(PaymentPlan, plan_id)
    p.status = "cancelled"
    ctx.db.commit()
    return {"ok": True}


class PledgeIn(BaseModel):
    learner_id: int
    amount_cents: int = Field(gt=0)
    due_on: date
    pledged_by: str | None = None
    notes: str | None = None


@router.post("/pledges")
def create_pledge(body: PledgeIn, ctx: Ctx = Depends(require(*FINANCE))):
    ctx.get(Learner, body.learner_id)
    p = Pledge(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(p)
    ctx.db.commit()
    return {"id": p.id}


@router.get("/pledges")
def list_pledges(ctx: Ctx = Depends(require(*FINANCE))):
    out = []
    for p, l in ctx.db.execute(select(Pledge, Learner).join(Learner).where(Pledge.tenant_id == ctx.tenant_id)
                               .order_by(Pledge.due_on)):
        paid = ctx.db.scalar(select(func.coalesce(func.sum(Payment.amount_cents), 0)).where(
            Payment.learner_id == l.id, Payment.status == "matched", Payment.received_at >= p.created_at)) or 0
        fulfilled = min(int(paid), p.amount_cents)
        status = "fulfilled" if fulfilled >= p.amount_cents else ("overdue" if p.due_on < date.today() else "open")
        out.append({"id": p.id, "learner_id": l.id, "learner": l.full_name, "admission_no": l.admission_no,
                    "amount_cents": p.amount_cents, "fulfilled_cents": fulfilled, "due_on": p.due_on,
                    "pledged_by": p.pledged_by, "status": status, "notes": p.notes})
    return out


# ------------------------------------------------------------------ reports and books

@router.get("/reports/collections")
def collections(date_from: date | None = None, date_to: date | None = None, ctx: Ctx = Depends(require(*FINANCE))):
    """Money in, by channel and by vote head, for a period."""
    date_to = date_to or date.today()
    date_from = date_from or date_to.replace(day=1)
    start = datetime.combine(date_from, time.min, timezone.utc)
    end = datetime.combine(date_to + timedelta(days=1), time.min, timezone.utc)
    base = [Payment.tenant_id == ctx.tenant_id, Payment.status == "matched", Payment.received_at >= start,
            Payment.received_at < end]
    by_method = {m: int(a) for m, a in ctx.db.execute(
        select(Payment.method, func.sum(Payment.amount_cents)).where(*base).group_by(Payment.method))}
    by_vh = ctx.db.execute(select(VoteHead.name, func.sum(PaymentAllocation.amount_cents))
                           .select_from(PaymentAllocation).join(Payment, Payment.id == PaymentAllocation.payment_id)
                           .outerjoin(VoteHead, VoteHead.id == PaymentAllocation.vote_head_id)
                           .where(*base).group_by(VoteHead.name)).all()
    daily = ctx.db.execute(select(func.date(Payment.received_at), func.sum(Payment.amount_cents))
                           .where(*base).group_by(func.date(Payment.received_at))
                           .order_by(func.date(Payment.received_at))).all()
    unmatched = ctx.db.scalar(select(func.coalesce(func.sum(Payment.amount_cents), 0)).where(
        Payment.tenant_id == ctx.tenant_id, Payment.status == "unmatched")) or 0
    auto = ctx.db.scalar(select(func.count()).where(*base, Payment.method == "mpesa", Payment.match_source == "auto"))
    mpesa_total = ctx.db.scalar(select(func.count()).where(
        Payment.tenant_id == ctx.tenant_id, Payment.received_at >= start, Payment.received_at < end,
        Payment.method == "mpesa", Payment.kind == "receipt", Payment.status.in_(("matched", "unmatched"))))
    return {"from": date_from, "to": date_to, "total_cents": sum(by_method.values()), "by_method": by_method,
            "by_vote_head": [{"vote_head": n or "Balance brought forward / credit", "amount_cents": int(a)}
                             for n, a in by_vh],
            "daily": [{"day": d, "amount_cents": int(a)} for d, a in daily],
            "unmatched_cents": int(unmatched),
            "mpesa_auto_match_rate": round(auto / mpesa_total * 100, 1) if mpesa_total else None}


@router.get("/reports/fee-register")
def fee_register(term_id: int | None = None, grade_id: int | None = None, stream_id: int | None = None,
                 ctx: Ctx = Depends(require(*FINANCE))):
    q = select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.status == "active")
    if grade_id:
        q = q.where(Learner.grade_id == grade_id)
    if stream_id:
        q = q.where(Learner.stream_id == stream_id)
    learners = ctx.db.scalars(q.order_by(Learner.admission_no)).all()
    ids = [l.id for l in learners]
    inv_q = select(Invoice.learner_id, func.sum(Invoice.total_cents)).where(
        Invoice.learner_id.in_(ids), Invoice.status == "open")
    if term_id:
        inv_q = inv_q.where(Invoice.term_id == term_id)
    billed = dict(ctx.db.execute(inv_q.group_by(Invoice.learner_id)).all()) if ids else {}
    bals = balances.balances_for(ctx.db, ctx.tenant_id, ids)
    paid = dict(ctx.db.execute(select(Payment.learner_id, func.sum(Payment.amount_cents)).where(
        Payment.learner_id.in_(ids), Payment.status == "matched").group_by(Payment.learner_id)).all()) if ids else {}
    return [{"learner_id": l.id, "admission_no": l.admission_no, "name": l.full_name,
             "grade": l.grade.name if l.grade else None, "stream": l.stream.name if l.stream else None,
             "billed_cents": int(billed.get(l.id, 0)), "paid_cents": int(paid.get(l.id, 0)),
             "balance_cents": bals.get(l.id, 0)} for l in learners]


@router.get("/books/trial-balance")
def trial_balance(as_of: date | None = None, ctx: Ctx = Depends(require(*FINANCE))):
    rows = ledger.trial_balance(ctx.db, ctx.tenant_id, as_of)
    return {"as_of": as_of or date.today(), "rows": rows,
            "total_debit_cents": sum(r["debit_cents"] for r in rows),
            "total_credit_cents": sum(r["credit_cents"] for r in rows)}


@router.get("/books/accounts")
def accounts(ctx: Ctx = Depends(require(*FINANCE))):
    return [{"id": a.id, "code": a.code, "name": a.name, "type": a.type}
            for a in ctx.db.scalars(select(Account).where(Account.tenant_id == ctx.tenant_id).order_by(Account.code))]


@router.get("/books/ledger/{code}")
def account_ledger(code: str, date_from: date | None = None, date_to: date | None = None,
                   ctx: Ctx = Depends(require(*FINANCE))):
    """General ledger for one account. Cashbook = accounts 1000 (cash), 1010 (M-Pesa), 1020 (bank)."""
    acct = ctx.db.scalar(select(Account).where(Account.tenant_id == ctx.tenant_id, Account.code == code))
    if acct is None:
        raise HTTPException(404, "Account not found")
    q = select(JournalLine, JournalEntry).join(JournalEntry).where(JournalLine.account_id == acct.id)
    opening = 0
    if date_from:
        opening = ctx.db.scalar(select(func.coalesce(func.sum(JournalLine.debit_cents - JournalLine.credit_cents), 0))
                                .join(JournalEntry).where(JournalLine.account_id == acct.id,
                                                          JournalEntry.entry_date < date_from)) or 0
        q = q.where(JournalEntry.entry_date >= date_from)
    if date_to:
        q = q.where(JournalEntry.entry_date <= date_to)
    running = int(opening)
    lines = []
    for ln, e in ctx.db.execute(q.order_by(JournalEntry.entry_date, JournalEntry.id)):
        running += ln.debit_cents - ln.credit_cents
        lines.append({"date": e.entry_date, "memo": e.memo, "source": e.source_type, "source_id": e.source_id,
                      "debit_cents": ln.debit_cents, "credit_cents": ln.credit_cents, "balance_cents": running})
    return {"account": {"code": acct.code, "name": acct.name, "type": acct.type}, "opening_cents": int(opening),
            "lines": lines, "closing_cents": running}


@router.get("/exports/payments.csv")
def export_payments(ctx: Ctx = Depends(require(*FINANCE))):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Receipt", "Date", "Method", "Reference", "Amount (KES)", "Status", "Admission No", "Learner",
                "Payer", "Phone", "Account typed"])
    for p in ctx.db.scalars(select(Payment).where(Payment.tenant_id == ctx.tenant_id).order_by(Payment.received_at)):
        w.writerow([p.receipt_no, p.received_at.isoformat(), p.method, p.reference or "", p.amount_cents / 100,
                    p.status, p.learner.admission_no if p.learner else "", p.learner.full_name if p.learner else "",
                    p.payer_name or "", p.payer_phone or "", p.bill_ref or ""])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=payments.csv"})

