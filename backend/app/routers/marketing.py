"""What brings schools to ElimuBora: the demo and agent forms on the website, and the files search engines read.

A form sent from the website becomes a lead in the partner portal. With an agent's code (from the agent's own
link) it goes straight to that agent; otherwise it waits for Avinaya, who is told by SMS or the alert webhook.
Nothing here signs anyone in or opens a school, and a few sends per address in 15 minutes is the most allowed."""
import re
from xml.sax.saxutils import escape

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import AgentLead, PlatformUser, Tenant, User
from ..services import throttle
from ..util import normalize_phone

router = APIRouter(prefix="/api/public", tags=["marketing"])

SOURCE = re.compile(r"^[a-z0-9:_./ -]{1,80}$")
FORM_LIMIT = 5  # sends per address in 15 minutes


def clean_source(raw: str | None) -> str | None:
    """Where a visitor first came from, as the website recorded it: kept only when it looks like one."""
    s = (raw or "").strip().lower()[:80]
    return s if s and SOURCE.match(s) else None


def find_agent(db: Session, code: str | None) -> PlatformUser | None:
    if not code or not code.strip():
        return None
    return db.scalar(select(PlatformUser).where(func.upper(PlatformUser.agent_code) == code.strip().upper(),
                                                PlatformUser.role == "agent", PlatformUser.is_active))


class DemoIn(BaseModel):
    kind: str = Field("school", pattern="^(school|agent)$")  # a school asking for a demo, or someone who wants to sell
    school_name: str = Field("", max_length=200)
    contact_name: str = Field(min_length=2, max_length=120)
    phone: str = Field(max_length=20)
    county: str | None = Field(None, max_length=80)
    learners_estimate: int | None = Field(None, ge=0, le=20000)
    message: str | None = Field(None, max_length=1000)
    agent_code: str | None = Field(None, max_length=20)
    source: str | None = Field(None, max_length=120)
    website: str | None = None  # left empty by people; filled in by form-filling robots


def _tell(text: str, agent_phone: str | None) -> None:
    """After the reply: Avinaya's alert phones and webhook, and the agent the lead went to."""
    from ..db import SessionLocal
    from ..services import errors, messaging
    errors.notify(text)
    if agent_phone:
        with SessionLocal() as db:
            messaging.send(db, None, agent_phone, text[:300], kind="alert")
            db.commit()


