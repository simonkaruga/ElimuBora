"""ElimuBora's own billing of schools: plans and what they switch on, trials, invoices, payments, reminders.

A school's standing is worked out from its data each time (trial dates, unpaid invoices, an admin's
suspension), so there is no status to fall out of step:

    trial     every Complete feature until trial_ends_on; nothing is billed
    active    the features of its plan
    past_due  an invoice is past its due date: a banner, nothing switched off yet
    locked    grace_days after the due date: staff accounts are read-only until it is paid, with a
              reminder every locked_remind_days; after staff_block_days more, only the director can sign
              in (to pay or take the school's records), and after followup_after_locked_days ElimuBora is
              alerted to call. Nobody is ever cut off automatically beyond that: suspension is a person's call
    suspended / churned   set by an ElimuBora admin: read-only

Parents, learners and M-Pesa callbacks are never blocked by billing, so fees keep coming in, and every
school can always export its data.
"""
import logging
import re
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (AgentCommission, AgentSchool, Learner, Membership, PlatformAllocation, PlatformInvoice,
                      PlatformPayment, PlatformStkRequest, PlatformUser, Tenant, Term, User)
from ..util import kes, normalize_phone, now

log = logging.getLogger("elimubora.billing")

PLANS = {
    "free": {"name": "Free", "rate_cents": 0,
             "summary": "Learner records, attendance, CBE and 8-4-4 report cards, parent app (view only)"},
    "core": {"name": "Core", "rate_cents": 10000,
             "summary": "Free plus fees, M-Pesa, bank and eCitizen matching, STK push, arrears engine, exams and "
                        "analytics, SMS and WhatsApp"},
    "complete": {"name": "Complete", "rate_cents": 18000,
                 "summary": "Core plus accounting, payroll, capitation and vote heads, KEMIS register, transport, "
                            "boarding, stores, multi-branch"},
}
RANK = {"free": 0, "core": 1, "complete": 2}
COMMISSION_DAYS = 365  # agents earn on invoices issued in a school's first year
TERMS_A_YEAR = 3
YEAR = "year"  # invoice kind: three terms paid ahead at a discount. Unpaid it is only an offer: never owed

# What each paid feature needs. The master plan's pricing table names most of them; homework and quizzes,
# timetables, insights, the assistant, HR and the library are not in it and are placed here by judgement.
FEATURES = {
    "fees": ("core", "Fees, invoices and M-Pesa"),
    "messaging": ("core", "SMS and WhatsApp messages"),
    "exam_analysis": ("core", "Exam analysis"),
    "insights": ("core", "Ask the data, early warnings and trends"),
    "learning": ("core", "Homework and quizzes"),
    "timetable": ("core", "Timetables"),
    "assistant": ("core", "The parent assistant on WhatsApp and SMS"),
    "accounting": ("complete", "Accounting, expenses and bank reconciliation"),
    "hr": ("complete", "Staff records, leave and payroll"),
    "compliance": ("complete", "Capitation, vote-head books and the KEMIS register"),
    "operations": ("complete", "Transport, boarding, library, stores and pocket money"),
    "branches": ("complete", "Branches and the group view"),
}

# API paths and the feature they belong to; the first match wins. Paths not listed are in every plan.
RULES = [(re.compile(p), f) for p, f in [
    (r"^/api/finance/", "fees"),
    (r"^/api/mpesa/(stk|simulate|register-urls)", "fees"),
    (r"^/api/setup/fee-structures", "fees"),
    (r"^/api/learners/\d+/(statement|optional-items|discounts)", "fees"),
    (r"^/api/parent/(pay|receipts)", "fees"),
    (r"^/api/parent/children/\d+/statement", "fees"),
    (r"^/api/parent/children/\d+/(wallet|bus)", "operations"),
    (r"^/api/messages/bulk", "messaging"),
    (r"^/api/academics/exams/\d+/analysis", "exam_analysis"),
    (r"^/api/insights/", "insights"),
    (r"^/api/lms/", "learning"),
    (r"^/api/timetable(/|$)", "timetable"),
    (r"^/api/gate/", "operations"),
    (r"^/iclock/", "operations"),
    (r"^/api/assistant/", "assistant"),
    (r"^/api/accounting/", "accounting"),
    (r"^/api/hr/", "hr"),
    (r"^/api/compliance/", "compliance"),
    (r"^/api/ops/", "operations"),
    (r"^/api/(branches|group)(/|$)", "branches"),
]]

