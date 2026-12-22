"""Staff records, leave, and monthly payroll with statutory deductions."""
import csv
import io
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..deps import ADMIN, FINANCE, STAFF, Ctx, require
from ..config import get_settings
from ..models import (LeaveRequest, LeaveType, Membership, PayrollRun, Payslip, SalaryPayout, StaffPayItem, StaffProfile,
                      User)
from ..services import ledger, payouts, payroll
from ..util import audit, normalize_phone, now

router = APIRouter(prefix="/api/hr", tags=["hr"])

DEFAULT_LEAVE = [("Annual", 21, True), ("Sick", 14, True), ("Maternity", 90, True), ("Paternity", 14, True),
                 ("Compassionate", 5, True), ("Unpaid", 30, False)]


def _err(exc: Exception):
    raise HTTPException(409 if isinstance(exc, ledger.PeriodClosed) else 422, str(exc))


# ------------------------------------------------------------------ staff records

def staff_out(s: StaffProfile, full: bool = True) -> dict:
    d = {"id": s.id, "staff_no": s.staff_no, "full_name": s.full_name, "phone": s.phone, "employer": s.employer,
         "job_title": s.job_title, "department": s.department, "contract_type": s.contract_type,
         "contract_start": s.contract_start, "contract_end": s.contract_end, "is_active": s.is_active,
         "user_id": s.user_id}
    if full:
        d.update({"id_number": s.id_number, "kra_pin": s.kra_pin, "nssf_no": s.nssf_no, "shif_no": s.shif_no,
                  "tsc_no": s.tsc_no, "pay_method": s.pay_method, "bank_name": s.bank_name,
                  "bank_branch": s.bank_branch, "bank_account": s.bank_account, "mpesa_phone": s.mpesa_phone,
                  "basic_salary_cents": s.basic_salary_cents,
                  "pay_items": [{"id": i.id, "kind": i.kind, "name": i.name, "amount_cents": i.amount_cents,
                                 "taxable": i.taxable, "is_active": i.is_active} for i in s.pay_items]})
    return d


class StaffIn(BaseModel):
    full_name: str = Field(min_length=2)
    phone: str | None = None
    staff_no: str | None = None
    employer: str = Field("bom", pattern="^(tsc|bom|private)$")
    job_title: str | None = None
    department: str | None = None
    id_number: str | None = None
    kra_pin: str | None = Field(None, pattern=r"^[AP]\d{9}[A-Z]$")
    nssf_no: str | None = None
    shif_no: str | None = None
    tsc_no: str | None = None
    pay_method: str = Field("bank", pattern="^(bank|mpesa|cash)$")
    bank_name: str | None = None
    bank_branch: str | None = None
    bank_account: str | None = None
    mpesa_phone: str | None = None
    basic_salary_cents: int = Field(0, ge=0)
    contract_type: str = Field("permanent", pattern="^(permanent|contract|casual|intern)$")
    contract_start: date | None = None
    contract_end: date | None = None
    user_id: int | None = None


class StaffPatch(StaffIn):
    full_name: str | None = None  # type: ignore[assignment]
    is_active: bool | None = None


def _clean(data: dict) -> dict:
    for k in ("phone", "mpesa_phone"):
        if data.get(k):
            p = normalize_phone(data[k])
            if not p:
                raise HTTPException(422, f"{k.replace('_', ' ')}: enter a valid Kenyan phone number")
            data[k] = p
    if data.get("kra_pin"):
        data["kra_pin"] = data["kra_pin"].upper()
    return data


@router.get("/staff")
def list_staff(include_inactive: bool = False, ctx: Ctx = Depends(require(*STAFF))):
    q = select(StaffProfile).where(StaffProfile.tenant_id == ctx.tenant_id)
    if not include_inactive:
        q = q.where(StaffProfile.is_active)
    full = ctx.role in FINANCE
    today = date.today()
    out = []
    for s in ctx.db.scalars(q.order_by(StaffProfile.full_name)):
        d = staff_out(s, full)
        d["contract_expiring"] = bool(s.contract_end and s.contract_end <= today + timedelta(days=60))
        out.append(d)
    return out


