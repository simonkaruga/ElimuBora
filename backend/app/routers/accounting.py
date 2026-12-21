"""Money out and the books: suppliers, LPOs, bills, payment vouchers, petty cash, budgets,
bank reconciliation, financial statements and closing a term."""
from collections import defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..deps import ADMIN, FINANCE, Ctx, require
from ..models import (Account, BankStatementLine, Budget, Invoice, InvoiceLine, JournalEntry, JournalLine, Payment,
                      PaymentAllocation, PaymentVoucher, PayrollRun, PurchaseOrder, StockItem, StockMovement, Supplier,
                      SupplierBill, Term, VoteHead)
from ..services import balances, ledger
from ..services.importer import _date, _money, read_table
from ..util import audit, next_number

router = APIRouter(prefix="/api/accounting", tags=["accounting"])


def _err(exc: Exception):
    raise HTTPException(409 if isinstance(exc, ledger.PeriodClosed) else 422, str(exc))


def _expense_account(ctx: Ctx, code: str, allow_stock: bool = False) -> Account:
    try:
        acct = ledger.account(ctx.db, ctx.tenant_id, code)
    except ValueError as exc:
        _err(exc)
    if acct.type != "expense" and not (allow_stock and acct.code == "1040"):
        raise HTTPException(422, f"{acct.code} {acct.name} is not an expense account")
    return acct


def _self_approval_ok(ctx: Ctx, preparer: int | None) -> None:
    if preparer == ctx.user.id and not (ctx.tenant.settings or {}).get("allow_self_approval"):
        raise HTTPException(403, "Someone other than the person who prepared this must approve it")


def term_period(ctx: Ctx, term: Term) -> tuple[date, date]:
    """A term's financial period runs from the day after the previous term ended to this term's last day,
    so holiday spending (stocking the kitchen before opening) lands in the term it is for."""
    prev_end = ctx.db.scalar(select(func.max(Term.end_date)).where(Term.tenant_id == ctx.tenant_id,
                                                                   Term.end_date < term.start_date))
    return (prev_end + timedelta(days=1) if prev_end else term.start_date - timedelta(days=90)), term.end_date


# ------------------------------------------------------------------ chart of accounts

@router.get("/accounts")
def chart(ctx: Ctx = Depends(require(*FINANCE))):
    ledger.ensure_standard_accounts(ctx.db, ctx.tenant_id)
    ctx.db.commit()
    return [{"code": a.code, "name": a.name, "type": a.type, "vote_head_id": a.vote_head_id} for a in ctx.db.scalars(
        select(Account).where(Account.tenant_id == ctx.tenant_id).order_by(Account.code))]


class AccountIn(BaseModel):
    code: str = Field(pattern=r"^5\d{3}$")
    name: str = Field(min_length=2)


@router.post("/accounts")
def add_expense_account(body: AccountIn, ctx: Ctx = Depends(require(*FINANCE))):
    if ctx.db.scalar(select(Account.id).where(Account.tenant_id == ctx.tenant_id, Account.code == body.code)):
        raise HTTPException(409, f"Account {body.code} already exists")
    ctx.db.add(Account(tenant_id=ctx.tenant_id, code=body.code, name=body.name, type="expense"))
    ctx.db.commit()
    return {"ok": True}


@router.put("/settings")
def finance_settings(body: dict, ctx: Ctx = Depends(require(*ADMIN))):
    """allow_self_approval: one-person schools may switch off the two-person rule (it is logged)."""
    allowed = {k: v for k, v in body.items() if k in ("allow_self_approval", "library_fine_cents_per_day",
                                                      "wallet_daily_limit_cents")}
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), **allowed}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "finance.settings", "tenant", ctx.tenant_id, **allowed)
    ctx.db.commit()
    return {k: ctx.tenant.settings.get(k) for k in ("allow_self_approval", "library_fine_cents_per_day",
                                                    "wallet_daily_limit_cents", "books_closed_through")}


@router.get("/settings")
def get_finance_settings(ctx: Ctx = Depends(require(*FINANCE))):
    s = ctx.tenant.settings or {}
    return {k: s.get(k) for k in ("allow_self_approval", "library_fine_cents_per_day", "wallet_daily_limit_cents",
                                  "books_closed_through")}


# ------------------------------------------------------------------ suppliers

class SupplierIn(BaseModel):
    name: str = Field(min_length=2)
    phone: str | None = None
    email: str | None = None
    kra_pin: str | None = None
    address: str | None = None
    payment_details: str | None = None
    is_active: bool = True


def _owed_by_supplier(ctx: Ctx) -> dict[int, int]:
    return {sid: int(v) for sid, v in ctx.db.execute(
        select(SupplierBill.supplier_id, func.sum(SupplierBill.amount_cents - SupplierBill.paid_cents)).where(
            SupplierBill.tenant_id == ctx.tenant_id, SupplierBill.status.in_(("unpaid", "part_paid")))
        .group_by(SupplierBill.supplier_id))}


@router.get("/suppliers")
def suppliers(ctx: Ctx = Depends(require(*FINANCE))):
    owed = _owed_by_supplier(ctx)
    return [{"id": s.id, "name": s.name, "phone": s.phone, "email": s.email, "kra_pin": s.kra_pin,
             "address": s.address, "payment_details": s.payment_details, "is_active": s.is_active,
             "owed_cents": owed.get(s.id, 0)}
            for s in ctx.db.scalars(select(Supplier).where(Supplier.tenant_id == ctx.tenant_id)
                                    .order_by(Supplier.name))]


