"""Admissions from the public page to a learner, and senior-school pathways and electives."""
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Message
from tests.conftest import School, unique_phone


def slug(s: School) -> str:
    return s.get("/api/admissions/settings")["slug"]


def open_admissions(s: School, **kw):
    g = s.grade("Grade 10")
    body = {"open": True, "grade_ids": [g["id"]], "intake_year": 2027, "adm_prefix": "S", **kw}
    s.put("/api/admissions/settings", body)
    return g


def form(grade_id, phone, first="Neema", **kw):
    return {"first_name": first, "last_name": "Achieng", "gender": "F", "grade_id": grade_id,
            "guardian_name": "Mary Achieng", "guardian_phone": phone, "pathway": "STEM", **kw}


def test_public_application_to_admitted_learner(school, client):
    r = client.get(f"/api/admissions/public/{slug(school)}")
    assert r.status_code == 404  # closed until the school opens it
    g = open_admissions(school, message="Apply by 10 January")
    page = client.get(f"/api/admissions/public/{slug(school)}").json()
    assert [x["name"] for x in page["grades"]] == ["Grade 10"] and page["intake_year"] == 2027
    phone = unique_phone()
    other = school.grade("Grade 7")
    assert client.post(f"/api/admissions/public/{slug(school)}", json=form(other["id"], phone)).status_code == 422
    a = client.post(f"/api/admissions/public/{slug(school)}", json=form(g["id"], phone)).json()
    assert a["ref"] == "APP-2027-0001" and not a["already"]
    again = client.post(f"/api/admissions/public/{slug(school)}", json=form(g["id"], phone)).json()
    assert again["already"] and again["ref"] == a["ref"]  # sent twice: one application
    with SessionLocal() as db:
        assert db.scalar(select(Message).where(Message.kind == "admissions", Message.body.contains(a["ref"])))
    st = client.get(f"/api/admissions/public/{slug(school)}/status", params={"ref": a["ref"], "phone": phone})
    assert st.json()["status"] == "received"
    wrong = client.get(f"/api/admissions/public/{slug(school)}/status", params={"ref": a["ref"], "phone": unique_phone()})
    assert wrong.status_code == 404

    app_id = school.get("/api/admissions", params={"status": "open"})["applications"][0]["id"]
    school.post(f"/api/admissions/{app_id}/admit", {}, expect=409)  # no place offered yet
    r = school.post(f"/api/admissions/{app_id}/decide", {"status": "offered"})
    assert r["sms"] == 1
    school.post(f"/api/admissions/{app_id}/decide", {"status": "submitted"}, expect=422)
    out = school.post(f"/api/admissions/{app_id}/admit", {"stream_id": school.stream("Grade 10")["id"]})
    assert out["status"] == "admitted" and out["admission_no"] == "S0001"
    l = school.get(f"/api/learners/{out['learner_id']}")
    assert l["pathway"] == "STEM" and l["guardians"][0]["phone"].endswith(phone[1:])
    school.post(f"/api/admissions/{app_id}/admit", {}, expect=409)  # once only


def test_admissions_is_private_to_each_school(school, client):
    open_admissions(school)
    other = School(client)
    a = school.post("/api/admissions", form(school.grade("Grade 10")["id"], unique_phone()))
    assert a["source"] == "office"
    assert other.get("/api/admissions")["applications"] == []
    r = client.post(f"/api/admissions/{a['id']}/decide", headers=other.h, json={"status": "offered"})
    assert r.status_code == 404
    # a grade from another school cannot be applied for
    r = client.post(f"/api/admissions/public/{slug(school)}", json=form(other.grade("Grade 10")["id"], unique_phone()))
    assert r.status_code == 422


def test_one_phone_cannot_flood_the_form(school, client):
    g = open_admissions(school)
    phone = unique_phone()
    codes = [client.post(f"/api/admissions/public/{slug(school)}", json=form(g["id"], phone, first=f"Kid{i}"))
             .status_code for i in range(7)]
    assert codes[:5] == [200] * 5 and codes[-1] == 429


# ------------------------------------------------------------------------------------------ senior school

def senior(school, capacity=None):
    g = school.grade("Grade 10")
    subj = {s["code"]: s for s in school.get("/api/setup/subjects")}
    picks = [s for s in school.get("/api/setup/subjects")][:6]
    offers = [{"subject_id": picks[0]["id"], "compulsory": True}] + [
        {"subject_id": s["id"], "pathway": "STEM" if i < 3 else "Social Sciences",
         "capacity": capacity if i == 0 else None} for i, s in enumerate(picks[1:])]
    school.put(f"/api/senior/offers?grade_id={g['id']}", {"offers": offers})
    school.put("/api/senior/rules", {"electives": 3, "min_in_pathway": 2, "choices_open": True})
    return g, [o["subject_id"] for o in offers[1:]], picks[0]["id"], subj


def test_choices_follow_the_rules_and_mark_sheets_follow_choices(school):
    g, el, compulsory, _ = senior(school)
    a = school.learner("SN1", first="Ann", grade="Grade 10")
    b = school.learner("SN2", first="Ben", grade="Grade 10")
    put = lambda l, body, expect=200: school.c.put(f"/api/senior/choices/{l['id']}", json=body,  # noqa: E731
                                                   headers=school.h).status_code == expect
    assert put(a, {"pathway": "STEM", "subject_ids": el[:2]}, 422)  # two, not three
    assert put(a, {"pathway": "STEM", "subject_ids": [compulsory, *el[:2]]}, 422)  # compulsory is not a choice
    assert put(a, {"pathway": "STEM", "subject_ids": [el[0], el[3], el[4]]}, 422)  # one from the pathway
    assert put(a, {"pathway": "STEM", "subject_ids": el[:3]})
    assert put(b, {"pathway": "Social Sciences", "subject_ids": [el[3], el[4], el[0]]})
    ch = school.get(f"/api/senior/choices?grade_id={g['id']}")
    assert all(x["complete"] for x in ch["learners"])
    assert next(o for o in ch["offers"] if o["subject_id"] == el[0])["taken"] == 2
    # marks: the elective lists its takers only, the compulsory subject everyone
    term = school.term()
    scheme = next(x for x in school.get("/api/setup/grading-schemes") if x["kind"] == "cbe")
    exam = school.post("/api/academics/exams", {"term_id": term["id"], "grade_id": g["id"],
                                               "grading_scheme_id": scheme["id"], "name": "Opener"})
    names = lambda sid: [x["name"].split()[0] for x in school.get(  # noqa: E731
        f"/api/academics/exams/{exam['id']}/sheet", params={"subject_id": sid})["learners"]]
    assert names(el[1]) == ["Ann"] and names(el[3]) == ["Ben"] and names(compulsory) == ["Ann", "Ben"]
    # an elective someone takes cannot be dropped from the offer
    r = school.c.put(f"/api/senior/offers?grade_id={g['id']}", headers=school.h,
                     json={"offers": [{"subject_id": compulsory, "compulsory": True}]})
    assert r.status_code == 409


def test_last_place_goes_to_one_learner(school):
    g, el, _, _ = senior(school, capacity=1)
    ls = [school.learner(f"SC{i}", first=f"L{i}", grade="Grade 10") for i in range(2)]

    def go(l):
        return school.c.put(f"/api/senior/choices/{l['id']}", headers=school.h,
                            json={"pathway": "STEM", "subject_ids": el[:3]}).status_code

    with ThreadPoolExecutor(2) as ex:
        assert sorted(ex.map(go, ls)) == [200, 409]
