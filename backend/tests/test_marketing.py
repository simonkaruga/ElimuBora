"""The website's demo form, the partner portal's leads inbox, where schools come from, and the search-engine files."""
from sqlalchemy import select

from app.db import SessionLocal
from app.models import AgentLead, Message, Tenant
from app.services import throttle
from tests.conftest import unique_phone
from tests.test_phase4 import _platform_user

KEY = "demo-ip:testclient"


def demo(client, **body):
    return client.post("/api/public/demo-requests", json={"contact_name": "Grace Wanjiru", "phone": unique_phone(),
                                                          "school_name": "Hillside Academy", **body})


def test_a_demo_request_lands_in_the_inbox_and_goes_to_an_agent(client):
    throttle.clear(KEY)
    try:
        admin = _platform_user(client, "admin")
        agent = _platform_user(client, "agent", agent_code="MKT01")
        phone = unique_phone()
        r = demo(client, phone=phone, school_name="Sunrise Junior School", county="Nakuru", learners_estimate=420,
                 message="We use Excel today", source="utm:facebook/post/launch")
        assert r.status_code == 200, r.text
        assert demo(client, phone=phone, school_name="Sunrise Junior School", message="Calling again").status_code == 200
        leads = [x for x in admin.get("/api/platform/leads") if x["phone"] == "254" + phone[1:]]
        assert len(leads) == 1  # asking twice updates the same lead
        lead = leads[0]
        assert lead["agent_id"] is None and lead["status"] == "prospect" and lead["learners_estimate"] == 420
        assert lead["source"] == "utm:facebook/post/launch" and lead["message"] == "Calling again"
        assert admin.get("/api/platform/overview")["new_leads"] >= 1
        assert not any(x["id"] == lead["id"] for x in agent.get("/api/platform/agent/leads"))

        agent_id = next(a["id"] for a in admin.get("/api/platform/agents") if a["agent_code"] == "MKT01")
        out = admin.patch(f"/api/platform/leads/{lead['id']}", {"agent_id": agent_id, "status": "demo"})
        assert out["agent"] == "Platform agent" and out["status"] == "demo"
        assert any(x["id"] == lead["id"] for x in agent.get("/api/platform/agent/leads"))
        with SessionLocal() as db:  # the agent is told by SMS
            texts = db.scalars(select(Message.body).where(Message.kind == "alert",
                                                          Message.body.contains("a new school for you: Sunrise"))).all()
        assert texts

        # the school signs up on its own later: the lead closes and the agent it was handed to is credited
        r = client.post("/api/auth/signup", json={"school_name": "Sunrise Junior School", "full_name": "Grace Wanjiru",
                                                  "phone": phone, "password": "password123"})
        assert r.status_code == 200, r.text
        done = next(x for x in admin.get("/api/platform/leads") if x["id"] == lead["id"])
        assert done["status"] == "signed" and done["tenant_id"]
        school = next(s for s in admin.get("/api/platform/schools") if s["id"] == done["tenant_id"])
        assert school["agent"] == "MKT01" and school["source"] == "utm:facebook/post/launch"
        assert any(s["tenant_id"] == done["tenant_id"] for s in agent.get("/api/platform/agent/schools"))
        assert any(r["channel"] == "facebook" and r["schools"] >= 1 for r in admin.get("/api/platform/overview")["sources"])
    finally:
        throttle.clear(KEY)


def test_an_agents_link_sends_the_lead_straight_to_them(client):
    throttle.clear(KEY)
    try:
        agent = _platform_user(client, "agent", agent_code="MKT02")
        assert demo(client, school_name="Lakeview Primary", agent_code="mkt02").status_code == 200
        mine = agent.get("/api/platform/agent/leads")
        assert any(x["school_name"] == "Lakeview Primary" and x["source"] == "agent:mkt02" for x in mine)
    finally:
        throttle.clear(KEY)


def test_the_form_checks_its_input_stops_robots_and_floods(client):
    throttle.clear(KEY)
    try:
        assert demo(client, phone="12").status_code == 422
        assert demo(client, school_name="").status_code == 422
        assert demo(client, kind="agent", school_name="", county="Kisumu").status_code == 200  # someone who wants to sell
        before = SessionLocal().scalar(select(AgentLead.id).order_by(AgentLead.id.desc()).limit(1))
        assert demo(client, website="http://spam.example").json() == {"ok": True}  # a robot filled the hidden field
        with SessionLocal() as db:
            assert db.scalar(select(AgentLead.id).order_by(AgentLead.id.desc()).limit(1)) == before
        assert demo(client).status_code == 200  # the fifth send from this address
        assert demo(client).status_code == 429  # five sends from one address in 15 minutes is the most
    finally:
        throttle.clear(KEY)