@router.post("/suppliers")
def add_supplier(body: SupplierIn, ctx: Ctx = Depends(require(*FINANCE))):
    s = Supplier(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(s)
    ctx.db.commit()
    return {"id": s.id}


@router.put("/suppliers/{supplier_id}")
def update_supplier(supplier_id: int, body: SupplierIn, ctx: Ctx = Depends(require(*FINANCE))):
    s = ctx.get(Supplier, supplier_id)
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    ctx.db.commit()
    return {"ok": True}


@router.get("/suppliers/{supplier_id}/statement")
def supplier_statement(supplier_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    s = ctx.get(Supplier, supplier_id)
    rows = []
    for b in ctx.db.scalars(select(SupplierBill).where(SupplierBill.supplier_id == s.id,
                                                       SupplierBill.status != "void")):
        rows.append({"date": b.bill_date, "ref": b.number, "description": b.description, "billed_cents": b.amount_cents,
                     "paid_cents": 0})
    for v in ctx.db.scalars(select(PaymentVoucher).where(PaymentVoucher.supplier_id == s.id,
                                                         PaymentVoucher.status == "paid",
                                                         PaymentVoucher.bill_id.is_not(None))):
        rows.append({"date": v.paid_on, "ref": v.number, "description": v.description, "billed_cents": 0,
                     "paid_cents": v.amount_cents})
    rows.sort(key=lambda r: (r["date"], r["ref"]))
    run = 0
    for r in rows:
        run += r["billed_cents"] - r["paid_cents"]
        r["balance_cents"] = run
    return {"supplier": {"id": s.id, "name": s.name}, "rows": rows, "balance_cents": run}


# ------------------------------------------------------------------ LPO / LSO

class POLine(BaseModel):
    description: str
    qty: float = Field(gt=0)
    unit_cents: int = Field(ge=0)


class POIn(BaseModel):
    kind: str = Field("lpo", pattern="^(lpo|lso)$")
    supplier_id: int
    vote_head_id: int | None = None
    account_code: str = "5199"
    order_date: date | None = None
    lines: list[POLine] = Field(min_length=1)


def po_out(p: PurchaseOrder) -> dict:
    return {"id": p.id, "number": p.number, "kind": p.kind, "supplier_id": p.supplier_id, "supplier": p.supplier.name,
            "vote_head_id": p.vote_head_id, "account_code": p.account_code, "order_date": p.order_date,
            "lines": p.lines, "total_cents": p.total_cents, "status": p.status}


@router.post("/orders")
def create_po(body: POIn, ctx: Ctx = Depends(require(*FINANCE))):
    ctx.get(Supplier, body.supplier_id)
    if body.vote_head_id:
        ctx.get(VoteHead, body.vote_head_id)
    _expense_account(ctx, body.account_code, allow_stock=True)
    lines = [l.model_dump() for l in body.lines]
    total = sum(round(l["qty"] * l["unit_cents"]) for l in lines)
    prefix = body.kind.upper()
    p = PurchaseOrder(tenant_id=ctx.tenant_id, number=f"{prefix}-{next_number(ctx.db, ctx.tenant_id, prefix):05d}",
                      kind=body.kind, supplier_id=body.supplier_id, vote_head_id=body.vote_head_id,
                      account_code=body.account_code, order_date=body.order_date or date.today(), lines=lines,
                      total_cents=total, created_by=ctx.user.id)
    ctx.db.add(p)
    ctx.db.flush()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "po.created", "purchase_order", p.id, number=p.number, total=total)
    ctx.db.commit()
    return po_out(p)


@router.get("/orders")
def list_pos(status: str | None = None, ctx: Ctx = Depends(require(*FINANCE))):
    q = select(PurchaseOrder).where(PurchaseOrder.tenant_id == ctx.tenant_id)
    if status:
        q = q.where(PurchaseOrder.status == status)
    return [po_out(p) for p in ctx.db.scalars(q.order_by(PurchaseOrder.id.desc()).limit(300))]


@router.post("/orders/{po_id}/approve")
def approve_po(po_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    p = ctx.get(PurchaseOrder, po_id, lock=True)
    if p.status != "draft":
        raise HTTPException(409, f"This order is already {p.status}")
    _self_approval_ok(ctx, p.created_by)
    p.status, p.approved_by = "approved", ctx.user.id
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "po.approved", "purchase_order", p.id)
    ctx.db.commit()
    return po_out(p)


@router.post("/orders/{po_id}/cancel")
def cancel_po(po_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    p = ctx.get(PurchaseOrder, po_id, lock=True)
    if p.status not in ("draft", "approved"):
        raise HTTPException(409, f"A {p.status} order cannot be cancelled")
    p.status = "cancelled"
    ctx.db.commit()
    return po_out(p)


# ------------------------------------------------------------------ supplier bills

class BillIn(BaseModel):
    supplier_id: int
    po_id: int | None = None
    supplier_ref: str | None = None
    etims_invoice_no: str | None = Field(None, max_length=60)
    description: str = Field(min_length=2)
    account_code: str = "5199"
    vote_head_id: int | None = None
    bill_date: date | None = None
    due_on: date | None = None
    amount_cents: int = Field(gt=0)


def bill_out(b: SupplierBill, ctx: Ctx | None = None) -> dict:
    return {"id": b.id, "number": b.number, "supplier_id": b.supplier_id, "supplier": b.supplier.name,
            "po_id": b.po_id, "supplier_ref": b.supplier_ref, "etims_invoice_no": b.etims_invoice_no,
            "description": b.description,
            "account_code": b.account_code, "vote_head_id": b.vote_head_id, "bill_date": b.bill_date,
            "due_on": b.due_on, "amount_cents": b.amount_cents, "paid_cents": b.paid_cents,
            "balance_cents": b.amount_cents - b.paid_cents, "status": b.status,
            "overdue": b.status in ("unpaid", "part_paid") and bool(b.due_on and b.due_on < date.today())}


def create_bill(ctx: Ctx, body: BillIn) -> SupplierBill:
    ctx.get(Supplier, body.supplier_id)
    if body.vote_head_id:
        ctx.get(VoteHead, body.vote_head_id)
    acct = _expense_account(ctx, body.account_code, allow_stock=True)
    if body.po_id:
        po = ctx.get(PurchaseOrder, body.po_id, lock=True)
        if po.status != "approved":
            raise HTTPException(409, f"{po.number} is {po.status}; only an approved order can be billed")
        if po.supplier_id != body.supplier_id:
            raise HTTPException(422, f"{po.number} is for a different supplier")
        po.status = "billed"
    bill_date = body.bill_date or date.today()
    b = SupplierBill(tenant_id=ctx.tenant_id, number=f"BILL-{next_number(ctx.db, ctx.tenant_id, 'bill'):05d}",
                     created_by=ctx.user.id, **{**body.model_dump(), "bill_date": bill_date,
                                                "due_on": body.due_on or bill_date + timedelta(days=30)})
    ctx.db.add(b)
    ctx.db.flush()
    try:
        ledger.post(ctx.db, ctx.tenant_id, bill_date, f"{b.number} {b.description}", "bill", b.id,
                    [(acct, b.amount_cents, 0), (ledger.account(ctx.db, ctx.tenant_id, "2200"), 0, b.amount_cents)])
    except ValueError as exc:
        _err(exc)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "bill.created", "bill", b.id, amount=b.amount_cents)
    return b


class EtimsIn(BaseModel):
    etims_invoice_no: str = Field(min_length=3, max_length=60)


@router.post("/bills/{bill_id}/etims")
def set_etims(bill_id: int, body: EtimsIn, ctx: Ctx = Depends(require(*FINANCE))):
    """The supplier's eTIMS invoice often arrives after the goods: record it when it does."""
    b = ctx.get(SupplierBill, bill_id, lock=True)
    b.etims_invoice_no = body.etims_invoice_no.strip().upper()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "bill.etims", "bill", b.id, etims=b.etims_invoice_no)
    ctx.db.commit()
    return bill_out(b)