# Still writable when a school is read-only: signing in and account security, paying ElimuBora, export.
READ_ONLY_OPEN = re.compile(r"^/api/(auth/|subscription|export|jobs|insights/)")  # insights only reads
# Messages that go out on every plan: sign-in codes, staff invitations and ElimuBora's own billing notes.
ALWAYS_SENT = {"otp", "welcome", "billing"}
STAGES = ["issued", "due_soon", "overdue", "locked", "blocked"]
REPEATING = ("locked", "blocked")  # stages whose reminder is sent again every locked_remind_days
# Who can still sign in once staff are shut out: the director, to pay or export; parents and learners; support.
NEVER_BLOCKED = ("director", "parent", "learner", "support")


def plan_code(t: Tenant) -> str:
    return t.plan if t.plan in PLANS else "core"


def in_trial(t: Tenant, today: date | None = None) -> bool:
    return bool(t.trial_ends_on and (today or date.today()) <= t.trial_ends_on)


def effective_plan(t: Tenant, today: date | None = None) -> str:
    return "complete" if in_trial(t, today) else plan_code(t)


def storage_limit(t: Tenant, today: date | None = None) -> int:
    """Bytes of uploaded files the school may keep. Going over (after a downgrade) deletes nothing: it only
    stops new uploads."""
    mb = t.storage_limit_mb
    if mb is None:
        mb = getattr(get_settings(), f"storage_mb_{effective_plan(t, today)}")
    return mb * 1024 * 1024


def allows(t: Tenant, feature: str, today: date | None = None) -> bool:
    return RANK[effective_plan(t, today)] >= RANK[FEATURES[feature][0]]


def features(t: Tenant, today: date | None = None) -> list[str]:
    return [f for f in FEATURES if allows(t, f, today)]


def feature_for(path: str) -> str | None:
    for rx, f in RULES:
        if rx.match(path):
            return f
    return None


def owed(db: Session, tenant_id: int) -> tuple[int, date | None]:
    """(amount still unpaid, the earliest due date among unpaid invoices)."""
    left, due = db.execute(select(func.coalesce(func.sum(PlatformInvoice.amount_cents - PlatformInvoice.paid_cents), 0),
                                  func.min(PlatformInvoice.due_on))
                           .where(PlatformInvoice.tenant_id == tenant_id, PlatformInvoice.status == "unpaid",
                                  PlatformInvoice.kind != YEAR)).one()
    return int(left), due


def state(db: Session, t: Tenant, today: date | None = None) -> dict:
    today = today or date.today()
    s = get_settings()
    admin = (t.settings or {}).get("platform_status", "active")
    left, due = owed(db, t.id)
    overdue_days = (today - due).days if due and due < today else 0
    locks_on = due + timedelta(days=s.grace_days) if due else None
    trial = in_trial(t, today)
    if admin in ("suspended", "churned"):
        status = admin
    elif overdue_days > s.grace_days:
        status = "locked"
    elif overdue_days > 0:
        status = "past_due"
    else:
        status = "trial" if trial else "active"
    locked_days = overdue_days - s.grace_days if status == "locked" else 0
    blocks_on = due + timedelta(days=s.grace_days + s.staff_block_days + 1) if due and s.staff_block_days > 0 else None
    plan = effective_plan(t, today)
    out = {"status": status, "read_only": status in ("locked", "suspended", "churned"),
           "plan": plan_code(t), "effective_plan": plan, "pending_plan": t.pending_plan,
           "trial_ends_on": t.trial_ends_on if trial else None,
           "trial_days_left": (t.trial_ends_on - today).days if trial else None,
           "unpaid_cents": left, "next_due_on": due, "locks_on": locks_on if status == "past_due" else None,
           "locked_days": locked_days,
           "staff_blocked": bool(status == "locked" and blocks_on and today >= blocks_on),  # first day only the director
           "blocks_on": blocks_on if status in ("past_due", "locked") else None,
           "features": features(t, today)}
    out["message"] = _message(out)
    return out


