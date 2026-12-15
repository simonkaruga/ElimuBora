"""ElimuBora's own back office: plans and billing of schools, agents and their commissions.

Platform tokens carry scope=platform and never open a school. Agents see only a summary of the schools they
brought in (name, plan, learner count, what was billed): never learner, parent or money records."""
import re
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Ctx, _payload, _user, bearer, require
from ..models import (AgentCommission, AgentLead, AgentSchool, Learner, PlatformInvoice, PlatformUser, Tenant, Term,
                      User)
from ..security import hash_password, make_token, verify_password
from ..util import audit, kes, normalize_phone, now
from .auth import SignupIn, create_school

router = APIRouter(prefix="/api/platform", tags=["platform"])
school_router = APIRouter(prefix="/api/subscription", tags=["platform"])

PLANS = {
    "free": {"name": "Free", "rate_cents": 0,
             "summary": "Up to 100 learners: fees, M-Pesa, receipts, parent SMS"},
    "core": {"name": "Core", "rate_cents": 3500,
             "summary": "Everything in Free, any size, plus academics, report cards, HR and payroll, accounting"},
    "complete": {"name": "Complete", "rate_cents": 6000,
                 "summary": "Everything in Core plus LMS and quizzes, WhatsApp assistant, analytics, multi-branch"},
}
FREE_LIMIT = 100
COMMISSION_DAYS = 365  # agents earn on invoices issued in a school's first year
DUE_DAYS = 30


# ----------------------------------------------------------------------------------------------- auth

def platform_user(*roles: str):
    def dep(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)):
        payload = _payload(creds)
        if payload.get("scope") != "platform":
            raise HTTPException(403, "Sign in to the partner portal")
        user = _user(db, payload)
        pu = db.scalar(select(PlatformUser).where(PlatformUser.user_id == user.id, PlatformUser.is_active))
        if pu is None or (roles and pu.role not in roles):
            raise HTTPException(403, "Not allowed")
        return db, user, pu
    return dep


class LoginIn(BaseModel):
    identifier: str
    password: str


def _me(user: User, pu: PlatformUser) -> dict:
    return {"id": pu.id, "user_id": user.id, "full_name": user.full_name, "phone": user.phone, "role": pu.role,
            "agent_code": pu.agent_code, "commission_pct": pu.commission_pct, "county": pu.county}


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    ident = body.identifier.strip().lower()
    phone = normalize_phone(ident)
    user = db.scalar(select(User).where(User.phone == phone) if phone else select(User).where(User.email == ident))
    pu = db.scalar(select(PlatformUser).where(PlatformUser.user_id == user.id, PlatformUser.is_active)) \
        if user and user.is_active else None
    if pu is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Wrong phone/email or password")
    return {"token": make_token(user.id, None, timedelta(hours=12), scope="platform"), "me": _me(user, pu)}


@router.get("/me")
def me(who=Depends(platform_user())):
    _db, user, pu = who
    return _me(user, pu)


# ----------------------------------------------------------------------------------------------- billing

def active_learners(db: Session, tenant_id: int) -> int:
    return int(db.scalar(select(func.count()).where(Learner.tenant_id == tenant_id, Learner.status == "active"))
               or 0)


def school_period(db: Session, tenant_id: int, on: date) -> str:
    """The billing period a school is in: its current term (e.g. 2027-T1), or the calendar quarter."""
    t = db.scalar(select(Term).where(Term.tenant_id == tenant_id, Term.is_current))
    if t:
        return f"{t.start_date.year}-T{t.number}"
    return f"{on.year}-Q{(on.month - 1) // 3 + 1}"