@router.post("/demo-requests")
def demo_request(body: DemoIn, request: Request, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    key = f"demo-ip:{request.client.host if request.client else '-'}"
    throttle.check(key)
    throttle.fail(key, FORM_LIMIT)  # every send counts
    if body.website:  # a robot: answer as if it worked and keep nothing
        return {"ok": True}
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Enter a Kenyan phone number we can call, like 0712 345 678")
    if body.kind == "school" and len(body.school_name.strip()) < 3:
        raise HTTPException(422, "Enter the school's name")
    agent = find_agent(db, body.agent_code) if body.kind == "school" else None
    school = body.school_name.strip() or body.contact_name.strip()
    # the same phone asking again (a second click, or a few days later) updates the open lead instead of adding one
    lead = db.scalar(select(AgentLead).where(AgentLead.phone == phone, AgentLead.kind == body.kind,
                                             AgentLead.tenant_id.is_(None), AgentLead.status.in_(("prospect", "demo")))
                     .order_by(AgentLead.id.desc()).limit(1))
    fresh = lead is None
    if fresh:
        lead = AgentLead(agent_id=agent.id if agent else None, kind=body.kind, school_name=school, phone=phone,
                         status="prospect")
        db.add(lead)
    elif agent and lead.agent_id is None:
        lead.agent_id = agent.id
    lead.contact_name = body.contact_name.strip()
    lead.county = (body.county or "").strip() or lead.county
    lead.learners_estimate = body.learners_estimate if body.learners_estimate is not None else lead.learners_estimate
    lead.message = (body.message or "").strip() or lead.message
    lead.source = lead.source or clean_source(body.source) or (f"agent:{agent.agent_code.lower()}" if agent else None)
    lead.updated_at = func.now()
    db.commit()
    if fresh:
        size = f", {body.learners_estimate} learners" if body.learners_estimate else ""
        where = f", {lead.county}" if lead.county else ""
        text = (f"ElimuBora: new demo request from {school}{size}{where}. Call {lead.contact_name} on {phone}."
                if body.kind == "school" else
                f"ElimuBora: {lead.contact_name}{where} wants to be an agent. Call {phone}.")
        agent_phone = db.scalar(select(User.phone).where(User.id == agent.user_id)) if agent else None
        tasks.add_task(_tell, text, agent_phone)
    return {"ok": True}


# ------------------------------------------------------------------------------------- search engines

# The guides written into the website at build time (frontend/src/content/guides.ts): a test keeps the lists equal.
GUIDES = {
    "match-mpesa-school-fees": "How to match M-Pesa school fee payments to learners automatically",
    "cbe-report-cards": "CBE report cards: rubrics, performance levels and comments made simple",
    "kemis-ready-records": "Keeping learner records ready for KEMIS and capitation",
    "school-payroll-kenya": "School payroll in Kenya: PAYE, NSSF, SHIF and the housing levy",
    "move-school-from-excel": "Moving a school from Excel to a school management system",
}

# Named so that none is shut out by a default somewhere: search engines, and the AI assistants' own readers.
READERS = ["Googlebot", "Bingbot", "GPTBot", "OAI-SearchBot", "ChatGPT-User", "PerplexityBot", "Perplexity-User",
           "ClaudeBot", "Claude-User", "Claude-SearchBot", "Google-Extended", "Applebot", "Applebot-Extended"]
PUBLIC = ["/$", "/landing/", "/guides", "/s/", "/apply/", "/privacy", "/terms", "/llms.txt"]
PRIVATE = ["/api/", "/platform", "/login", "/parent"]


def _base() -> str:
    return get_settings().public_base_url.rstrip("/")


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    rules = [f"Allow: {p}" for p in PUBLIC] + [f"Disallow: {p}" for p in PRIVATE]
    lines = []
    for agent in [*READERS, "*"]:
        lines += [f"User-agent: {agent}", *rules, ""]
    lines += [f"Sitemap: {_base()}/sitemap.xml", ""]
    return PlainTextResponse("\n".join(lines), headers={"Cache-Control": "public, max-age=3600"})


@router.get("/llms.txt", response_class=PlainTextResponse)
def llms():
    """A plain summary for AI assistants (llmstxt.org): what ElimuBora is, who runs it, and where the facts are."""
    b = _base()
    guides = "\n".join(f"- [{t}]({b}/guides/{s})" for s, t in GUIDES.items())
    return PlainTextResponse(f"""# ElimuBora

> ElimuBora is a school management system for Kenyan schools, built and run by Avinaya Solutions Ltd (Kenya).
> It matches M-Pesa paybill and till payments to each learner's fee statement (parents can also pay by Visa,
> Mastercard or Airtel Money through the school's own Paystack account) and sends SMS receipts, keeps CBE
> (CBC) and 8-4-4 assessment and report cards, runs staff payroll with PAYE, NSSF, SHIF and the housing levy,
> keeps learner records ready for KEMIS and tracks capitation, and gives parents a phone app and a USSD balance check.

- Who it is for: private and public pre-primary, primary, junior and senior schools in Kenya.
- Pricing: per learner per term. Free plan (KES 0), Core (KES 100), Complete (KES 180); 10% off when a year (three terms) is paid at once. Every school starts with
  30 days of every feature. No set-up fee. Details: {b}/#pricing
- Data: each school's records are kept apart inside the database itself; a school can download all its data at
  any time. Personal data is handled under Kenya's Data Protection Act, 2019. Privacy policy: {b}/privacy
- Contact: Avinaya Solutions Ltd, +254 797 033 513 (calls and WhatsApp). Ask for a demo: {b}/#demo

## Guides

{guides}

## Pages

- [Home: features and pricing]({b}/)
- [All guides]({b}/guides)
- [Terms of service]({b}/terms)
""", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/sitemap.xml")
def sitemap(db: Session = Depends(get_db)):
    """The home page, the legal pages and every school website that its head has published."""
    base = _base()
    paths = ["/", "/guides", *(f"/guides/{slug}" for slug in GUIDES), "/privacy", "/terms"]
    for slug, settings in db.execute(select(Tenant.slug, Tenant.settings).order_by(Tenant.id)):
        s = settings or {}
        if (s.get("website") or {}).get("published") and not s.get("suspended"):
            paths.append(f"/s/{slug}")
    body = "".join(f"<url><loc>{escape(base + p)}</loc></url>" for p in paths)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'
    return Response(xml, media_type="application/xml", headers={"Cache-Control": "public, max-age=3600"})