def _message(st: dict) -> str | None:
    if st["status"] == "trial":
        days = st["trial_days_left"]
        return (f"Free trial of every feature: {days} day{'s' if days != 1 else ''} left. "
                f"After it you are on the {PLANS[st['plan']]['name']} plan.")
    if st["status"] == "past_due":
        return (f"An ElimuBora invoice of {kes(st['unpaid_cents'])} is overdue. Pay by {st['locks_on']:%d %b %Y} "
                "to keep full access.")
    if st["staff_blocked"]:
        return (f"Paused: {kes(st['unpaid_cents'])} owed to ElimuBora has been unpaid for {st['locked_days']} days "
                "past its grace period, so only the director can sign in. Parents can still pay fees. The director "
                "can pay under School setup › Plan & billing, or download the school's records; access returns at "
                "once when it is paid.")
    if st["status"] == "locked":
        later = (f" From {st['blocks_on']:%d %b %Y} only the director can sign in."
                 if st["blocks_on"] else "")
        return (f"Read-only: {kes(st['unpaid_cents'])} owed to ElimuBora is past its grace period. Parents can "
                f"still pay fees.{later} Pay under School setup › Plan & billing to restore access at once.")
    if st["status"] in ("suspended", "churned"):
        return "This school's ElimuBora account is suspended, so it is read-only. Contact ElimuBora."
    return None


def enforce(db: Session, t: Tenant, role: str, method: str, path: str) -> dict:
    """Called for every signed-in school request: the plan's features, and read-only when unpaid."""
    st = state(db, t)
    feature = feature_for(path)
    if feature and feature not in st["features"]:
        need = PLANS[FEATURES[feature][0]]["name"]
        raise HTTPException(402, f"{FEATURES[feature][1]}: not in your plan. This needs the {need} plan; a "
                                 "director can upgrade under School setup › Plan & billing.")
    if (st["read_only"] and method not in ("GET", "HEAD", "OPTIONS") and role not in ("parent", "learner")
            and not READ_ONLY_OPEN.match(path)):
        raise HTTPException(402, st["message"])
    if st["staff_blocked"] and role not in NEVER_BLOCKED and not path.startswith("/api/auth/"):
        raise HTTPException(402, st["message"])
    return st


# ----------------------------------------------------------------------------------------------- invoices

def active_learners(db: Session, tenant_id: int) -> int:
    return int(db.scalar(select(func.count()).where(Learner.tenant_id == tenant_id, Learner.status == "active"))
               or 0)


def school_period(db: Session, tenant_id: int, on: date) -> str:
    """The billing period a school is in: its current term (e.g. 2027-T1), or the calendar quarter."""
    t = db.scalar(select(Term).where(Term.tenant_id == tenant_id, Term.is_current))
    if t:
        return f"{t.start_date.year}-T{t.number}"
    return f"{on.year}-Q{(on.month - 1) // 3 + 1}"


def term_invoice(db: Session, tenant_id: int, period: str) -> PlatformInvoice | None:
    return db.scalar(select(PlatformInvoice).where(PlatformInvoice.tenant_id == tenant_id,
                                                   PlatformInvoice.period == period, PlatformInvoice.kind == "term",
                                                   PlatformInvoice.status != "void"))


def _new_invoice(db: Session, t: Tenant, on: date, period: str, kind: str, plan: str, learners: int,
                 rate_cents: int, due_days: int | None = None, amount_cents: int | None = None,
                 reference: str | None = None) -> PlatformInvoice:
    seq = db.scalar(text("SELECT nextval('platform_invoice_seq')"))
    days = get_settings().invoice_due_days if due_days is None else due_days
    amount = learners * rate_cents if amount_cents is None else amount_cents
    inv = PlatformInvoice(tenant_id=t.id, number=f"EB-{on.year}-{seq:05d}", period=period, kind=kind, plan=plan,
                          learners=learners, rate_cents=rate_cents, amount_cents=amount, reference=reference,
                          issued_on=on, due_on=on + timedelta(days=days))
    if amount == 0:
        inv.status, inv.paid_on = "paid", on
    db.add(inv)
    db.flush()
    use_credit(db, t.id)
    return inv