def issue_invoice(db: Session, tenant: Tenant, on: date | None = None) -> PlatformInvoice | None:
    """Bill a school for this period: active learners x plan price. Idempotent per school and period."""
    on = on or date.today()
    plan = PLANS.get(tenant.plan) or PLANS["core"]
    if plan["rate_cents"] == 0 or (tenant.settings or {}).get("platform_status") == "suspended":
        return None
    period = school_period(db, tenant.id, on)
    if db.scalar(select(PlatformInvoice.id).where(PlatformInvoice.tenant_id == tenant.id,
                                                  PlatformInvoice.period == period)):
        return None
    learners = active_learners(db, tenant.id)
    if learners == 0:
        return None
    seq = int(db.scalar(select(func.count()).select_from(PlatformInvoice)) or 0) + 1
    inv = PlatformInvoice(tenant_id=tenant.id, number=f"EB-{on.year}-{seq:05d}", period=period, plan=tenant.plan,
                          learners=learners, rate_cents=plan["rate_cents"], amount_cents=learners * plan["rate_cents"],
                          issued_on=on, due_on=on + timedelta(days=DUE_DAYS))
    db.add(inv)
    db.flush()
    return inv


def mark_paid(db: Session, inv: PlatformInvoice, paid_on: date, reference: str | None) -> AgentCommission | None:
    if inv.status != "unpaid":
        raise HTTPException(409, f"Invoice is {inv.status}")
    inv.status, inv.paid_on, inv.reference = "paid", paid_on, reference
    link = db.scalar(select(AgentSchool).where(AgentSchool.tenant_id == inv.tenant_id))
    if link is None or inv.issued_on > link.signed_on + timedelta(days=COMMISSION_DAYS):
        return None
    agent = db.get(PlatformUser, link.agent_id)
    c = AgentCommission(agent_id=agent.id, tenant_id=inv.tenant_id, invoice_id=inv.id,
                        amount_cents=round(inv.amount_cents * agent.commission_pct / 100))
    db.add(c)
    db.flush()
    return c


def _invoice(inv: PlatformInvoice, school: str | None = None) -> dict:
    return {"id": inv.id, "number": inv.number, "tenant_id": inv.tenant_id, "school": school, "period": inv.period,
            "plan": inv.plan, "learners": inv.learners, "rate_cents": inv.rate_cents, "amount_cents": inv.amount_cents,
            "issued_on": inv.issued_on, "due_on": inv.due_on, "status": inv.status, "paid_on": inv.paid_on,
            "reference": inv.reference, "overdue": inv.status == "unpaid" and inv.due_on < date.today()}


# ----------------------------------------------------------------------------------------------- admin

@router.get("/overview")
def overview(who=Depends(platform_user("admin"))):
    db = who[0]
    tenants = list(db.scalars(select(Tenant)))
    learners = dict(db.execute(select(Learner.tenant_id, func.count()).where(Learner.status == "active")
                               .group_by(Learner.tenant_id)).all())
    year_ago = date.today() - timedelta(days=365)
    paid_by = {tid for (tid,) in db.execute(select(PlatformInvoice.tenant_id).where(
        PlatformInvoice.status == "paid", PlatformInvoice.paid_on >= year_ago).distinct())}
    churned = [t for t in tenants if (t.settings or {}).get("platform_status") == "churned"]
    paying = len(paid_by)
    by_plan = {p: sum(1 for t in tenants if t.plan == p) for p in PLANS}
    unpaid = int(db.scalar(select(func.coalesce(func.sum(PlatformInvoice.amount_cents), 0))
                           .where(PlatformInvoice.status == "unpaid")) or 0)
    collected = int(db.scalar(select(func.coalesce(func.sum(PlatformInvoice.amount_cents), 0))
                              .where(PlatformInvoice.status == "paid", PlatformInvoice.paid_on >= year_ago)) or 0)
    due_comm = int(db.scalar(select(func.coalesce(func.sum(AgentCommission.amount_cents), 0))
                             .where(AgentCommission.status == "due")) or 0)
    return {"schools": len(tenants), "learners": int(sum(learners.values())), "paying_schools": paying,
            "by_plan": by_plan, "churned": len(churned),
            "churn_pct": round(100 * len(churned) / (paying + len(churned)), 1) if paying + len(churned) else 0.0,
            "unpaid_cents": unpaid, "collected_12m_cents": collected, "commissions_due_cents": due_comm,
            "gate": {"paying_target": 20, "churn_target_pct": 2.0},
            "agents": int(db.scalar(select(func.count()).where(PlatformUser.role == "agent",
                                                               PlatformUser.is_active)) or 0)}