@router.get("/etims-check")
def etims_check(start: date, end: date, ctx: Ctx = Depends(require(*FINANCE))):
    """Expenses in a period that have no eTIMS invoice from the supplier, and suppliers with no KRA PIN.
    KRA does not allow such expenses as deductions; salaries, bank charges and interest do not need one."""
    bills = ctx.db.scalars(select(SupplierBill).where(
        SupplierBill.tenant_id == ctx.tenant_id, SupplierBill.status != "void",
        SupplierBill.bill_date >= start, SupplierBill.bill_date <= end).order_by(SupplierBill.bill_date)).all()
    missing = [b for b in bills if not b.etims_invoice_no]
    no_pin = {b.supplier_id: b.supplier.name for b in bills if not (b.supplier.kra_pin or "").strip()}
    return {"bills": len(bills), "total_cents": sum(b.amount_cents for b in bills),
            "missing": [bill_out(b) for b in missing], "missing_cents": sum(b.amount_cents for b in missing),
            "suppliers_without_pin": [{"supplier_id": k, "name": v} for k, v in no_pin.items()],
            "school_pin": (ctx.tenant.settings or {}).get("kra_pin")}


@router.post("/bills")
def add_bill(body: BillIn, ctx: Ctx = Depends(require(*FINANCE))):
    b = create_bill(ctx, body)
    ctx.db.commit()
    return bill_out(b)


@router.get("/bills")
def list_bills(status: str | None = None, supplier_id: int | None = None, ctx: Ctx = Depends(require(*FINANCE))):
    q = select(SupplierBill).where(SupplierBill.tenant_id == ctx.tenant_id)
    if status == "open":
        q = q.where(SupplierBill.status.in_(("unpaid", "part_paid")))
    elif status:
        q = q.where(SupplierBill.status == status)
    if supplier_id:
        q = q.where(SupplierBill.supplier_id == supplier_id)
    return [bill_out(b) for b in ctx.db.scalars(q.order_by(SupplierBill.due_on.nulls_last(), SupplierBill.id)
                                                .limit(500))]


class VoidIn(BaseModel):
    reason: str = Field(min_length=3)


def _return_stock(ctx: Ctx, b: SupplierBill, reason: str) -> None:
    for m in ctx.db.scalars(select(StockMovement).where(StockMovement.bill_id == b.id)).all():
        i = ctx.get(StockItem, m.item_id, lock=True)
        if i.qty_on_hand + 1e-9 < m.qty or i.value_cents < m.value_cents:
            raise HTTPException(409, f"Some of the {i.name} on this bill has already been issued, so the bill "
                                     "cannot be voided")
        ctx.db.add(StockMovement(tenant_id=ctx.tenant_id, item_id=i.id, kind="adjust", qty=-m.qty,
                                 value_cents=-m.value_cents, supplier_id=b.supplier_id, move_date=date.today(),
                                 note=f"Void {b.number}: {reason}"[:300], created_by=ctx.user.id))
        i.qty_on_hand, i.value_cents = round(i.qty_on_hand - m.qty, 6), i.value_cents - m.value_cents


@router.post("/bills/{bill_id}/void")
def void_bill(bill_id: int, body: VoidIn, ctx: Ctx = Depends(require(*ADMIN, "bursar"))):
    b = ctx.get(SupplierBill, bill_id, lock=True)
    if b.paid_cents:
        raise HTTPException(409, "Part of this bill is paid; it cannot be voided")
    if b.status == "void":
        raise HTTPException(409, "Already void")
    if waiting := ctx.db.scalars(select(PaymentVoucher.number).where(
            PaymentVoucher.bill_id == b.id, PaymentVoucher.status.in_(("prepared", "approved")))).all():
        raise HTTPException(409, f"Cancel {', '.join(waiting)} first: it would still pay this bill")
    if ctx.db.scalar(select(StockMovement.id).where(StockMovement.bill_id == b.id).limit(1)):
        # the goods come back out of the store at what they cost, or the store's value and the books part ways
        _return_stock(ctx, b, body.reason)
    try:
        ledger.reverse(ctx.db, ctx.tenant_id, "bill", b.id, date.today(), f"Void {b.number}: {body.reason}")
    except ValueError as exc:
        _err(exc)
    b.status = "void"
    if b.po_id:
        ctx.db.get(PurchaseOrder, b.po_id).status = "approved"
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "bill.voided", "bill", b.id, reason=body.reason)
    ctx.db.commit()
    return bill_out(b)


# ------------------------------------------------------------------ payment vouchers

class VoucherIn(BaseModel):
    payee: str | None = None
    supplier_id: int | None = None
    bill_id: int | None = None
    description: str = Field(min_length=2)
    account_code: str | None = None
    vote_head_id: int | None = None
    amount_cents: int = Field(gt=0)
    method: str = Field("bank", pattern="^(bank|cheque|mpesa|cash|petty_cash)$")
    reference: str | None = None


def voucher_out(v: PaymentVoucher, names: dict[int, str] | None = None) -> dict:
    names = names or {}
    return {"id": v.id, "number": v.number, "payee": v.payee, "supplier_id": v.supplier_id, "bill_id": v.bill_id,
            "description": v.description, "account_code": v.account_code, "vote_head_id": v.vote_head_id,
            "amount_cents": v.amount_cents, "method": v.method, "reference": v.reference, "status": v.status,
            "paid_on": v.paid_on, "created_at": v.created_at,
            "prepared_by": names.get(v.prepared_by), "approved_by": names.get(v.approved_by),
            "paid_by": names.get(v.paid_by)}