def issue_invoice(db: Session, t: Tenant, on: date | None = None) -> PlatformInvoice | None:
    """Bill a school for its current period: active learners x plan price. Idempotent per school and period.
    Nothing is billed during a trial, on the Free plan, or while suspended."""
    on = on or date.today()
    if (t.settings or {}).get("platform_status") in ("suspended", "churned") or in_trial(t, on):
        return None
    period = school_period(db, t.id, on)
    if db.scalar(select(PlatformInvoice.id).where(PlatformInvoice.tenant_id == t.id, PlatformInvoice.kind == "term",
                                                  PlatformInvoice.period == period)):
        return None  # already billed, or voided by an admin: a voided term is waived, not billed again
    if t.pending_plan:  # a downgrade chosen last term starts with this term
        t.plan, t.pending_plan = t.pending_plan, None
    rate = PLANS[plan_code(t)]["rate_cents"]
    learners = active_learners(db, t.id)
    if rate == 0 or learners == 0:
        return None
    paid_ahead = (t.settings or {}).get("prepaid") or {}
    if paid_ahead.get("terms_left", 0) > 0:
        return _prepaid_term(db, t, on, period, learners, rate, paid_ahead)
    # the first invoice after a free trial is due sooner: the school has already had a month to try it
    first = t.trial_ends_on is not None and not db.scalar(
        select(PlatformInvoice.id).where(PlatformInvoice.tenant_id == t.id).limit(1))
    return _new_invoice(db, t, on, period, "term", plan_code(t), learners, rate,
                        get_settings().first_invoice_due_days if first else None)


# ----------------------------------------------------------------------------------------------- a year ahead

def annual_pct(t: Tenant) -> int:
    pct = (t.settings or {}).get("annual_discount_pct")
    return int(get_settings().annual_discount_pct if pct is None else pct)


def discounted(rate_cents: int, pct: int) -> int:
    return round(rate_cents * (100 - pct) / 100)


def year_quote(db: Session, t: Tenant) -> dict | None:
    """What three terms cost paid at once, for today's active learners on the school's plan."""
    plan, pct = plan_code(t), annual_pct(t)
    rate, learners = PLANS[plan]["rate_cents"], active_learners(db, t.id)
    if rate == 0 or learners == 0:
        return None
    full = learners * rate * TERMS_A_YEAR
    rate_year = discounted(rate, pct) * TERMS_A_YEAR
    return {"plan": plan, "learners": learners, "terms": TERMS_A_YEAR, "pct": pct, "full_cents": full,
            "amount_cents": learners * rate_year, "saving_cents": full - learners * rate_year,
            "rate_year_cents": rate_year}


def open_year_offer(db: Session, tenant_id: int) -> PlatformInvoice | None:
    return db.scalar(select(PlatformInvoice).where(PlatformInvoice.tenant_id == tenant_id,
                                                   PlatformInvoice.kind == YEAR, PlatformInvoice.status == "unpaid"))


def offer_year(db: Session, t: Tenant, on: date | None = None) -> PlatformInvoice:
    """An invoice for the next three terms at the annual discount. Until it is paid it is only an offer: it
    never makes a school overdue or read-only, and it lapses after year_offer_days."""
    on = on or date.today()
    if (t.settings or {}).get("platform_status") in ("suspended", "churned"):
        raise HTTPException(409, "This school's account is suspended. Contact ElimuBora.")
    left = ((t.settings or {}).get("prepaid") or {}).get("terms_left", 0)
    if left:
        raise HTTPException(409, f"Already paid ahead: {left} term{'s' if left != 1 else ''} still covered")
    if (inv := open_year_offer(db, t.id)) is not None:
        return inv
    q = year_quote(db, t)
    if q is None:
        raise HTTPException(409, "Nothing to pay ahead for: the Free plan, or no active learners")
    return _new_invoice(db, t, on, f"{on.year}-YEAR", YEAR, q["plan"], q["learners"], q["rate_year_cents"],
                        get_settings().year_offer_days)


def _start_year(db: Session, inv: PlatformInvoice) -> None:
    """A year paid: the next three term invoices are covered for these learners."""
    t = db.get(Tenant, inv.tenant_id)
    t.settings = {**(t.settings or {}), "prepaid": {
        "invoice": inv.number, "terms_left": TERMS_A_YEAR, "learners": inv.learners, "plan": inv.plan,
        "pct": annual_pct(t)}}