@router.get("/schools")
def schools(who=Depends(platform_user("admin"))):
    db = who[0]
    learners = dict(db.execute(select(Learner.tenant_id, func.count()).where(Learner.status == "active")
                               .group_by(Learner.tenant_id)).all())
    agents = {a.tenant_id: a for a in db.scalars(select(AgentSchool))}
    codes = {p.id: p.agent_code for p in db.scalars(select(PlatformUser))}
    owed = dict(db.execute(select(PlatformInvoice.tenant_id, func.sum(PlatformInvoice.amount_cents))
                           .where(PlatformInvoice.status == "unpaid").group_by(PlatformInvoice.tenant_id)).all())
    out = []
    for t in db.scalars(select(Tenant).order_by(Tenant.created_at.desc())):
        a = agents.get(t.id)
        n = int(learners.get(t.id, 0))
        out.append({"id": t.id, "name": t.name, "slug": t.slug, "county": t.county, "kind": t.kind, "plan": t.plan,
                    "status": (t.settings or {}).get("platform_status", "active"), "learners": n,
                    "term_value_cents": n * PLANS.get(t.plan, PLANS["core"])["rate_cents"],
                    "unpaid_cents": int(owed.get(t.id, 0)), "agent": codes.get(a.agent_id) if a else None,
                    "signed_on": a.signed_on if a else t.created_at.date(), "created_at": t.created_at})
    return out


class SchoolPatch(BaseModel):
    plan: str | None = Field(None, pattern="^(free|core|complete)$")
    status: str | None = Field(None, pattern="^(active|suspended|churned)$")


@router.patch("/schools/{tenant_id}")
def update_school(tenant_id: int, body: SchoolPatch, who=Depends(platform_user("admin"))):
    db, user, _pu = who
    t = db.get(Tenant, tenant_id)
    if t is None:
        raise HTTPException(404, "School not found")
    if body.plan:
        t.plan = body.plan
    if body.status:
        t.settings = {**(t.settings or {}), "platform_status": body.status}
    audit(db, t.id, user.id, "platform.school_updated", "tenant", t.id, **body.model_dump(exclude_none=True))
    db.commit()
    return {"id": t.id, "plan": t.plan, "status": (t.settings or {}).get("platform_status", "active")}


@router.post("/invoices/generate")
def generate_invoices(who=Depends(platform_user("admin"))):
    """Bill every paying school for its current period. Safe to run twice."""
    db = who[0]
    made = [inv for t in db.scalars(select(Tenant)) if (inv := issue_invoice(db, t))]
    db.commit()
    return {"issued": len(made), "amount_cents": sum(i.amount_cents for i in made)}


@router.get("/invoices")
def list_invoices(status: str | None = None, who=Depends(platform_user("admin"))):
    db = who[0]
    q = select(PlatformInvoice, Tenant.name).join(Tenant, Tenant.id == PlatformInvoice.tenant_id)
    if status:
        q = q.where(PlatformInvoice.status == status)
    return [_invoice(i, n) for i, n in db.execute(q.order_by(PlatformInvoice.issued_on.desc(),
                                                             PlatformInvoice.id.desc()).limit(500))]


class PaidIn(BaseModel):
    reference: str | None = Field(None, max_length=60)
    paid_on: date | None = None