def _check_user(ctx: Ctx, user_id: int) -> None:
    """A staff record links only to someone who works in this school, never to any account on ElimuBora."""
    if ctx.db.scalar(select(Membership.id).where(Membership.user_id == user_id, Membership.tenant_id == ctx.tenant_id,
                                                 Membership.role.in_(STAFF), Membership.is_active)) is None:
        raise HTTPException(404, "User not found")


@router.post("/staff")
def create_staff(body: StaffIn, ctx: Ctx = Depends(require(*FINANCE))):
    data = _clean(body.model_dump())
    if data.get("user_id"):
        _check_user(ctx, data["user_id"])
    elif data.get("phone"):
        u = ctx.db.scalar(select(User).where(User.phone == data["phone"]))
        data["user_id"] = u.id if u else None
    s = StaffProfile(tenant_id=ctx.tenant_id, **data)
    ctx.db.add(s)
    ctx.db.flush()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "staff_profile.created", "staff", s.id, name=s.full_name)
    ctx.db.commit()
    return staff_out(s)


@router.get("/staff/{staff_id}")
def get_staff(staff_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    s = ctx.get(StaffProfile, staff_id)
    d = staff_out(s)
    d["leave"] = leave_balances(ctx, s)
    ctx.db.commit()
    return d


@router.patch("/staff/{staff_id}")
def update_staff(staff_id: int, body: StaffPatch, ctx: Ctx = Depends(require(*FINANCE))):
    s = ctx.get(StaffProfile, staff_id)
    data = _clean(body.model_dump(exclude_unset=True))
    if data.get("user_id"):
        _check_user(ctx, data["user_id"])
    before = {k: getattr(s, k) for k in data}
    for k, v in data.items():
        setattr(s, k, v)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "staff_profile.updated", "staff", s.id,
          changes={k: [before[k], v] for k, v in data.items() if before[k] != v})
    ctx.db.commit()
    return staff_out(s)


class PayItemIn(BaseModel):
    kind: str = Field(pattern="^(earning|deduction)$")
    name: str = Field(min_length=2)
    amount_cents: int = Field(gt=0)
    taxable: bool = True


@router.post("/staff/{staff_id}/pay-items")
def add_pay_item(staff_id: int, body: PayItemIn, ctx: Ctx = Depends(require(*FINANCE))):
    s = ctx.get(StaffProfile, staff_id)
    item = StaffPayItem(tenant_id=ctx.tenant_id, staff_id=s.id, **body.model_dump())
    ctx.db.add(item)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "pay_item.added", "staff", s.id, **body.model_dump())
    ctx.db.commit()
    return {"id": item.id}


@router.delete("/pay-items/{item_id}")
def remove_pay_item(item_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    item = ctx.get(StaffPayItem, item_id)
    item.is_active = False
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "pay_item.removed", "staff", item.staff_id, name=item.name)
    ctx.db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ leave

def ensure_leave_types(ctx: Ctx) -> list[LeaveType]:
    types = ctx.db.scalars(select(LeaveType).where(LeaveType.tenant_id == ctx.tenant_id).order_by(LeaveType.id)).all()
    if not types:
        for name, days, paid in DEFAULT_LEAVE:
            ctx.db.add(LeaveType(tenant_id=ctx.tenant_id, name=name, days_per_year=days, is_paid=paid))
        ctx.db.flush()
        types = ctx.db.scalars(select(LeaveType).where(LeaveType.tenant_id == ctx.tenant_id)
                               .order_by(LeaveType.id)).all()
    return list(types)


def working_days(start: date, end: date) -> int:
    return sum(1 for i in range((end - start).days + 1) if (start + timedelta(days=i)).weekday() < 5)