def _prepaid_term(db: Session, t: Tenant, on: date, period: str, learners: int, rate: int,
                  ahead: dict) -> PlatformInvoice:
    """A term already paid for. Only learners beyond those paid for are billed, at the same discount; a move
    up to a dearer plan bills the difference for the paid learners too. Nothing is refunded for fewer."""
    pct, covered = int(ahead.get("pct", 0)), min(learners, int(ahead.get("learners", 0)))
    now_rate = discounted(rate, pct)
    paid_rate = discounted(PLANS.get(ahead.get("plan"), PLANS["core"])["rate_cents"], pct)
    amount = (learners - covered) * now_rate + covered * max(0, now_rate - paid_rate)
    t.settings = {**(t.settings or {}), "prepaid": {**ahead, "terms_left": int(ahead["terms_left"]) - 1}}
    return _new_invoice(db, t, on, period, "term", plan_code(t), learners, rate, amount_cents=amount,
                        reference=ahead.get("invoice"))


def lapse_year_offers(db: Session, t: Tenant, today: date) -> None:
    inv = open_year_offer(db, t.id)
    if inv is not None and today > inv.due_on:
        void_invoice(db, inv)  # money paid towards it goes back to the school's credit


def billed_rate(db: Session, tenant_id: int, period: str) -> int:
    """Price per learner already billed for a period: the term invoice plus any upgrade invoices."""
    return int(db.scalar(select(func.coalesce(func.sum(PlatformInvoice.rate_cents), 0)).where(
        PlatformInvoice.tenant_id == tenant_id, PlatformInvoice.period == period,
        PlatformInvoice.status != "void")) or 0)


def _settle(db: Session, inv: PlatformInvoice, paid_on: date, reference: str | None) -> AgentCommission | None:
    """An invoice is fully paid: close it and credit the agent who brought the school in (first year only)."""
    inv.status, inv.paid_on = "paid", paid_on
    inv.reference = inv.reference or reference
    if inv.kind == YEAR:
        _start_year(db, inv)
    link = db.scalar(select(AgentSchool).where(AgentSchool.tenant_id == inv.tenant_id))
    if link is None or inv.issued_on > link.signed_on + timedelta(days=COMMISSION_DAYS):
        return None
    agent = db.get(PlatformUser, link.agent_id)
    c = AgentCommission(agent_id=agent.id, tenant_id=inv.tenant_id, invoice_id=inv.id,
                        amount_cents=round(inv.amount_cents * agent.commission_pct / 100))
    db.add(c)
    db.flush()
    return c


def apply_payment(db: Session, p: PlatformPayment, first: PlatformInvoice | None = None) -> list[AgentCommission]:
    """Spend a payment's unapplied money on the school's unpaid invoices, oldest first (or `first` first)."""
    invs = db.scalars(select(PlatformInvoice).where(PlatformInvoice.tenant_id == p.tenant_id,
                                                    PlatformInvoice.status == "unpaid")
                      .order_by(PlatformInvoice.due_on, PlatformInvoice.id).with_for_update()
                      .execution_options(populate_existing=True)).all()
    # a year-ahead offer takes only money meant for it (its prompt, or its number as the paybill account)
    invs = [i for i in invs if i.kind != YEAR or i is first]
    if first is not None and first in invs:
        invs.remove(first)
        invs.insert(0, first)
    made = []
    for inv in invs:
        take = min(p.unapplied_cents, inv.amount_cents - inv.paid_cents)
        if take <= 0:
            continue
        db.add(PlatformAllocation(payment_id=p.id, invoice_id=inv.id, amount_cents=take))
        inv.paid_cents += take
        p.unapplied_cents -= take
        if inv.paid_cents >= inv.amount_cents and (c := _settle(db, inv, p.received_at.date(), p.reference)):
            made.append(c)
    db.flush()
    return made


def use_credit(db: Session, tenant_id: int) -> None:
    for p in db.scalars(select(PlatformPayment).where(PlatformPayment.tenant_id == tenant_id,
                                                      PlatformPayment.unapplied_cents > 0)
                        .order_by(PlatformPayment.id)).all():
        apply_payment(db, p)


