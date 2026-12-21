"""The school's brand and public website, and teachers' lesson plans drafted by Claude."""
import pytest

from app.services import ai
from tests.conftest import School
from tests.test_ai import Fake, overloaded
from tests.test_phase7 import staff


@pytest.fixture
def fake():
    f = Fake()
    ai.use_client(f)
    yield f
    ai.use_client(None)


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 200


def upload(s: School, data: bytes, name="logo.png", expect=200):
    r = s.c.put("/api/site/logo", headers=s.h, files={"file": (name, data, "image/png")})
    assert r.status_code == expect, r.text
    return r.json()


# ------------------------------------------------------------------------------------------------- brand

def test_brand_colour_and_logo_reach_the_portal_and_are_served_publicly(school, client):
    me = school.get("/api/auth/me")["school"]
    assert me["brand_colour"] is None and me["logo"] is None and me["slug"]
    school.put("/api/site/brand", {"brand_colour": "#1D4ED8"})
    r = school.c.put("/api/site/brand", json={"brand_colour": "blue"}, headers=school.h)
    assert r.status_code == 422
    out = upload(school, PNG)
    assert out["logo"].startswith(f"/api/public/schools/{me['slug']}/logo?v=")
    me = school.get("/api/auth/me")["school"]
    assert me["brand_colour"] == "#1d4ed8" and me["logo"] == out["logo"]
    img = client.get(out["logo"])  # no sign-in: it goes on the public website too
    assert img.status_code == 200 and img.content == PNG and img.headers["content-type"] == "image/png"
    assert img.headers["x-content-type-options"] == "nosniff" and "public" in img.headers["cache-control"]
    school.c.delete("/api/site/logo", headers=school.h)
    assert client.get(out["logo"]).status_code == 404 and school.get("/api/auth/me")["school"]["logo"] is None


def test_a_logo_must_be_a_small_image(school):
    upload(school, b"<svg onload=alert(1)></svg>", "logo.svg", expect=422)
    upload(school, b"GIF89a" + b"\0" * 50, "logo.gif", expect=422)
    upload(school, PNG + b"\0" * 300 * 1024, expect=413)


def test_cover_photo_heads_the_dashboard_and_the_website(school, client):
    slug = school.get("/api/auth/me")["school"]["slug"]
    assert school.get("/api/auth/me")["school"]["cover"] is None
    jpg = b"\xff\xd8\xff\xe0" + b"\0" * 400
    r = school.c.put("/api/site/cover", headers=school.h, files={"file": ("cover.jpg", jpg, "image/jpeg")})
    assert r.status_code == 200, r.text
    url = r.json()["cover"]
    assert url.startswith(f"/api/public/schools/{slug}/cover?v=")
    assert school.get("/api/auth/me")["school"]["cover"] == url
    got = client.get(url)  # public, like the logo: the website shows it to visitors
    assert got.status_code == 200 and got.content == jpg and got.headers["content-type"] == "image/jpeg"
    assert got.headers["x-content-type-options"] == "nosniff"
    big = b"\xff\xd8\xff\xe0" + b"\0" * (900 * 1024)
    assert school.c.put("/api/site/cover", headers=school.h,
                        files={"file": ("c.jpg", big, "image/jpeg")}).status_code == 413
    assert school.c.put("/api/site/cover", headers=school.h,
                        files={"file": ("c.svg", b"<svg/>", "image/svg+xml")}).status_code == 422
    _, teacher, _ = staff(school, client, "Tr Cover", "teacher")
    assert teacher.c.put("/api/site/cover", headers=teacher.h,
                         files={"file": ("c.jpg", jpg, "image/jpeg")}).status_code == 403
    assert school.c.delete("/api/site/cover", headers=school.h).json()["cover"] is None
    assert client.get(url).status_code == 404


def test_only_the_head_changes_the_brand_and_website(school, client):
    _, teacher, _ = staff(school, client, "Tess Teacher")
    for method, url, body in (("put", "/api/site/brand", {"brand_colour": "#000000"}),
                              ("put", "/api/site/website", {"published": True, "about": "x"}),
                              ("post", "/api/site/posts", {"title": "Hi", "body": "Hello"})):
        assert getattr(teacher.c, method)(url, json=body, headers=teacher.h).status_code == 403
    assert teacher.c.get("/api/site", headers=teacher.h).status_code == 403


# ----------------------------------------------------------------------------------------------- website

def test_website_is_off_until_published_and_then_shows_news(school, client):
    slug = school.get("/api/auth/me")["school"]["slug"]
    assert client.get(f"/api/public/schools/{slug}").status_code == 404
    r = school.c.put("/api/site/website", json={"published": True, "about": "  "}, headers=school.h)
    assert r.status_code == 422  # nothing to show yet
    school.put("/api/site/website", {"published": True, "motto": "Strive to excel",
                                     "about": "A day school in Nakuru.", "highlights": ["CBE from PP1", " ", "Bus"]})
    school.post("/api/site/posts", {"title": "Sports day", "body": "Parents are welcome on Friday."})
    hidden = school.post("/api/site/posts", {"title": "Draft", "body": "Not yet", "published": False})
    site = client.get(f"/api/public/schools/{slug}").json()
    assert site["motto"] == "Strive to excel" and site["highlights"] == ["CBE from PP1", "Bus"]
    assert [p["title"] for p in site["posts"]] == ["Sports day"] and site["admissions_open"] is False
    assert "phone" in site and "settings" not in site
    school.put(f"/api/site/posts/{hidden['id']}", {"title": "Open day", "body": "Saturday", "published": True})
    assert len(client.get(f"/api/public/schools/{slug}").json()["posts"]) == 2
    assert len(school.get("/api/site")["posts"]) == 2
    school.put("/api/site/website", {"published": False, "about": "A day school in Nakuru."})
    assert client.get(f"/api/public/schools/{slug}").status_code == 404