def _user_names(ctx: Ctx, ids) -> dict[int, str]:
    from ..models import User
    ids = {i for i in ids if i}
    return dict(ctx.db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all()) if ids else {}


@router.post("/vouchers")
def create_voucher(body: VoucherIn, ctx: Ctx = Depends(require(*FINANCE))):
    data = body.model_dump()
    if body.bill_id:
        b = ctx.get(SupplierBill, body.bill_id, lock=True)
        if b.status not in ("unpaid", "part_paid"):
            raise HTTPException(409, f"{b.number} is {b.status}")
        committed = ctx.db.scalar(select(func.coalesce(func.sum(PaymentVoucher.amount_cents), 0)).where(
            PaymentVoucher.bill_id == b.id, PaymentVoucher.status.in_(("prepared", "approved")))) or 0
        if body.amount_cents > b.amount_cents - b.paid_cents - committed:
            raise HTTPException(422, f"Only {(b.amount_cents - b.paid_cents - committed) / 100:,.0f} of "
                                     f"{b.number} is left to pay")
        data.update(supplier_id=b.supplier_id, payee=b.supplier.name, account_code=None,
                    vote_head_id=b.vote_head_id)
    else:
        if not body.account_code:
            raise HTTPException(422, "Choose what the money is for (an expense account), or pick a bill")
        _expense_account(ctx, body.account_code)
        if body.supplier_id:
            data["payee"] = data["payee"] or ctx.get(Supplier, body.supplier_id).name
        if not data["payee"]:
            raise HTTPException(422, "Who is being paid?")
    if body.vote_head_id:
        ctx.get(VoteHead, body.vote_head_id)
    v = PaymentVoucher(tenant_id=ctx.tenant_id, number=f"PV-{next_number(ctx.db, ctx.tenant_id, 'voucher'):05d}",
                       prepared_by=ctx.user.id, **data)
    ctx.db.add(v)
    ctx.db.flush()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "voucher.prepared", "voucher", v.id, amount=v.amount_cents)
    ctx.db.commit()
    return voucher_out(v)


@router.get("/vouchers")
def list_vouchers(status: str | None = None, ctx: Ctx = Depends(require(*FINANCE))):
    q = select(PaymentVoucher).where(PaymentVoucher.tenant_id == ctx.tenant_id)
    if status:
        q = q.where(PaymentVoucher.status == status)
    rows = ctx.db.scalars(q.order_by(PaymentVoucher.id.desc()).limit(500)).all()
    names = _user_names(ctx, [u for v in rows for u in (v.prepared_by, v.approved_by, v.paid_by)])
    return [voucher_out(v, names) for v in rows]


@router.post("/vouchers/{voucher_id}/approve")
def approve_voucher(voucher_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    v = ctx.get(PaymentVoucher, voucher_id, lock=True)
    if v.status != "prepared":
        raise HTTPException(409, f"This voucher is already {v.status}")
    _self_approval_ok(ctx, v.prepared_by)
    v.status, v.approved_by = "approved", ctx.user.id
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "voucher.approved", "voucher", v.id)
    ctx.db.commit()
    return voucher_out(v)


class PayVoucherIn(BaseModel):
    paid_on: date | None = None
    reference: str | None = None


@router.post("/vouchers/{voucher_id}/pay")
def pay_voucher(voucher_id: int, body: PayVoucherIn, ctx: Ctx = Depends(require(*FINANCE))):
    v = ctx.get(PaymentVoucher, voucher_id, lock=True)
    if v.status != "approved":
        raise HTTPException(409, "Only an approved voucher can be paid")
    paid_on = body.paid_on or date.today()
    pay_from = ledger.account(ctx.db, ctx.tenant_id, ledger.PAY_ACCOUNT[v.method])
    try:
        ledger.ensure_cash(ctx.db, ctx.tenant_id, pay_from.code, v.amount_cents)
    except ValueError as exc:
        _err(exc)
    if v.bill_id:
        b = ctx.get(SupplierBill, v.bill_id, lock=True)
        if b.status not in ("unpaid", "part_paid"):
            raise HTTPException(409, f"{b.number} is {b.status}; cancel this voucher")
        debit = ledger.account(ctx.db, ctx.tenant_id, "2200")
    else:
        debit = ledger.account(ctx.db, ctx.tenant_id, v.account_code)
    try:
        ledger.post(ctx.db, ctx.tenant_id, paid_on, f"{v.number} {v.payee}: {v.description}", "voucher", v.id,
                    [(debit, v.amount_cents, 0), (pay_from, 0, v.amount_cents)])
    except ValueError as exc:
        _err(exc)
    if v.bill_id:
        b.paid_cents += v.amount_cents
        b.status = "paid" if b.paid_cents >= b.amount_cents else "part_paid"
    v.status, v.paid_by, v.paid_on = "paid", ctx.user.id, paid_on
    v.reference = body.reference or v.reference
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "voucher.paid", "voucher", v.id, amount=v.amount_cents)
    ctx.db.commit()
    return voucher_out(v)


@router.post("/vouchers/{voucher_id}/cancel")
def cancel_voucher(voucher_id: int, body: VoidIn, ctx: Ctx = Depends(require(*FINANCE))):
    v = ctx.get(PaymentVoucher, voucher_id, lock=True)
    if v.status == "paid":
        if ctx.role not in ADMIN:
            raise HTTPException(403, "Only the director or principal can reverse a paid voucher")
        try:
            ledger.reverse(ctx.db, ctx.tenant_id, "voucher", v.id, date.today(), f"Reverse {v.number}: {body.reason}")
        except ValueError as exc:
            _err(exc)
        if v.bill_id:
            b = ctx.get(SupplierBill, v.bill_id, lock=True)
            b.paid_cents -= v.amount_cents
            b.status = "unpaid" if b.paid_cents == 0 else "part_paid"
    elif v.status == "cancelled":
        raise HTTPException(409, "Already cancelled")
    v.status = "cancelled"
    v.description = f"{v.description} [CANCELLED: {body.reason}]"
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "voucher.cancelled", "voucher", v.id, reason=body.reason)
    ctx.db.commit()
    return voucher_out(v)


# ------------------------------------------------------------------ petty cash and transfers

class TransferIn(BaseModel):
    from_account: str = Field(pattern="^(1000|1005|1010|1020)$")
    to_account: str = Field(pattern="^(1000|1005|1010|1020)$")
    amount_cents: int = Field(gt=0)
    on: date | None = None
    memo: str | None = None