def record_payment(db: Session, tenant_id: int | None, amount_cents: int, method: str, *,
                   reference: str | None = None, phone: str | None = None, bill_ref: str | None = None,
                   payer_name: str | None = None, received_at: datetime | None = None, raw: dict | None = None,
                   recorded_by: int | None = None, invoice: PlatformInvoice | None = None) -> PlatformPayment:
    """Record money received from a school and apply it. A repeated M-Pesa reference is the same payment."""
    if reference:
        dup = db.scalar(select(PlatformPayment).where(PlatformPayment.reference == reference))
        if dup is not None:
            return dup
    p = PlatformPayment(tenant_id=tenant_id, amount_cents=amount_cents, unapplied_cents=amount_cents,
                        method=method, reference=reference, phone=phone, bill_ref=bill_ref, payer_name=payer_name,
                        received_at=received_at or now(), raw=raw, recorded_by=recorded_by)
    db.add(p)
    db.flush()
    if tenant_id is not None:
        apply_payment(db, p, invoice)
    return p


def void_invoice(db: Session, inv: PlatformInvoice) -> None:
    """Cancel an unpaid invoice. Money already paid towards it goes back to the school's credit."""
    if inv.status != "unpaid":
        raise HTTPException(409, f"Invoice is {inv.status}")
    for a in db.scalars(select(PlatformAllocation).where(PlatformAllocation.invoice_id == inv.id)).all():
        db.get(PlatformPayment, a.payment_id).unapplied_cents += a.amount_cents
        db.delete(a)
    inv.status, inv.paid_cents = "void", 0
    db.flush()
    use_credit(db, inv.tenant_id)


def assign_payment(db: Session, p: PlatformPayment, tenant_id: int) -> PlatformPayment:
    if p.tenant_id is not None:
        raise HTTPException(409, "This payment is already with a school")
    p.tenant_id = tenant_id
    db.flush()
    apply_payment(db, p)
    return p


def match_account(db: Session, bill_ref: str | None) -> tuple[Tenant | None, PlatformInvoice | None]:
    """A paybill account number is an invoice number (EB-2027-00012) or a school code (its slug)."""
    ref = re.sub(r"\s+", "", (bill_ref or "")).strip()
    if not ref:
        return None, None
    inv = db.scalar(select(PlatformInvoice).where(func.upper(PlatformInvoice.number) == ref.upper()))
    if inv is not None:
        return db.get(Tenant, inv.tenant_id), inv
    return db.scalar(select(Tenant).where(Tenant.slug == ref.lower())), None


def handle_c2b(db: Session, body: dict) -> PlatformPayment:
    from .mpesa import parse_mpesa_time
    tenant, inv = match_account(db, body.get("BillRefNumber"))
    name = " ".join(x for x in (body.get("FirstName"), body.get("MiddleName"), body.get("LastName")) if x)
    return record_payment(db, tenant.id if tenant else None, round(float(body.get("TransAmount", 0)) * 100), "mpesa",
                          reference=body.get("TransID"), phone=str(body.get("MSISDN", "")) or None,
                          bill_ref=body.get("BillRefNumber"), payer_name=name or None,
                          received_at=parse_mpesa_time(body.get("TransTime")), raw=body, invoice=inv)