def leave_balances(ctx: Ctx, s: StaffProfile, year: int | None = None) -> list[dict]:
    year = year or date.today().year
    used = dict(ctx.db.execute(select(LeaveRequest.leave_type_id, func.sum(LeaveRequest.days)).where(
        LeaveRequest.staff_id == s.id, LeaveRequest.status == "approved",
        func.extract("year", LeaveRequest.start_date) == year).group_by(LeaveRequest.leave_type_id)).all())
    return [{"leave_type_id": t.id, "name": t.name, "entitled": t.days_per_year, "used": int(used.get(t.id, 0)),
             "remaining": t.days_per_year - int(used.get(t.id, 0))} for t in ensure_leave_types(ctx)]


@router.get("/leave-types")
def leave_types(ctx: Ctx = Depends(require(*STAFF))):
    types = ensure_leave_types(ctx)
    ctx.db.commit()
    return [{"id": t.id, "name": t.name, "days_per_year": t.days_per_year, "is_paid": t.is_paid} for t in types]


class LeaveTypeIn(BaseModel):
    name: str
    days_per_year: int = Field(ge=0, le=366)
    is_paid: bool = True


@router.put("/leave-types/{type_id}")
def update_leave_type(type_id: int, body: LeaveTypeIn, ctx: Ctx = Depends(require(*ADMIN))):
    t = ctx.get(LeaveType, type_id)
    t.name, t.days_per_year, t.is_paid = body.name, body.days_per_year, body.is_paid
    ctx.db.commit()
    return {"ok": True}


def leave_out(r: LeaveRequest) -> dict:
    return {"id": r.id, "staff_id": r.staff_id, "staff": r.staff.full_name, "leave_type": r.leave_type.name,
            "leave_type_id": r.leave_type_id, "start_date": r.start_date, "end_date": r.end_date, "days": r.days,
            "reason": r.reason, "status": r.status, "created_at": r.created_at}


class LeaveIn(BaseModel):
    staff_id: int | None = None  # omitted = me
    leave_type_id: int
    start_date: date
    end_date: date
    reason: str | None = None


def my_profile(ctx: Ctx) -> StaffProfile | None:
    return ctx.db.scalar(select(StaffProfile).where(StaffProfile.tenant_id == ctx.tenant_id,
                                                    StaffProfile.user_id == ctx.user.id))


@router.post("/leave")
def request_leave(body: LeaveIn, ctx: Ctx = Depends(require(*STAFF))):
    if body.staff_id and ctx.role in (*ADMIN, "bursar"):
        s = ctx.get(StaffProfile, body.staff_id)
    else:
        s = my_profile(ctx)
        if s is None or (body.staff_id and body.staff_id != s.id):
            raise HTTPException(404, "No staff record is linked to your account. Ask the bursar to add one.")
    t = ctx.get(LeaveType, body.leave_type_id)
    if body.end_date < body.start_date:
        raise HTTPException(422, "The leave ends before it starts")
    days = working_days(body.start_date, body.end_date)
    if days == 0:
        raise HTTPException(422, "Those dates have no working days")
    overlap = ctx.db.scalar(select(LeaveRequest.id).where(
        LeaveRequest.staff_id == s.id, LeaveRequest.status.in_(("pending", "approved")),
        LeaveRequest.start_date <= body.end_date, LeaveRequest.end_date >= body.start_date))
    if overlap:
        raise HTTPException(409, "This overlaps another leave request")
    bal = next(b for b in leave_balances(ctx, s, body.start_date.year) if b["leave_type_id"] == t.id)
    if days > bal["remaining"]:
        raise HTTPException(422, f"Only {bal['remaining']} {t.name.lower()} leave day(s) left this year")
    r = LeaveRequest(tenant_id=ctx.tenant_id, staff_id=s.id, leave_type_id=t.id, start_date=body.start_date,
                     end_date=body.end_date, days=days, reason=body.reason)
    ctx.db.add(r)
    ctx.db.commit()
    return leave_out(r)