@router.post("/transfers")
def transfer(body: TransferIn, ctx: Ctx = Depends(require(*FINANCE))):
    """Move money between the school's own accounts: top up petty cash, bank the cash, sweep M-Pesa."""
    if body.from_account == body.to_account:
        raise HTTPException(422, "Pick two different accounts")
    src = ledger.account(ctx.db, ctx.tenant_id, body.from_account)
    dst = ledger.account(ctx.db, ctx.tenant_id, body.to_account)
    n = next_number(ctx.db, ctx.tenant_id, "transfer")
    try:
        ledger.ensure_cash(ctx.db, ctx.tenant_id, src.code, body.amount_cents)
        ledger.post(ctx.db, ctx.tenant_id, body.on or date.today(),
                    body.memo or f"Transfer {src.name} to {dst.name}", "transfer", n,
                    [(dst, body.amount_cents, 0), (src, 0, body.amount_cents)])
    except ValueError as exc:
        _err(exc)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "transfer", "account", None, src=src.code, dst=dst.code,
          amount=body.amount_cents)
    ctx.db.commit()
    return {"ok": True, "balances": {c: ledger.balance_of(ctx.db, ctx.tenant_id, c) for c in
                                     ("1000", "1005", "1010", "1020")}}


@router.get("/cash-position")
def cash_position(ctx: Ctx = Depends(require(*FINANCE))):
    ledger.ensure_standard_accounts(ctx.db, ctx.tenant_id)
    ctx.db.commit()
    return [{"code": c, "name": ledger.account(ctx.db, ctx.tenant_id, c).name,
             "balance_cents": ledger.balance_of(ctx.db, ctx.tenant_id, c)} for c in ("1000", "1005", "1010", "1020")]


# ------------------------------------------------------------------ budgets

class BudgetIn(BaseModel):
    term_id: int
    lines: list[dict]  # [{vote_head_id, amount_cents}]


@router.put("/budgets")
def set_budget(body: BudgetIn, ctx: Ctx = Depends(require(*FINANCE))):
    ctx.get(Term, body.term_id)
    for line in body.lines:
        vh = ctx.get(VoteHead, int(line["vote_head_id"]))
        row = ctx.db.scalar(select(Budget).where(Budget.tenant_id == ctx.tenant_id, Budget.term_id == body.term_id,
                                                 Budget.vote_head_id == vh.id))
        amt = int(line.get("amount_cents") or 0)
        if row is None:
            ctx.db.add(Budget(tenant_id=ctx.tenant_id, term_id=body.term_id, vote_head_id=vh.id, amount_cents=amt))
        else:
            row.amount_cents = amt
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "budget.set", "term", body.term_id)
    ctx.db.commit()
    return vote_head_report(body.term_id, ctx)


def _spent_by_vote_head(ctx: Ctx, start: date, end: date) -> dict:
    """Spending charged to a vote head: expense bills, direct vouchers and stores issued."""
    spent: dict = defaultdict(int)
    expense_codes = set(ctx.db.scalars(select(Account.code).where(Account.tenant_id == ctx.tenant_id,
                                                                  Account.type == "expense")))
    for vh, code, amt in ctx.db.execute(select(SupplierBill.vote_head_id, SupplierBill.account_code,
                                               SupplierBill.amount_cents).where(
            SupplierBill.tenant_id == ctx.tenant_id, SupplierBill.status != "void",
            SupplierBill.bill_date.between(start, end))):
        if code in expense_codes:
            spent[vh] += amt
    for vh, amt in ctx.db.execute(select(PaymentVoucher.vote_head_id, func.sum(PaymentVoucher.amount_cents)).where(
            PaymentVoucher.tenant_id == ctx.tenant_id, PaymentVoucher.status == "paid",
            PaymentVoucher.bill_id.is_(None), PaymentVoucher.paid_on.between(start, end))
            .group_by(PaymentVoucher.vote_head_id)):
        spent[vh] += int(amt)
    for vh, amt in ctx.db.execute(select(StockMovement.vote_head_id, func.sum(-StockMovement.value_cents)).where(
            StockMovement.tenant_id == ctx.tenant_id, StockMovement.kind == "issue",
            StockMovement.move_date.between(start, end)).group_by(StockMovement.vote_head_id)):
        spent[vh] += int(amt)
    return spent