def test_one_school_cannot_touch_anothers_news(school, client):
    p = school.post("/api/site/posts", {"title": "Mine", "body": "Ours"})
    other = School(client)
    assert other.c.put(f"/api/site/posts/{p['id']}", json={"title": "Taken", "body": "Ours now"},
                       headers=other.h).status_code == 404
    assert other.c.delete(f"/api/site/posts/{p['id']}", headers=other.h).status_code == 404
    assert other.get("/api/site")["posts"] == []


# ------------------------------------------------------------------------------------------ lesson plans

def plan() -> ai.DraftLessonPlan:
    S = ai.LessonStep
    return ai.DraftLessonPlan(
        title="Adding fractions with the same denominator", key_inquiry_question="How do we share a chapati fairly?",
        outcomes=["Add fractions with the same denominator", "Use fractions in everyday sharing"],
        core_competencies=["Critical thinking and problem solving"], values=["Unity"],
        resources=["Paper circles", "Learner's Book"],
        introduction=S(minutes=5, teacher="Asks how a chapati is shared among four", learners="Discuss in pairs"),
        development=[S(minutes=15, teacher="Folds paper circles", learners="Fold and shade quarters"),
                     S(minutes=15, teacher="Writes sums on the board", learners="Work out sums in groups")],
        conclusion=S(minutes=5, teacher="Sums up", learners="Say what they learnt"),
        assessment=["Oral questions", "Written exercise of five sums"])


def test_lesson_plans_are_drafted_by_claude_then_saved_by_the_teacher(school, client, fake):
    maths = next(s for s in school.get("/api/setup/subjects") if s["code"] == "MAT")
    g = school.grade()
    _, teacher, _ = staff(school, client, "Wanjiru Teacher")
    fake.answers.append(plan())
    body = {"grade_id": g["id"], "subject_id": maths["id"], "strand": "Numbers", "sub_strand": "Fractions",
            "minutes": 40}
    draft = teacher.post("/api/lms/plans/draft", body)["plan"]
    assert draft["title"].startswith("Adding fractions") and len(draft["development"]) == 2
    sent = fake.prompt()
    assert "Grade 7" in sent and "Fractions" in sent and "40 minutes" in sent
    assert fake.sent[0]["output_config"] == {"effort": "medium"}
    assert teacher.get("/api/lms/plans") == []  # a draft is not saved
    draft["outcomes"].append("Explain their answer to a partner")  # the teacher edits it
    saved = teacher.post("/api/lms/plans", {**body, "title": draft["title"], "body": draft})
    got = teacher.get(f"/api/lms/plans/{saved['id']}")
    assert got["author"] == "Wanjiru Teacher" and len(got["body"]["outcomes"]) == 3
    assert [p["id"] for p in school.get("/api/lms/plans")] == [saved["id"]]  # the head sees the school's plans


def test_lesson_plans_are_checked_and_belong_to_their_author(school, client):
    maths = next(s for s in school.get("/api/setup/subjects") if s["code"] == "MAT")
    _, a, _ = staff(school, client, "Author Teacher")
    _, b, _ = staff(school, client, "Other Teacher")
    body = {"grade_id": school.grade()["id"], "subject_id": maths["id"], "strand": "Numbers", "title": "Fractions",
            "body": plan().model_dump()}
    assert a.c.post("/api/lms/plans", json={**body, "body": {"title": "half a plan"}},
                    headers=a.h).status_code == 422
    pid = a.post("/api/lms/plans", body)["id"]
    assert b.c.put(f"/api/lms/plans/{pid}", json={**body, "title": "Mine now"}, headers=b.h).status_code == 403
    assert b.c.delete(f"/api/lms/plans/{pid}", headers=b.h).status_code == 403
    a.put(f"/api/lms/plans/{pid}", {**body, "title": "Fractions 2"})
    assert school.get(f"/api/lms/plans/{pid}")["title"] == "Fractions 2"
    other = School(client)
    assert other.c.get(f"/api/lms/plans/{pid}", headers=other.h).status_code == 404
    other_maths = next(s for s in other.get("/api/setup/subjects") if s["code"] == "MAT")
    assert a.c.post("/api/lms/plans", json={**body, "subject_id": other_maths["id"]},
                    headers=a.h).status_code == 404  # another school's subject
    school.c.delete(f"/api/lms/plans/{pid}", headers=school.h)  # the head may tidy up
    assert school.get("/api/lms/plans") == []


def test_lesson_plan_drafts_say_why_when_claude_is_not_there(school, fake):
    maths = next(s for s in school.get("/api/setup/subjects") if s["code"] == "MAT")
    body = {"grade_id": school.grade()["id"], "subject_id": maths["id"], "strand": "Numbers"}
    fake.answers.append(overloaded())
    assert "could not draft" in school.post("/api/lms/plans/draft", body, expect=502)["detail"]
    school.patch("/api/setup/school", {"settings": {"ai_off": True}})
    assert "turned Claude off" in school.post("/api/lms/plans/draft", body, expect=409)["detail"]