@router.get("/leave")
def list_leave(status: str | None = None, mine: bool = False, ctx: Ctx = Depends(require(*STAFF))):
    q = select(LeaveRequest).where(LeaveRequest.tenant_id == ctx.tenant_id)
    if mine or ctx.role not in (*ADMIN, "bursar", "deputy"):
        me = my_profile(ctx)
        q = q.where(LeaveRequest.staff_id == (me.id if me else -1))
    if status:
        q = q.where(LeaveRequest.status == status)
    return [leave_out(r) for r in ctx.db.scalars(q.order_by(LeaveRequest.start_date.desc()).limit(300))]


class DecideIn(BaseModel):
    decision: str = Field(pattern="^(approved|rejected|cancelled)$")


@router.post("/leave/{leave_id}/decide")
def decide_leave(leave_id: int, body: DecideIn, ctx: Ctx = Depends(require(*STAFF))):
    r = ctx.get(LeaveRequest, leave_id)
    me = my_profile(ctx)
    own = me is not None and me.id == r.staff_id
    if body.decision == "cancelled":
        if not (own or ctx.role in ADMIN) or r.status not in ("pending", "approved"):
            raise HTTPException(403, "You can only cancel your own pending or approved leave")
    else:
        if ctx.role not in (*ADMIN, "deputy"):
            raise HTTPException(403, "Only the head teacher or deputy approves leave")
        if own:
            raise HTTPException(403, "Someone else must approve your leave")
        if r.status != "pending":
            raise HTTPException(409, f"This request is already {r.status}")
    r.status, r.decided_by, r.decided_at = body.decision, ctx.user.id, now()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, f"leave.{body.decision}", "leave", r.id, staff_id=r.staff_id)
    ctx.db.commit()
    return leave_out(r)


@router.get("/me")
def my_hr(ctx: Ctx = Depends(require(*STAFF))):
    s = my_profile(ctx)
    if s is None:
        return {"profile": None, "leave": [], "payslips": []}
    slips = ctx.db.execute(select(Payslip, PayrollRun).join(PayrollRun).where(
        Payslip.staff_id == s.id, PayrollRun.status.in_(("approved", "paid"))).order_by(PayrollRun.period.desc())).all()
    out = staff_out(s, full=False)
    out["leave"] = leave_balances(ctx, s)
    ctx.db.commit()
    return {"profile": out, "payslips": [{"id": p.id, "period": r.period, "net_cents": p.net_cents,
                                          "gross_cents": p.gross_cents} for p, r in slips]}


# ------------------------------------------------------------------ payroll

def school_rates(ctx: Ctx, period: date) -> dict:
    return payroll.rates_for(period, (ctx.tenant.settings or {}).get("payroll"))


@router.get("/payroll/rates")
def get_rates(period: date | None = None, ctx: Ctx = Depends(require(*FINANCE))):
    period = period or date.today().replace(day=1)
    return {"rates": school_rates(ctx, period), "override": (ctx.tenant.settings or {}).get("payroll") or {},
            "versions": payroll.RATE_VERSIONS}


@router.put("/payroll/rates")
def set_rates(body: dict, ctx: Ctx = Depends(require(*ADMIN, "bursar"))):
    override = {k: v for k, v in body.items() if k in payroll.EDITABLE}
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "payroll": override}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "payroll.rates_overridden", "tenant", ctx.tenant_id, **override)
    ctx.db.commit()
    return {"override": override}


def run_out(r: PayrollRun, slips: bool = False) -> dict:
    tot = {k: sum(getattr(p, k) for p in r.payslips) for k in (
        "gross_cents", "paye_cents", "nssf_cents", "shif_cents", "ahl_cents", "other_deductions_cents", "net_cents",
        "employer_nssf_cents", "employer_ahl_cents")}
    d = {"id": r.id, "period": r.period, "status": r.status, "staff_count": len(r.payslips), "totals": tot,
         "rates_label": (r.rates or {}).get("label"), "remittances": r.remittances or {},
         "approved_at": r.approved_at, "paid_at": r.paid_at}
    if slips:
        d["payslips"] = [slip_out(p) for p in sorted(r.payslips, key=lambda p: p.staff.full_name)]
    return d