@router.get("/reports/vote-heads")
def vote_head_report(term_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    """Per vote head: billed, collected, budget, spent — the report boards and auditors ask for."""
    term = ctx.get(Term, term_id)
    start, end = term_period(ctx, term)
    billed = dict(ctx.db.execute(select(InvoiceLine.vote_head_id, func.sum(InvoiceLine.amount_cents))
                                 .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
                                 .where(Invoice.tenant_id == ctx.tenant_id, Invoice.term_id == term_id,
                                        Invoice.status == "open").group_by(InvoiceLine.vote_head_id)).all())
    collected = dict(ctx.db.execute(
        select(PaymentAllocation.vote_head_id, func.sum(PaymentAllocation.amount_cents))
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .where(Payment.tenant_id == ctx.tenant_id, Payment.status == "matched",
               func.date(Payment.received_at).between(start, end))
        .group_by(PaymentAllocation.vote_head_id)).all())
    budget = dict(ctx.db.execute(select(Budget.vote_head_id, Budget.amount_cents).where(
        Budget.tenant_id == ctx.tenant_id, Budget.term_id == term_id)).all())
    spent = _spent_by_vote_head(ctx, start, end)
    rows = []
    for vh in ctx.db.scalars(select(VoteHead).where(VoteHead.tenant_id == ctx.tenant_id).order_by(VoteHead.priority)):
        b, s = int(budget.get(vh.id, 0)), int(spent.get(vh.id, 0))
        rows.append({"vote_head_id": vh.id, "code": vh.code, "name": vh.name, "billed_cents": int(billed.get(vh.id, 0)),
                     "collected_cents": int(collected.get(vh.id, 0)), "budget_cents": b, "spent_cents": s,
                     "remaining_cents": b - s, "used_pct": round(s / b * 100, 1) if b else None,
                     "over_budget": bool(b and s > b)})
    if spent.get(None):
        rows.append({"vote_head_id": None, "code": "-", "name": "Not charged to a vote head", "billed_cents": 0,
                     "collected_cents": 0, "budget_cents": 0, "spent_cents": int(spent[None]),
                     "remaining_cents": -int(spent[None]), "used_pct": None, "over_budget": False})
    tot = {k: sum(r[k] for r in rows) for k in ("billed_cents", "collected_cents", "budget_cents", "spent_cents")}
    return {"term": {"id": term.id, "name": f"{term.name} {term.academic_year.year}", "start": start,
                     "end": end}, "rows": rows, "totals": tot}


# ------------------------------------------------------------------ financial statements

def _sums(ctx: Ctx, start: date | None, end: date) -> list[tuple]:
    q = (select(Account.code, Account.name, Account.type,
                func.coalesce(func.sum(JournalLine.debit_cents - JournalLine.credit_cents), 0))
         .join(JournalLine, JournalLine.account_id == Account.id)
         .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
         .where(Account.tenant_id == ctx.tenant_id, JournalEntry.entry_date <= end)
         .group_by(Account.code, Account.name, Account.type).order_by(Account.code))
    if start:
        q = q.where(JournalEntry.entry_date >= start)
    return [(c, n, t, int(v)) for c, n, t, v in ctx.db.execute(q)]


def income_statement_data(ctx: Ctx, start: date, end: date) -> dict:
    rows = _sums(ctx, start, end)
    income = [{"code": c, "name": n, "amount_cents": -v} for c, n, t, v in rows if t == "income" and v]
    expense = [{"code": c, "name": n, "amount_cents": v} for c, n, t, v in rows if t == "expense" and v]
    ti, te = sum(r["amount_cents"] for r in income), sum(r["amount_cents"] for r in expense)
    return {"from": start, "to": end, "income": income, "expenses": expense, "total_income_cents": ti,
            "total_expenses_cents": te, "surplus_cents": ti - te}


@router.get("/reports/income-statement")
def income_statement(date_from: date | None = None, date_to: date | None = None, term_id: int | None = None,
                     ctx: Ctx = Depends(require(*FINANCE))):
    if term_id:
        date_from, date_to = term_period(ctx, ctx.get(Term, term_id))
    date_to = date_to or date.today()
    return income_statement_data(ctx, date_from or date_to.replace(month=1, day=1), date_to)


def balance_sheet_data(ctx: Ctx, as_of: date) -> dict:
    rows = _sums(ctx, None, as_of)
    assets = [{"code": c, "name": n, "amount_cents": v} for c, n, t, v in rows if t == "asset" and v]
    liabilities = [{"code": c, "name": n, "amount_cents": -v} for c, n, t, v in rows if t == "liability" and v]
    equity = [{"code": c, "name": n, "amount_cents": -v} for c, n, t, v in rows if t == "equity" and v]
    surplus = -sum(v for c, n, t, v in rows if t in ("income", "expense"))
    equity.append({"code": "", "name": "Surplus / (deficit) to date", "amount_cents": surplus})
    ta = sum(r["amount_cents"] for r in assets)
    tl = sum(r["amount_cents"] for r in liabilities)
    te = sum(r["amount_cents"] for r in equity)
    return {"as_of": as_of, "assets": assets, "liabilities": liabilities, "equity": equity,
            "total_assets_cents": ta, "total_liabilities_cents": tl, "total_equity_cents": te,
            "balanced": ta == tl + te}


@router.get("/reports/balance-sheet")
def balance_sheet(as_of: date | None = None, ctx: Ctx = Depends(require(*FINANCE))):
    return balance_sheet_data(ctx, as_of or date.today())


# ------------------------------------------------------------------ bank reconciliation

def stmt_out(s: BankStatementLine) -> dict:
    return {"id": s.id, "account_code": s.account_code, "txn_date": s.txn_date, "description": s.description,
            "reference": s.reference, "amount_cents": s.amount_cents, "status": s.status,
            "journal_line_id": s.journal_line_id}


def _book_lines(ctx: Ctx, code: str, unmatched_only: bool = True, as_of: date | None = None):
    acct = ledger.account(ctx.db, ctx.tenant_id, code)
    q = (select(JournalLine, JournalEntry).join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
         .where(JournalLine.account_id == acct.id))
    if unmatched_only:
        q = q.outerjoin(BankStatementLine, BankStatementLine.journal_line_id == JournalLine.id).where(
            BankStatementLine.id.is_(None))
    if as_of:
        q = q.where(JournalEntry.entry_date <= as_of)
    return ctx.db.execute(q.order_by(JournalEntry.entry_date, JournalLine.id)).all()


def auto_match(ctx: Ctx, code: str, window_days: int = 4) -> int:
    """Match a statement line to the one book entry with the same amount within a few days.
    Ambiguous cases (two candidates) are left for a person."""
    open_lines = ctx.db.scalars(select(BankStatementLine).where(
        BankStatementLine.tenant_id == ctx.tenant_id, BankStatementLine.account_code == code,
        BankStatementLine.status == "unmatched")).all()
    book = [(jl, je) for jl, je in _book_lines(ctx, code)]
    used: set[int] = set()
    matched = 0
    for s in open_lines:
        cands = [jl for jl, je in book if jl.id not in used and jl.debit_cents - jl.credit_cents == s.amount_cents
                 and abs((je.entry_date - s.txn_date).days) <= window_days]
        if len(cands) == 1:
            s.journal_line_id, s.status = cands[0].id, "matched"
            used.add(cands[0].id)
            matched += 1
    ctx.db.flush()
    return matched


@router.post("/bank/import")
def bank_import(file: UploadFile = File(...), account_code: str = Form("1020"),
                      ctx: Ctx = Depends(require(*FINANCE))):
    """CSV or Excel bank statement: date, description, reference, and either amount or money in / money out."""
    if account_code not in ("1010", "1020"):
        raise HTTPException(422, "Statements can be imported for the bank (1020) or M-Pesa (1010) account")
    try:
        rows = read_table(file.filename or "x.csv", file.file.read())
    except Exception as exc:
        raise HTTPException(422, f"Could not read that file: {exc}")
    batch = f"{date.today():%Y%m%d}-{next_number(ctx.db, ctx.tenant_id, 'bank_batch')}"
    added, skipped, errors = 0, 0, []
    for i, raw in enumerate(rows, start=2):
        r = {str(k).strip().lower(): v for k, v in raw.items() if k is not None}
        pick = lambda *names: next((r[n] for n in names if r.get(n) not in (None, "")), None)  # noqa: E731
        try:
            d = _date(pick("date", "txn date", "transaction date", "value date", "posting date", "completion time"))
            amount = pick("amount")
            if amount is not None:
                cents = _money(amount)
            else:
                money_in = _money(pick("money in", "credit", "credits", "paid in", "deposit", "deposits") or 0)
                money_out = _money(pick("money out", "debit", "debits", "withdrawn", "withdrawal", "withdrawals")
                                   or 0)
                cents = money_in - abs(money_out)
        except ValueError as exc:
            errors.append({"row": i, "error": str(exc)})
            continue
        desc = str(pick("description", "narrative", "details", "particulars", "details/narrative") or "").strip()
        ref = pick("reference", "ref", "cheque no", "receipt no", "receipt no.", "transaction id")
        if d is None or not cents:
            if any(v not in (None, "") for v in r.values()):
                errors.append({"row": i, "error": "needs a date and a non-zero amount"})
            continue
        dup = ctx.db.scalar(select(BankStatementLine.id).where(
            BankStatementLine.tenant_id == ctx.tenant_id, BankStatementLine.account_code == account_code,
            BankStatementLine.txn_date == d, BankStatementLine.amount_cents == cents,
            BankStatementLine.description == desc[:300],
            BankStatementLine.reference == (str(ref)[:80] if ref else None)))
        if dup:
            skipped += 1
            continue
        ctx.db.add(BankStatementLine(tenant_id=ctx.tenant_id, account_code=account_code, txn_date=d,
                                     description=desc[:300] or "-", reference=str(ref)[:80] if ref else None,
                                     amount_cents=cents, batch=batch))
        added += 1
    ctx.db.flush()
    matched = auto_match(ctx, account_code)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "bank.imported", "account", None, added=added, matched=matched)
    ctx.db.commit()
    return {"added": added, "duplicates_skipped": skipped, "auto_matched": matched, "errors": errors[:50]}