@router.post("/invoices/{invoice_id}/paid")
def invoice_paid(invoice_id: int, body: PaidIn, who=Depends(platform_user("admin"))):
    db, user, _pu = who
    inv = db.get(PlatformInvoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    c = mark_paid(db, inv, body.paid_on or date.today(), body.reference)
    audit(db, inv.tenant_id, user.id, "platform.invoice_paid", "platform_invoice", inv.id, ref=body.reference)
    db.commit()
    return {"invoice": _invoice(inv), "commission_cents": c.amount_cents if c else 0}


@router.post("/invoices/{invoice_id}/void")
def invoice_void(invoice_id: int, who=Depends(platform_user("admin"))):
    db = who[0]
    inv = db.get(PlatformInvoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    if inv.status != "unpaid":
        raise HTTPException(409, f"Invoice is {inv.status}")
    inv.status = "void"
    db.commit()
    return _invoice(inv)


class AgentIn(BaseModel):
    full_name: str = Field(min_length=2)
    phone: str
    password: str = Field(min_length=8)
    county: str | None = None
    commission_pct: float = Field(12.5, ge=10, le=15)  # the plan: 10-15% of first-year revenue


@router.get("/agents")
def list_agents(who=Depends(platform_user("admin"))):
    db = who[0]
    out = []
    for pu, u in db.execute(select(PlatformUser, User).join(User, User.id == PlatformUser.user_id)
                            .where(PlatformUser.role == "agent").order_by(User.full_name)):
        schools_n = db.scalar(select(func.count()).where(AgentSchool.agent_id == pu.id)) or 0
        due = db.scalar(select(func.coalesce(func.sum(AgentCommission.amount_cents), 0)).where(
            AgentCommission.agent_id == pu.id, AgentCommission.status == "due")) or 0
        paid = db.scalar(select(func.coalesce(func.sum(AgentCommission.amount_cents), 0)).where(
            AgentCommission.agent_id == pu.id, AgentCommission.status == "paid")) or 0
        leads = db.scalar(select(func.count()).where(AgentLead.agent_id == pu.id)) or 0
        out.append({**_me(u, pu), "is_active": pu.is_active, "schools": int(schools_n), "leads": int(leads),
                    "due_cents": int(due), "paid_cents": int(paid)})
    return out


@router.post("/agents")
def add_agent(body: AgentIn, who=Depends(platform_user("admin"))):
    db = who[0]
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Enter a valid Kenyan phone number")
    user = db.scalar(select(User).where(User.phone == phone))
    if user is None:
        user = User(full_name=body.full_name, phone=phone, password_hash=hash_password(body.password))
        db.add(user)
        db.flush()
    if db.scalar(select(PlatformUser.id).where(PlatformUser.user_id == user.id)):
        raise HTTPException(409, "That person is already on the platform")
    base = re.sub(r"[^A-Z]", "", body.full_name.upper())[:4] or "AGNT"
    n = int(db.scalar(select(func.count()).select_from(PlatformUser)) or 0) + 1
    code = f"{base}{n:03d}"
    while db.scalar(select(PlatformUser.id).where(PlatformUser.agent_code == code)):
        n += 1
        code = f"{base}{n:03d}"
    pu = PlatformUser(user_id=user.id, role="agent", agent_code=code, commission_pct=body.commission_pct,
                      county=body.county)
    db.add(pu)
    db.commit()
    return _me(user, pu)


class AgentPatch(BaseModel):
    commission_pct: float | None = Field(None, ge=10, le=15)
    is_active: bool | None = None
    county: str | None = None


@router.patch("/agents/{agent_id}")
def update_agent(agent_id: int, body: AgentPatch, who=Depends(platform_user("admin"))):
    db = who[0]
    pu = db.get(PlatformUser, agent_id)
    if pu is None or pu.role != "agent":
        raise HTTPException(404, "Agent not found")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(pu, k, v)
    db.commit()
    return {"id": pu.id, "commission_pct": pu.commission_pct, "is_active": pu.is_active, "county": pu.county}


def _commission(c: AgentCommission, school: str, number: str, agent: str | None = None) -> dict:
    return {"id": c.id, "agent_id": c.agent_id, "agent": agent, "school": school, "invoice": number,
            "amount_cents": c.amount_cents, "status": c.status, "paid_on": c.paid_on, "created_at": c.created_at}


@router.get("/commissions")
def list_commissions(status: str | None = None, who=Depends(platform_user("admin"))):
    db = who[0]
    q = (select(AgentCommission, Tenant.name, PlatformInvoice.number, PlatformUser.agent_code)
         .join(Tenant, Tenant.id == AgentCommission.tenant_id)
         .join(PlatformInvoice, PlatformInvoice.id == AgentCommission.invoice_id)
         .join(PlatformUser, PlatformUser.id == AgentCommission.agent_id))
    if status:
        q = q.where(AgentCommission.status == status)
    return [_commission(c, s, n, a) for c, s, n, a in db.execute(q.order_by(AgentCommission.id.desc()))]


@router.post("/commissions/{commission_id}/paid")
def commission_paid(commission_id: int, who=Depends(platform_user("admin"))):
    db = who[0]
    c = db.get(AgentCommission, commission_id)
    if c is None:
        raise HTTPException(404, "Commission not found")
    if c.status == "paid":
        raise HTTPException(409, "Already paid")
    c.status, c.paid_on = "paid", date.today()
    db.commit()
    return {"id": c.id, "status": c.status, "paid_on": c.paid_on}


# ----------------------------------------------------------------------------------------------- agent

@router.get("/agent/schools")
def agent_schools(who=Depends(platform_user("agent"))):
    db, _u, pu = who
    out = []
    for link, t in db.execute(select(AgentSchool, Tenant).join(Tenant, Tenant.id == AgentSchool.tenant_id)
                              .where(AgentSchool.agent_id == pu.id).order_by(AgentSchool.signed_on.desc())):
        billed = db.scalar(select(func.coalesce(func.sum(PlatformInvoice.amount_cents), 0)).where(
            PlatformInvoice.tenant_id == t.id, PlatformInvoice.status != "void")) or 0
        earned = db.scalar(select(func.coalesce(func.sum(AgentCommission.amount_cents), 0)).where(
            AgentCommission.tenant_id == t.id, AgentCommission.agent_id == pu.id)) or 0
        ends = link.signed_on + timedelta(days=COMMISSION_DAYS)
        out.append({"tenant_id": t.id, "name": t.name, "county": t.county, "plan": t.plan,
                    "learners": active_learners(db, t.id), "signed_on": link.signed_on, "commission_ends": ends,
                    "earning": ends >= date.today(), "billed_cents": int(billed), "earned_cents": int(earned),
                    "status": (t.settings or {}).get("platform_status", "active")})
    return out


@router.get("/agent/commissions")
def agent_commissions(who=Depends(platform_user("agent"))):
    db, _u, pu = who
    rows = db.execute(select(AgentCommission, Tenant.name, PlatformInvoice.number)
                      .join(Tenant, Tenant.id == AgentCommission.tenant_id)
                      .join(PlatformInvoice, PlatformInvoice.id == AgentCommission.invoice_id)
                      .where(AgentCommission.agent_id == pu.id).order_by(AgentCommission.id.desc())).all()
    items = [_commission(c, s, n) for c, s, n in rows]
    return {"items": items, "due_cents": sum(i["amount_cents"] for i in items if i["status"] == "due"),
            "paid_cents": sum(i["amount_cents"] for i in items if i["status"] == "paid")}


LEAD_STATUSES = "^(prospect|demo|pilot|signed|lost)$"


class LeadIn(BaseModel):
    school_name: str = Field(min_length=3, max_length=200)
    contact_name: str | None = None
    phone: str | None = None
    county: str | None = None
    learners_estimate: int | None = Field(None, ge=0)
    status: str = Field("prospect", pattern=LEAD_STATUSES)
    notes: str | None = None


def _lead(x: AgentLead) -> dict:
    return {"id": x.id, "school_name": x.school_name, "contact_name": x.contact_name, "phone": x.phone,
            "county": x.county, "learners_estimate": x.learners_estimate, "status": x.status, "notes": x.notes,
            "tenant_id": x.tenant_id, "updated_at": x.updated_at,
            "term_value_cents": (x.learners_estimate or 0) * PLANS["core"]["rate_cents"]}


@router.get("/agent/leads")
def list_leads(who=Depends(platform_user("agent"))):
    db, _u, pu = who
    return [_lead(x) for x in db.scalars(select(AgentLead).where(AgentLead.agent_id == pu.id)
                                         .order_by(AgentLead.updated_at.desc()))]


@router.post("/agent/leads")
def add_lead(body: LeadIn, who=Depends(platform_user("agent"))):
    db, _u, pu = who
    x = AgentLead(agent_id=pu.id, **body.model_dump())
    x.phone = normalize_phone(body.phone) if body.phone else None
    db.add(x)
    db.commit()
    return _lead(x)


@router.patch("/agent/leads/{lead_id}")
def update_lead(lead_id: int, body: LeadIn, who=Depends(platform_user("agent"))):
    db, _u, pu = who
    x = db.get(AgentLead, lead_id)
    if x is None or x.agent_id != pu.id:
        raise HTTPException(404, "Lead not found")
    for k, v in body.model_dump().items():
        setattr(x, k, v)
    x.phone = normalize_phone(body.phone) if body.phone else None
    x.updated_at = now()
    db.commit()
    return _lead(x)


@router.post("/agent/signup")
def agent_signup(body: SignupIn, who=Depends(platform_user("agent"))):
    """Sign a school up on its behalf. The director gets their login by SMS and can reset the password by OTP."""
    from ..services import messaging
    db, _u, pu = who
    user, _m, tenant = create_school(db, body, agent=pu)
    messaging.send(db, tenant.id, user.phone, f"Welcome to ElimuBora, {user.full_name.split()[0]}. {tenant.name} is "
                   f"set up. Sign in with {user.phone} and the password your agent gave you, then change it.",
                   kind="welcome")
    db.commit()
    return {"tenant_id": tenant.id, "name": tenant.name, "slug": tenant.slug, "plan": tenant.plan}


# ----------------------------------------------------------------------------------------------- school side

def _plan_out(code: str) -> dict:
    return {"code": code, **PLANS[code], "rate": kes(PLANS[code]["rate_cents"])}


@school_router.get("")
def subscription(ctx: Ctx = Depends(require("director", "principal", "bursar"))):
    from ..config import get_settings
    t = ctx.tenant
    n = active_learners(ctx.db, t.id)
    invs = ctx.db.scalars(select(PlatformInvoice).where(PlatformInvoice.tenant_id == t.id)
                          .order_by(PlatformInvoice.issued_on.desc())).all()
    plan = PLANS.get(t.plan, PLANS["core"])
    return {"plan": _plan_out(t.plan if t.plan in PLANS else "core"), "plans": [_plan_out(p) for p in PLANS],
            "learners": n, "term_estimate_cents": n * plan["rate_cents"], "free_limit": FREE_LIMIT,
            "over_free_limit": t.plan == "free" and n > FREE_LIMIT,
            "status": (t.settings or {}).get("platform_status", "active"),
            "paybill": get_settings().platform_paybill, "account": t.slug,
            "invoices": [_invoice(i) for i in invs],
            "unpaid_cents": sum(i.amount_cents for i in invs if i.status == "unpaid")}


class PlanIn(BaseModel):
    plan: str = Field(pattern="^(free|core|complete)$")


@school_router.post("/plan")
def change_plan(body: PlanIn, ctx: Ctx = Depends(require("director"))):
    n = active_learners(ctx.db, ctx.tenant_id)
    if body.plan == "free" and n > FREE_LIMIT:
        raise HTTPException(422, f"The Free plan is for up to {FREE_LIMIT} learners; you have {n}")
    old = ctx.tenant.plan
    ctx.tenant.plan = body.plan
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "subscription.plan_changed", "tenant", ctx.tenant_id,
          old=old, new=body.plan)
    ctx.db.commit()
    return {"plan": _plan_out(body.plan), "takes_effect": "next term's invoice"}