def slip_out(p: Payslip) -> dict:
    s = p.staff
    return {"id": p.id, "staff_id": s.id, "staff": s.full_name, "staff_no": s.staff_no, "kra_pin": s.kra_pin,
            "job_title": s.job_title, "pay_method": s.pay_method, **{k: getattr(p, k) for k in (
                "gross_cents", "taxable_cents", "paye_cents", "nssf_cents", "shif_cents", "ahl_cents",
                "other_deductions_cents", "net_cents", "employer_nssf_cents", "employer_ahl_cents")},
            "data": p.data}


def _compute_slips(ctx: Ctx, run: PayrollRun) -> list[str]:
    for p in list(run.payslips):
        ctx.db.delete(p)
    ctx.db.flush()
    run.rates = school_rates(ctx, run.period)
    warnings = []
    staff = ctx.db.scalars(select(StaffProfile).where(
        StaffProfile.tenant_id == ctx.tenant_id, StaffProfile.is_active, StaffProfile.employer != "tsc",
        StaffProfile.basic_salary_cents > 0)).all()
    for s in staff:
        items = [{"kind": i.kind, "name": i.name, "amount_cents": i.amount_cents, "taxable": i.taxable}
                 for i in s.pay_items if i.is_active]
        c = payroll.compute(s.basic_salary_cents, items, run.rates)
        if c["net_cents"] < 0:
            warnings.append(f"{s.full_name}: deductions exceed pay (net {c['net_cents'] / 100:,.0f})")
        if not s.kra_pin:
            warnings.append(f"{s.full_name}: no KRA PIN, PAYE return will be rejected")
        ctx.db.add(Payslip(tenant_id=ctx.tenant_id, run_id=run.id, staff_id=s.id, data=c, **{k: c[k] for k in (
            "gross_cents", "taxable_cents", "paye_cents", "nssf_cents", "shif_cents", "ahl_cents",
            "other_deductions_cents", "net_cents", "employer_nssf_cents", "employer_ahl_cents")}))
    ctx.db.flush()
    ctx.db.refresh(run)
    return warnings


class RunIn(BaseModel):
    period: date


@router.post("/payroll/runs")
def create_run(body: RunIn, ctx: Ctx = Depends(require(*FINANCE))):
    period = body.period.replace(day=1)
    run = PayrollRun(tenant_id=ctx.tenant_id, period=period, created_by=ctx.user.id)
    ctx.db.add(run)
    try:
        ctx.db.flush()
    except IntegrityError:
        ctx.db.rollback()
        raise HTTPException(409, f"There is already a payroll for {period:%B %Y}")
    warnings = _compute_slips(ctx, run)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "payroll.created", "payroll_run", run.id, period=period)
    ctx.db.commit()
    return {**run_out(run, True), "warnings": warnings}


@router.get("/payroll/runs")
def list_runs(ctx: Ctx = Depends(require(*FINANCE))):
    runs = ctx.db.scalars(select(PayrollRun).where(PayrollRun.tenant_id == ctx.tenant_id)
                          .order_by(PayrollRun.period.desc())).all()
    return [run_out(r) for r in runs]