@router.get("/bank/reconciliation")
def reconciliation(account_code: str = "1020", as_of: date | None = None, ctx: Ctx = Depends(require(*FINANCE))):
    as_of = as_of or date.today()
    stmt = ctx.db.scalars(select(BankStatementLine).where(
        BankStatementLine.tenant_id == ctx.tenant_id, BankStatementLine.account_code == account_code,
        BankStatementLine.txn_date <= as_of).order_by(BankStatementLine.txn_date, BankStatementLine.id)).all()
    statement_balance = sum(s.amount_cents for s in stmt if s.status != "ignored")
    book_balance = ledger.balance_of(ctx.db, ctx.tenant_id, account_code, as_of)
    uncleared = [{"journal_line_id": jl.id, "date": je.entry_date, "memo": je.memo,
                  "amount_cents": jl.debit_cents - jl.credit_cents} for jl, je in _book_lines(ctx, account_code,
                                                                                              as_of=as_of)]
    unmatched_stmt = [stmt_out(s) for s in stmt if s.status == "unmatched"]
    uncleared_total = sum(u["amount_cents"] for u in uncleared)
    unmatched_total = sum(s["amount_cents"] for s in unmatched_stmt)
    # book + items on the statement not yet in the books - items in the books not yet on the statement = statement
    adjusted = book_balance + unmatched_total - uncleared_total
    return {"account_code": account_code, "as_of": as_of, "statement_balance_cents": statement_balance,
            "book_balance_cents": book_balance, "uncleared_book_items": uncleared[-300:],
            "uncleared_total_cents": uncleared_total, "unmatched_statement_lines": unmatched_stmt,
            "unmatched_statement_total_cents": unmatched_total, "adjusted_book_balance_cents": adjusted,
            "difference_cents": statement_balance - adjusted,
            # with no statement imported only an empty account counts as reconciled
            "reconciled": not unmatched_stmt and statement_balance == adjusted and (bool(stmt) or book_balance == 0),
            "statement_lines": len(stmt),
            "has_statement": bool(stmt)}


class MatchIn(BaseModel):
    journal_line_id: int


@router.post("/bank/lines/{line_id}/match")
def match_line(line_id: int, body: MatchIn, ctx: Ctx = Depends(require(*FINANCE))):
    s = ctx.get(BankStatementLine, line_id)
    jl = ctx.get(JournalLine, body.journal_line_id)
    if jl.account.code != s.account_code:
        raise HTTPException(422, "That book entry is on a different account")
    if jl.debit_cents - jl.credit_cents != s.amount_cents:
        raise HTTPException(422, "The amounts differ; post the difference (e.g. bank charges) first")
    if ctx.db.scalar(select(BankStatementLine.id).where(BankStatementLine.journal_line_id == jl.id)):
        raise HTTPException(409, "That book entry is already matched")
    s.journal_line_id, s.status = jl.id, "matched"
    ctx.db.commit()
    return stmt_out(s)


class StmtPostIn(BaseModel):
    account_code: str  # the other side: 5180 bank charges, 4R02 other income, 1100 for an unidentified receipt...


@router.post("/bank/lines/{line_id}/post")
def post_from_statement(line_id: int, body: StmtPostIn, ctx: Ctx = Depends(require(*FINANCE))):
    """Book an item that is only on the statement (bank charges, interest) and match it in one step."""
    s = ctx.get(BankStatementLine, line_id)
    if s.status != "unmatched":
        raise HTTPException(409, "This line is already dealt with")
    try:
        other = ledger.account(ctx.db, ctx.tenant_id, body.account_code)
        bank = ledger.account(ctx.db, ctx.tenant_id, s.account_code)
        amt = s.amount_cents
        lines = [(bank, amt, 0), (other, 0, amt)] if amt > 0 else [(other, -amt, 0), (bank, 0, -amt)]
        entry = ledger.post(ctx.db, ctx.tenant_id, s.txn_date, f"Bank: {s.description}", "bank_line", s.id, lines)
    except ValueError as exc:
        _err(exc)
    bank_line = next(l for l in entry.lines if l.account_id == bank.id)
    s.journal_line_id, s.status = bank_line.id, "matched"
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "bank.posted", "bank_line", s.id, account=body.account_code)
    ctx.db.commit()
    return stmt_out(s)