def test_a_rubbish_source_is_not_kept(client):
    throttle.clear(KEY)
    try:
        phone = unique_phone()
        assert demo(client, phone=phone, source="<script>alert(1)</script>").status_code == 200
        with SessionLocal() as db:
            assert db.scalar(select(AgentLead.source).where(AgentLead.phone == "254" + phone[1:])) is None
    finally:
        throttle.clear(KEY)


def test_only_avinaya_admins_see_and_change_every_lead(client, school):
    agent = _platform_user(client, "agent", agent_code="MKT03")
    for c in (agent, school):
        assert c.c.get("/api/platform/leads", headers=c.h).status_code == 403
        assert c.c.patch("/api/platform/leads/1", json={"status": "lost"}, headers=c.h).status_code == 403


def test_search_engines_see_published_school_websites_only(client, school):
    with SessionLocal() as db:
        t = db.get(Tenant, school.get("/api/auth/me")["active"]["tenant_id"])
        slug = t.slug
    assert f"/s/{slug}<" not in client.get("/api/public/sitemap.xml").text
    school.put("/api/site/website", {"published": True, "motto": "Learn", "about": "A school", "highlights": []})
    xml = client.get("/api/public/sitemap.xml")
    assert xml.status_code == 200 and xml.headers["content-type"].startswith("application/xml")
    assert f"/s/{slug}</loc>" in xml.text and "<loc>http" in xml.text
    robots = client.get("/api/public/robots.txt").text
    assert "Disallow: /api/" in robots and "Sitemap: " in robots and "/sitemap.xml" in robots


def test_ai_assistants_and_search_engines_are_welcome_on_public_pages_only(client):
    robots = client.get("/api/public/robots.txt").text
    for bot in ("GPTBot", "OAI-SearchBot", "PerplexityBot", "ClaudeBot", "Google-Extended", "Googlebot"):
        assert f"User-agent: {bot}\nAllow: /$" in robots, bot
    assert robots.count("Disallow: /api/") == robots.count("User-agent:")  # private everywhere
    assert "Allow: /guides" in robots
    llms = client.get("/api/public/llms.txt")
    assert llms.status_code == 200 and llms.text.startswith("# ElimuBora")
    assert "Avinaya Solutions Ltd" in llms.text and "/guides/match-mpesa-school-fees" in llms.text
    xml = client.get("/api/public/sitemap.xml").text
    assert "/guides/school-payroll-kenya</loc>" in xml and "/guides</loc>" in xml


def test_the_guide_list_matches_the_website(client):
    """The sitemap and llms.txt name the guides the website builds; adding one on either side must add it to both."""
    import pathlib
    import re

    from app.routers.marketing import GUIDES
    src = pathlib.Path(__file__).resolve().parents[2] / "frontend" / "src" / "content" / "guides.ts"
    if not src.exists():  # the backend image alone has no frontend
        return
    text = src.read_text()
    assert set(re.findall(r'slug: "([a-z0-9-]+)"', text)) == set(GUIDES)
    for slug, title in GUIDES.items():
        assert f'title: "{title}"' in text, slug


def test_a_school_website_reads_as_plain_html_for_search_and_previews(client, school):
    me = school.get("/api/auth/me")["active"]
    with SessionLocal() as db:
        slug = db.get(Tenant, me["tenant_id"]).slug
    assert client.get(f"/api/public/schools/{slug}/page").status_code == 404  # not published yet
    school.put("/api/site/website", {"published": True, "motto": "Bidii <na> Heshima",
                                     "about": "A day school in Nakuru.\nWe teach <b>well</b>.", "highlights": ["Clubs & games"]})
    r = client.get(f"/api/public/schools/{slug}/page")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    html = r.text
    assert "<h1>" in html and "A day school in Nakuru." in html and "Clubs &amp; games" in html
    assert "<b>well</b>" not in html and "&lt;b&gt;well&lt;/b&gt;" in html  # what the school typed is never markup
    assert '"@type": "School"' in html and f'/s/{slug}"' in html and 'rel="canonical"' in html