@router.get("/payroll/runs/{run_id}")
def get_run(run_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    return run_out(ctx.get(PayrollRun, run_id), True)


@router.post("/payroll/runs/{run_id}/recalculate")
def recalculate(run_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    run = ctx.get(PayrollRun, run_id, lock=True)
    if run.status != "draft":
        raise HTTPException(409, "Only a draft payroll can be recalculated")
    warnings = _compute_slips(ctx, run)
    ctx.db.commit()
    return {**run_out(run, True), "warnings": warnings}


@router.delete("/payroll/runs/{run_id}")
def delete_run(run_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    run = ctx.get(PayrollRun, run_id, lock=True)
    if run.status != "draft":
        raise HTTPException(409, "An approved payroll cannot be deleted")
    ctx.db.delete(run)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "payroll.deleted", "payroll_run", run_id)
    ctx.db.commit()
    return {"ok": True}


def _period_end(period: date) -> date:
    return (period.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


@router.post("/payroll/runs/{run_id}/approve")
def approve_run(run_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    """Locks the payroll and posts it: Dr salaries and employer costs; Cr each statutory body and net pay."""
    run = ctx.get(PayrollRun, run_id, lock=True)
    if run.status != "draft":
        raise HTTPException(409, f"This payroll is already {run.status}")
    if not run.payslips:
        raise HTTPException(422, "There are no payslips in this payroll")
    if run.created_by == ctx.user.id and not (ctx.tenant.settings or {}).get("allow_self_approval"):
        raise HTTPException(403, "Someone other than the person who prepared the payroll must approve it")
    t = run_out(run)["totals"]
    a = lambda code: ledger.account(ctx.db, ctx.tenant_id, code)  # noqa: E731
    try:
        ledger.post(ctx.db, ctx.tenant_id, _period_end(run.period), f"Payroll {run.period:%B %Y}", "payroll", run.id, [
            (a("5000"), t["gross_cents"], 0),
            (a("5010"), t["employer_nssf_cents"] + t["employer_ahl_cents"], 0),
            (a("2100"), 0, t["paye_cents"]),
            (a("2110"), 0, t["nssf_cents"] + t["employer_nssf_cents"]),
            (a("2120"), 0, t["shif_cents"]),
            (a("2130"), 0, t["ahl_cents"] + t["employer_ahl_cents"]),
            (a("2140"), 0, t["other_deductions_cents"]),
            (a("2150"), 0, t["net_cents"]),
        ])
    except ValueError as exc:
        _err(exc)
    run.status, run.approved_by, run.approved_at = "approved", ctx.user.id, now()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "payroll.approved", "payroll_run", run.id, net=t["net_cents"])
    ctx.db.commit()
    return run_out(run)


class PayIn(BaseModel):
    method: str = Field("bank", pattern="^(bank|mpesa|cash|cheque)$")
    paid_on: date | None = None
    reference: str | None = None


@router.post("/payroll/runs/{run_id}/pay")
def pay_run(run_id: int, body: PayIn, ctx: Ctx = Depends(require(*FINANCE))):
    run = ctx.get(PayrollRun, run_id, lock=True)
    if run.status != "approved":
        raise HTTPException(409, "Approve the payroll before paying it")
    to_phones, waiting = payouts.paid_total(ctx.db, run.id)
    if waiting:
        raise HTTPException(409, f"{waiting} salary payment(s) to phones are still waiting for Safaricom's answer. "
                                 "Settle them under M-Pesa salaries first.")
    net = run_out(run)["totals"]["net_cents"] - to_phones  # what M-Pesa already paid is already in the books
    try:
        if net > 0:
            ledger.ensure_cash(ctx.db, ctx.tenant_id, ledger.PAY_ACCOUNT[body.method], net)
            ledger.post(ctx.db, ctx.tenant_id, body.paid_on or date.today(),
                        f"Salaries paid {run.period:%B %Y} {body.reference or ''}".strip(), "payroll_pay", run.id,
                        [(ledger.account(ctx.db, ctx.tenant_id, "2150"), net, 0),
                         (ledger.account(ctx.db, ctx.tenant_id, ledger.PAY_ACCOUNT[body.method]), 0, net)])
    except ValueError as exc:
        _err(exc)
    run.status, run.paid_at = "paid", now()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "payroll.paid", "payroll_run", run.id, net=net, method=body.method)
    ctx.db.commit()
    return run_out(run)


# ================================================================== salaries to phones (M-Pesa B2C)

@router.get("/payroll/runs/{run_id}/mpesa-payouts")
def list_payouts(run_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    run = ctx.get(PayrollRun, run_id)
    rows = ctx.db.scalars(select(SalaryPayout).where(SalaryPayout.run_id == run.id).order_by(SalaryPayout.id)).all()
    names = {p.id: p.staff.full_name for p in run.payslips}
    due = [p for p in run.payslips if p.staff.pay_method == "mpesa"]
    return {"available": payouts.available(ctx.db, ctx.tenant_id), "simulated": get_settings().mpesa_env == "simulate",
            "can_send": ctx.role in ADMIN, "mpesa_staff": len(due),
            "mpesa_net_cents": sum(p.net_cents // 100 * 100 for p in due),
            "payouts": [{**payouts.payout_out(p), "name": names.get(p.payslip_id)} for p in rows]}


@router.post("/payroll/runs/{run_id}/mpesa-payouts")
def send_payouts(run_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    """Send the approved salaries of staff paid by M-Pesa to their phones. Only the director or principal: the
    phone numbers can be edited by the bursar, so the person who sends is not the one who could change them."""
    run = ctx.get(PayrollRun, run_id)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "payroll.b2c_started", "payroll_run", run.id)
    ctx.db.commit()
    try:
        out = payouts.send_run(ctx.db, run, ctx.user.id)
    except payouts.PayoutError as exc:
        raise HTTPException(409, str(exc))
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "payroll.b2c_sent", "payroll_run", run.id, sent=out["sent"],
          failed=len(out["failed"]))
    ctx.db.commit()
    return {**out, **list_payouts(run_id, ctx)}


class ResolveIn(BaseModel):
    outcome: str = Field(pattern="^(paid|failed)$")
    receipt: str | None = Field(None, max_length=30)


@router.post("/mpesa-payouts/{payout_id}/resolve")
def resolve_payout(payout_id: int, body: ResolveIn, ctx: Ctx = Depends(require(*ADMIN))):
    p = ctx.get(SalaryPayout, payout_id, lock=True)
    try:
        payouts.resolve(ctx.db, p, body.outcome, (body.receipt or "").strip().upper() or None)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "payroll.b2c_resolved", "salary_payout", p.id, outcome=body.outcome,
          receipt=body.receipt)
    ctx.db.commit()
    return payouts.payout_out(p)


REMIT = {"paye": ("2100", ("paye_cents",), "KRA PAYE"),
         "nssf": ("2110", ("nssf_cents", "employer_nssf_cents"), "NSSF"),
         "shif": ("2120", ("shif_cents",), "SHA (SHIF)"),
         "ahl": ("2130", ("ahl_cents", "employer_ahl_cents"), "Housing levy"),
         "other": ("2140", ("other_deductions_cents",), "Other deductions")}


class RemitIn(PayIn):
    kind: str = Field(pattern="^(paye|nssf|shif|ahl|other)$")


@router.post("/payroll/runs/{run_id}/remit")
def remit(run_id: int, body: RemitIn, ctx: Ctx = Depends(require(*FINANCE))):
    """Record paying a statutory body (due by the 9th of the next month)."""
    run = ctx.get(PayrollRun, run_id, lock=True)
    if run.status == "draft":
        raise HTTPException(409, "Approve the payroll first")
    if body.kind in (run.remittances or {}):
        raise HTTPException(409, f"{REMIT[body.kind][2]} for this month is already recorded as paid")
    code, fields, label = REMIT[body.kind]
    totals = run_out(run)["totals"]
    amount = sum(totals[f] for f in fields)
    if amount <= 0:
        raise HTTPException(422, "Nothing to remit")
    paid_on = body.paid_on or date.today()
    try:
        ledger.ensure_cash(ctx.db, ctx.tenant_id, ledger.PAY_ACCOUNT[body.method], amount)
        ledger.post(ctx.db, ctx.tenant_id, paid_on, f"{label} {run.period:%B %Y} {body.reference or ''}".strip(),
                    "payroll_remit", run.id,
                    [(ledger.account(ctx.db, ctx.tenant_id, code), amount, 0),
                     (ledger.account(ctx.db, ctx.tenant_id, ledger.PAY_ACCOUNT[body.method]), 0, amount)])
    except ValueError as exc:
        _err(exc)
    run.remittances = {**(run.remittances or {}), body.kind: {"date": paid_on.isoformat(), "amount_cents": amount,
                                                               "reference": body.reference}}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "payroll.remitted", "payroll_run", run.id, kind=body.kind,
          amount=amount)
    ctx.db.commit()
    return run_out(run)


@router.get("/payslips/{slip_id}")
def payslip(slip_id: int, ctx: Ctx = Depends(require(*STAFF))):
    p = ctx.get(Payslip, slip_id)
    if ctx.role not in FINANCE:
        me = my_profile(ctx)
        if me is None or me.id != p.staff_id or p.run.status == "draft":
            raise HTTPException(404, "Payslip not found")
    return {**slip_out(p), "period": p.run.period, "status": p.run.status,
            "school": {"name": ctx.tenant.name, "address": ctx.tenant.address},
            "staff_detail": {"nssf_no": p.staff.nssf_no, "shif_no": p.staff.shif_no, "id_number": p.staff.id_number,
                             "bank": " ".join(x for x in (p.staff.bank_name, p.staff.bank_account) if x) or None,
                             "mpesa": p.staff.mpesa_phone}}


EXPORTS = {
    "bank": (["Name", "Staff no", "Method", "Bank", "Branch", "Account", "M-Pesa", "Net pay"],
             lambda p: [p.staff.full_name, p.staff.staff_no, p.staff.pay_method, p.staff.bank_name,
                        p.staff.bank_branch, p.staff.bank_account, p.staff.mpesa_phone, p.net_cents / 100]),
    "paye": (["KRA PIN", "Name", "Resident", "Gross pay", "NSSF", "SHIF", "Housing levy", "Taxable pay",
              "Tax charged", "Personal relief", "PAYE"],
             lambda p: [p.staff.kra_pin, p.staff.full_name, "Resident", p.gross_cents / 100, p.nssf_cents / 100,
                        p.shif_cents / 100, p.ahl_cents / 100, p.taxable_cents / 100,
                        p.data["tax_before_relief_cents"] / 100, p.data["personal_relief_cents"] / 100,
                        p.paye_cents / 100]),
    "nssf": (["Payroll no", "Name", "ID number", "KRA PIN", "NSSF no", "Gross pay", "Tier I employee",
              "Tier II employee", "Employer"],
             lambda p: [p.staff.staff_no, p.staff.full_name, p.staff.id_number, p.staff.kra_pin, p.staff.nssf_no,
                        p.gross_cents / 100, p.data["nssf_tier1_cents"] / 100, p.data["nssf_tier2_cents"] / 100,
                        p.employer_nssf_cents / 100]),
    "shif": (["Payroll no", "Name", "ID number", "SHIF no", "Gross pay", "SHIF"],
             lambda p: [p.staff.staff_no, p.staff.full_name, p.staff.id_number, p.staff.shif_no,
                        p.gross_cents / 100, p.shif_cents / 100]),
    # for the M-Pesa business portal's bulk payment upload; staff paid by bank or cash are left out
    "mpesa": (["Phone", "Amount", "Name", "Reference"],
              lambda p: [normalize_phone(p.staff.mpesa_phone or p.staff.phone or ""), round(p.net_cents / 100),
                         p.staff.full_name, f"Salary {p.run.period:%b %Y}"] if p.staff.pay_method == "mpesa" else None),
    "ahl": (["ID number", "Name", "KRA PIN", "Gross pay", "Employee levy", "Employer levy"],
            lambda p: [p.staff.id_number, p.staff.full_name, p.staff.kra_pin, p.gross_cents / 100,
                       p.ahl_cents / 100, p.employer_ahl_cents / 100]),
}


@router.get("/payroll/runs/{run_id}/export/{kind}.csv")
def export_run(run_id: int, kind: str, ctx: Ctx = Depends(require(*FINANCE))):
    if kind not in EXPORTS:
        raise HTTPException(404, "Unknown export")
    run = ctx.get(PayrollRun, run_id)
    head, row = EXPORTS[kind]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    for p in sorted(run.payslips, key=lambda p: p.staff.full_name):
        if (r := row(p)) is not None:
            w.writerow(r)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers={
        "Content-Disposition": f"attachment; filename={kind}-{run.period:%Y-%m}.csv"})