@router.post("/bank/lines/{line_id}/ignore")
def ignore_line(line_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    s = ctx.get(BankStatementLine, line_id)
    s.status = "ignored" if s.status == "unmatched" else s.status
    ctx.db.commit()
    return stmt_out(s)


@router.post("/bank/lines/{line_id}/unmatch")
def unmatch_line(line_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    s = ctx.get(BankStatementLine, line_id)
    s.journal_line_id, s.status = None, "unmatched"
    ctx.db.commit()
    return stmt_out(s)


@router.post("/bank/auto-match")
def run_auto_match(account_code: str = "1020", ctx: Ctx = Depends(require(*FINANCE))):
    n = auto_match(ctx, account_code)
    ctx.db.commit()
    return {"auto_matched": n}


# ------------------------------------------------------------------ term close

@router.get("/term-close/{term_id}")
def term_close_pack(term_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    """Everything the bursar needs to close a term without a spreadsheet, with a checklist."""
    term = ctx.get(Term, term_id)
    start, end = term_period(ctx, term)
    tb = ledger.trial_balance(ctx.db, ctx.tenant_id, end)
    tb_ok = sum(r["debit_cents"] for r in tb) == sum(r["credit_cents"] for r in tb)
    unmatched = ctx.db.scalar(select(func.count()).where(Payment.tenant_id == ctx.tenant_id,
                                                         Payment.status == "unmatched")) or 0
    pending_vouchers = ctx.db.scalar(select(func.count()).where(
        PaymentVoucher.tenant_id == ctx.tenant_id, PaymentVoucher.status.in_(("prepared", "approved")))) or 0
    open_bills = ctx.db.scalars(select(SupplierBill).where(SupplierBill.tenant_id == ctx.tenant_id,
                                                           SupplierBill.status.in_(("unpaid", "part_paid")))).all()
    draft_payroll = ctx.db.scalar(select(func.count()).where(
        PayrollRun.tenant_id == ctx.tenant_id, PayrollRun.status == "draft",
        PayrollRun.period.between(start.replace(day=1), end))) or 0
    unremitted = [r.period for r in ctx.db.scalars(select(PayrollRun).where(
        PayrollRun.tenant_id == ctx.tenant_id, PayrollRun.status != "draft",
        PayrollRun.period.between(start.replace(day=1), end))) if len(r.remittances or {}) < 4]
    recs = {code: reconciliation(code, end, ctx) for code in ("1020", "1010")}
    arrears = sum(v for v in balances.balances_for(ctx.db, ctx.tenant_id).values() if v > 0)
    closed = (ctx.tenant.settings or {}).get("books_closed_through")
    checklist = [
        {"key": "tb", "label": "Trial balance balances", "ok": tb_ok},
        {"key": "unmatched", "label": "No unmatched receipts in the exceptions queue", "ok": unmatched == 0,
         "detail": f"{unmatched} waiting" if unmatched else None},
        {"key": "vouchers", "label": "No vouchers waiting for approval or payment", "ok": pending_vouchers == 0,
         "detail": f"{pending_vouchers} open" if pending_vouchers else None},
        {"key": "payroll", "label": "Payroll for the term approved", "ok": draft_payroll == 0,
         "detail": f"{draft_payroll} draft" if draft_payroll else None},
        {"key": "statutory", "label": "PAYE, NSSF, SHIF and housing levy remitted", "ok": not unremitted,
         "detail": ", ".join(f"{p:%b %Y}" for p in unremitted) or None},
    ]
    for code, label in (("1020", "Bank"), ("1010", "M-Pesa")):
        r = recs[code]
        checklist.append({"key": f"rec_{code}", "label": f"{label} reconciled to statement at term end",
                          "ok": r["reconciled"],
                          "detail": None if r["has_statement"] else "No statement imported"})
    return {"term": {"id": term.id, "name": f"{term.name} {term.academic_year.year}", "start": start, "end": end},
            "closed": bool(closed and date.fromisoformat(closed) >= end), "books_closed_through": closed,
            "checklist": checklist, "ready": all(c["ok"] for c in checklist),
            "income_statement": income_statement_data(ctx, start, end),
            "balance_sheet": balance_sheet_data(ctx, end),
            "trial_balance": tb,
            "vote_heads": vote_head_report(term_id, ctx),
            "fee_arrears_cents": arrears,
            "creditors": {"count": len(open_bills),
                          "total_cents": sum(b.amount_cents - b.paid_cents for b in open_bills)},
            "reconciliations": {c: {k: r[k] for k in ("statement_balance_cents", "book_balance_cents",
                                                       "difference_cents", "reconciled", "has_statement")}
                                for c, r in recs.items()}}


class CloseIn(BaseModel):
    force: bool = False


@router.post("/term-close/{term_id}")
def close_term(term_id: int, body: CloseIn, ctx: Ctx = Depends(require(*ADMIN))):
    """Lock the books up to the term's last day. Nothing can be posted on or before that date afterwards."""
    pack = term_close_pack(term_id, ctx)
    if not pack["ready"] and not body.force:
        failing = [c["label"] for c in pack["checklist"] if not c["ok"]]
        raise HTTPException(409, "Not ready to close: " + "; ".join(failing))
    end = pack["term"]["end"]
    current = (ctx.tenant.settings or {}).get("books_closed_through")
    if current and date.fromisoformat(current) >= end:
        raise HTTPException(409, f"The books are already closed up to {current}")
    log = list((ctx.tenant.settings or {}).get("books_close_log") or [])
    log.append({"term_id": term_id, "through": end.isoformat(), "previous": current})
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "books_closed_through": end.isoformat(),
                           "books_close_log": log}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "books.closed", "term", term_id, through=end, forced=body.force,
          failing=[c["key"] for c in pack["checklist"] if not c["ok"]])
    ctx.db.commit()
    return {"books_closed_through": end}


@router.post("/term-close/{term_id}/reopen")
def reopen_term(term_id: int, ctx: Ctx = Depends(require("director"))):
    """Undo the latest close, if it was this term's. Earlier closes stay in force."""
    ctx.get(Term, term_id)
    settings = dict(ctx.tenant.settings or {})
    log = list(settings.get("books_close_log") or [])
    if not log or log[-1]["term_id"] != term_id or log[-1]["through"] != settings.get("books_closed_through"):
        raise HTTPException(409, "Only the most recently closed term can be reopened")
    last = log.pop()
    settings["books_close_log"] = log
    if last["previous"]:
        settings["books_closed_through"] = last["previous"]
    else:
        settings.pop("books_closed_through", None)
    ctx.tenant.settings = settings
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "books.reopened", "term", term_id, back_to=last["previous"])
    ctx.db.commit()
    return {"books_closed_through": last["previous"]}