def start_stk(db: Session, t: Tenant, phone: str, amount_cents: int, user_id: int | None,
              invoice_id: int | None = None) -> PlatformStkRequest:
    from . import mpesa, payments
    s = get_settings()
    msisdn = normalize_phone(phone)
    if not msisdn:
        raise HTTPException(422, "Enter a valid Safaricom number")
    if amount_cents < 100:
        raise HTTPException(422, "Minimum is KES 1")
    amount = -(-amount_cents // 100)  # whole shillings, rounded up so the invoice is cleared
    try:
        merchant, checkout = mpesa.request_stk(s.platform_paybill, s.platform_mpesa_passkey or s.mpesa_passkey,
                                               msisdn, amount, t.slug[:12], "ElimuBora")
    except payments.PaymentError as exc:
        raise HTTPException(422, str(exc))
    req = PlatformStkRequest(tenant_id=t.id, phone=msisdn, amount_cents=amount * 100, merchant_request_id=merchant,
                             checkout_request_id=checkout, requested_by=user_id, invoice_id=invoice_id)
    db.add(req)
    db.flush()
    return req


def handle_stk_callback(db: Session, body: dict) -> PlatformStkRequest | None:
    from .mpesa import parse_mpesa_time
    cb = body.get("Body", {}).get("stkCallback", {})
    req = db.scalar(select(PlatformStkRequest).where(PlatformStkRequest.checkout_request_id ==
                                                     cb.get("CheckoutRequestID")))
    if req is None or req.status != "pending":
        return req
    req.result_desc = cb.get("ResultDesc")
    if int(cb.get("ResultCode", 1)) != 0:
        req.status = "failed"
        db.flush()
        return req
    meta = {i.get("Name"): i.get("Value") for i in cb.get("CallbackMetadata", {}).get("Item", [])}
    p = record_payment(db, req.tenant_id, round(float(meta.get("Amount", 0)) * 100), "mpesa",
                       reference=str(meta.get("MpesaReceiptNumber")), phone=str(meta.get("PhoneNumber", req.phone)),
                       received_at=parse_mpesa_time(meta.get("TransactionDate")), raw=body,
                       invoice=db.get(PlatformInvoice, req.invoice_id) if req.invoice_id else None)
    req.status, req.payment_id = "success", p.id
    db.flush()
    return req


# ----------------------------------------------------------------------------------------------- plan changes

def change_plan(db: Session, t: Tenant, new: str, today: date | None = None) -> dict:
    """Upgrades start now; if this term was already billed, the difference is billed now. A downgrade starts
    now if nothing was billed at the higher price this term, otherwise with the next term."""
    today = today or date.today()
    old = plan_code(t)
    period = school_period(db, t.id, today)
    billed = None if in_trial(t, today) else term_invoice(db, t.id, period)
    extra = None
    if RANK[new] >= RANK[old]:
        t.plan, t.pending_plan = new, None
        if RANK[new] > RANK[old] and not in_trial(t, today):
            if billed is None:
                extra = issue_invoice(db, t, today)
            else:
                diff = PLANS[new]["rate_cents"] - billed_rate(db, t.id, period)
                kind = f"upgrade:{new}"
                if diff > 0 and not db.scalar(select(PlatformInvoice.id).where(
                        PlatformInvoice.tenant_id == t.id, PlatformInvoice.period == period,
                        PlatformInvoice.kind == kind)):
                    extra = _new_invoice(db, t, today, period, kind, new, billed.learners, diff)
        when = "now"
    elif billed is not None and billed_rate(db, t.id, period) > PLANS[new]["rate_cents"]:
        t.pending_plan = new
        when = "next_term"
    else:
        t.plan, t.pending_plan = new, None
        when = "now"
    db.flush()
    return {"takes_effect": when, "invoice": extra}


# ----------------------------------------------------------------------------------------------- the sweep

def _stage(inv: PlatformInvoice, today: date) -> str:
    s = get_settings()
    if s.staff_block_days > 0 and today > inv.due_on + timedelta(days=s.grace_days + s.staff_block_days):
        return "blocked"
    if today > inv.due_on + timedelta(days=s.grace_days):
        return "locked"
    if today > inv.due_on:
        return "overdue"
    if (inv.due_on - today).days <= 7:
        return "due_soon"
    return "issued"


def billing_contacts(db: Session, t: Tenant) -> list[str]:
    phones = db.scalars(select(User.phone).join(Membership, Membership.user_id == User.id)
                        .where(Membership.tenant_id == t.id, Membership.role.in_(("director", "bursar")),
                               Membership.is_active, User.is_active)
                        .order_by(Membership.role.desc(), Membership.id)).all()
    return [p for p in dict.fromkeys(phones) if p] or ([t.phone] if t.phone else [])


def _notify(db: Session, t: Tenant, text_: str) -> int:
    from . import messaging
    sent = 0
    for phone in billing_contacts(db, t):
        if messaging.send(db, None, phone, text_, kind="billing"):
            sent += 1
    return sent


def remind(db: Session, t: Tenant, today: date) -> int:
    s = get_settings()
    pay = f"Pay to paybill {s.platform_paybill}, account {t.slug}, or under Plan & billing in ElimuBora."
    sent = 0
    if t.trial_ends_on and 0 <= (t.trial_ends_on - today).days <= 5 \
            and (t.settings or {}).get("trial_reminded") != str(t.trial_ends_on):
        plan = PLANS[plan_code(t)]
        after = ("the Free plan" if plan["rate_cents"] == 0
                 else f"the {plan['name']} plan at {kes(plan['rate_cents'])} per learner per term")
        sent += _notify(db, t, f"ElimuBora: {t.name}'s free trial ends on {t.trial_ends_on:%d %b %Y}. After it you "
                               f"are on {after}. Change plan under School setup › Plan & billing.")
        t.settings = {**(t.settings or {}), "trial_reminded": str(t.trial_ends_on)}
    for inv in db.scalars(select(PlatformInvoice).where(PlatformInvoice.tenant_id == t.id,
                                                        PlatformInvoice.status == "unpaid",
                                                        PlatformInvoice.kind != YEAR)
                          .order_by(PlatformInvoice.due_on)).all():
        stage = _stage(inv, today)
        again = (stage in REPEATING and stage == inv.reminded and inv.reminded_on is not None
                 and (today - inv.reminded_on).days >= s.locked_remind_days)
        if inv.reminded and STAGES.index(stage) <= STAGES.index(inv.reminded) and not again:
            continue
        left = kes(inv.amount_cents - inv.paid_cents)
        locks = inv.due_on + timedelta(days=s.grace_days)
        days_locked = (today - locks).days
        blocks = (f" From {locks + timedelta(days=s.staff_block_days + 1):%d %b %Y} only the director will be able "
                  "to sign in." if s.staff_block_days > 0 else "")
        msg = {
            "issued": f"ElimuBora invoice {inv.number}: {left} for {inv.learners} learners on the "
                      f"{PLANS[inv.plan]['name']} plan ({inv.period}), due {inv.due_on:%d %b %Y}. {pay}",
            "due_soon": f"ElimuBora: {left} on invoice {inv.number} is due on {inv.due_on:%d %b %Y}. {pay}",
            "overdue": f"ElimuBora: invoice {inv.number} ({left}) is overdue. Pay by {locks:%d %b %Y} to keep full "
                       f"access. {pay}",
            "locked": f"ElimuBora: invoice {inv.number} ({left}) is unpaid, so {t.name}'s staff accounts are read-only"
                      f"{f' ({days_locked} days so far)' if again else ''}.{blocks} Parents can still pay fees. "
                      f"{pay} Access returns as soon as it is paid.",
            "blocked": f"ElimuBora: invoice {inv.number} ({left}) is still unpaid, {days_locked} days after "
                       f"{t.name}'s account became read-only, so only the director can sign in. Parents can still "
                       f"pay fees. {pay} Every account works again as soon as it is paid.",
        }[stage]
        sent += _notify(db, t, msg)
        inv.reminded, inv.reminded_on = stage, today
    return sent


def follow_up(db: Session, t: Tenant, today: date) -> bool:
    """Long unpaid: tell ElimuBora's own people once per unpaid invoice, so a person calls the school. Billing
    never suspends a school by itself."""
    st = state(db, t, today)
    after = get_settings().followup_after_locked_days
    key = str(st["next_due_on"])
    if st["status"] != "locked" or st["locked_days"] < after or (t.settings or {}).get("followup_for") == key:
        return False
    from . import errors
    phones = ", ".join(billing_contacts(db, t)) or "no phone on file"
    errors.notify(f"ElimuBora: {t.name} ({t.slug}) has been read-only for {st['locked_days']} days and owes "
                  f"{kes(st['unpaid_cents'])}. Please call them: {phones}.")
    t.settings = {**(t.settings or {}), "followup_for": key}
    return True


def sweep(db: Session, today: date | None = None) -> dict:
    """Issue due invoices and send reminders for every school. Safe to run often and from several workers:
    one at a time holds a lock, and invoices and reminder stages are recorded so nothing is sent twice."""
    today = today or date.today()
    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(60061)")):
        return {"issued": 0, "amount_cents": 0, "reminders": 0, "skipped": True}
    issued, reminders, calls = [], 0, 0
    for tid in db.scalars(select(Tenant.id).order_by(Tenant.id)).all():
        try:
            with db.begin_nested():  # one school's problem must not stop the others
                t = db.get(Tenant, tid)
                lapse_year_offers(db, t, today)
                inv = issue_invoice(db, t, today)
                n = 0 if (t.settings or {}).get("platform_status") in ("suspended", "churned") else remind(db, t, today)
                if (t.settings or {}).get("platform_status") not in ("suspended", "churned"):
                    calls += follow_up(db, t, today)
            reminders += n
            if inv is not None:
                issued.append(inv.amount_cents)
        except Exception as exc:
            from . import errors
            log.exception("billing sweep failed for school %s", tid)
            errors.record("worker", exc, "billing sweep", tid)
    db.commit()
    return {"issued": len(issued), "amount_cents": sum(issued), "reminders": reminders, "follow_ups": calls}
