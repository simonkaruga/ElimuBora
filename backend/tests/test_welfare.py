"""Discipline and merits, the sick bay, exeat passes at the gate, and visitors."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Message
from tests.conftest import School, unique_phone
from tests.test_phase7 import staff


def texts(phone: str, kind: str) -> list[str]:
    with SessionLocal() as db:
        return list(db.scalars(select(Message.body).where(Message.kind == kind,
                                                          Message.to_phone.like("%" + phone[1:]))
                               .order_by(Message.id)))


def test_conduct_records_points_and_parent_sms(school):
    phone = unique_phone()
    l = school.learner("W1", first="Juma", guardian_phone=phone)
    r = school.post("/api/welfare/conduct", {"learner_id": l["id"], "category": "Fighting", "severity": "major",
                                             "points": 5, "description": "Fought at lunch", "action": "detention",
                                             "notify": True})
    assert r["points"] == -5 and r["status"] == "open" and r["parent_notified"]
    assert "major fighting" in texts(phone, "conduct")[0]
    m = school.post("/api/welfare/conduct", {"learner_id": l["id"], "kind": "merit", "category": "Leadership",
                                             "points": -3, "description": "Led the clean-up"})
    assert m["points"] == 3 and m["status"] == "closed"
    for i in range(2):
        school.post("/api/welfare/conduct", {"learner_id": l["id"], "category": "Lateness",
                                             "description": f"Late {i}", "points": 1})
    s = school.get("/api/welfare/conduct/summary")
    assert s["incidents"] == 3 and s["repeat"][0]["learner_id"] == l["id"] and s["repeat"][0]["points"] == -4
    assert s["categories"][0] == {"category": "Lateness", "count": 2}
    school.post(f"/api/welfare/conduct/{r['id']}/close")
    assert len(school.get("/api/welfare/conduct", params={"status": "open"})) == 2


def test_teachers_cannot_suspend_or_open_health_records(school, client):
    l = school.learner("W2")
    _, t, _ = staff(school, client, "Tea Cher")
    r = client.post("/api/welfare/conduct", headers=t.h, json={
        "learner_id": l["id"], "category": "Bullying", "description": "x" * 5, "action": "suspension"})
    assert r.status_code == 403
    assert client.get("/api/welfare/clinic", headers=t.h).status_code == 403


def test_sick_bay_tells_the_parent_when_the_child_must_leave(school):
    phone = unique_phone()
    l = school.learner("W3", first="Akinyi", guardian_phone=phone, medical_notes="Asthmatic")
    v = school.post("/api/welfare/clinic", {"learner_id": l["id"], "complaint": "Headache", "temperature": 37.1,
                                            "notify": False})
    assert not v["parent_notified"] and v["medical_notes"] == "Asthmatic"
    v = school.post("/api/welfare/clinic", {"learner_id": l["id"], "complaint": "High fever", "temperature": 39.4,
                                            "outcome": "sent_home", "notify": False})
    assert v["parent_notified"] and "collect" in texts(phone, "clinic")[0]
    assert "fever" not in texts(phone, "clinic")[0]  # the SMS does not say why
    ls = [school.learner(f"WC{i}") for i in range(5)]
    for x in ls:
        school.post("/api/welfare/clinic", {"learner_id": x["id"], "complaint": "Diarrhoea", "notify": False})
    assert school.get("/api/welfare/clinic")["clusters"] == [{"complaint": "diarrhoea", "learners": 5}]


def test_exeat_from_approval_through_the_gate_and_back(school, client):
    phone = unique_phone()
    l = school.learner("W4", first="Baraka", guardian_phone=phone)
    t0 = datetime.now(timezone.utc)
    body = {"learner_id": l["id"], "reason": "Dental appointment", "leaves_at": t0.isoformat(),
            "due_back_at": (t0 + timedelta(hours=6)).isoformat(), "collected_by": "Mother"}
    e = school.post("/api/welfare/exeats", body)
    school.post("/api/welfare/exeats", body, expect=409)  # one open pass at a time
    assert e["code"] in texts(phone, "exeat")[0]
    other = School(client)
    assert client.get(f"/api/welfare/gate/{e['code']}", headers=other.h).status_code == 404
    g = school.get(f"/api/welfare/gate/{e['code'].lower()}")
    assert g["name"].startswith("Baraka") and g["status"] == "approved"
    school.post(f"/api/welfare/exeats/{e['id']}/gate", {"action": "returned"}, expect=409)
    assert school.post(f"/api/welfare/exeats/{e['id']}/gate", {"action": "out"})["status"] == "out"
    assert school.post(f"/api/welfare/exeats/{e['id']}/gate", {"action": "returned"})["status"] == "returned"
    sms = texts(phone, "exeat")
    assert "left school" in sms[1] and "back in school" in sms[2]
    # a pass for next week does not open the gate today
    later = {**body, "leaves_at": (t0 + timedelta(days=7)).isoformat(),
             "due_back_at": (t0 + timedelta(days=8)).isoformat()}
    e2 = school.post("/api/welfare/exeats", later)
    school.post(f"/api/welfare/exeats/{e2['id']}/gate", {"action": "out"}, expect=409)


def test_visitors_book(school):
    v = school.post("/api/welfare/visitors", {"name": "John Kamau", "purpose": "Fees enquiry", "vehicle_reg": "kcb 123a"})
    assert v["vehicle_reg"] == "KCB123A"
    assert [x["id"] for x in school.get("/api/welfare/visitors", params={"inside": True})] == [v["id"]]
    school.post(f"/api/welfare/visitors/{v['id']}/out")
    assert school.get("/api/welfare/visitors", params={"inside": True}) == []
    assert len(school.get("/api/welfare/visitors")) == 1


def test_leaving_certificate_and_id_cards(school):
    l = school.learner("W9", first="Imani", guardian_phone=unique_phone())
    school.post(f"/api/learners/{l['id']}/leaving-certificate", {}, expect=409)  # still a learner here
    school.post(f"/api/learners/{l['id']}/status", {"status": "transferred"})
    c = school.post(f"/api/learners/{l['id']}/leaving-certificate", {"reason": "Transfer"})
    assert c["serial"] == "LC-00001" and c["learner"]["name"].startswith("Imani") and "balance" not in str(c)
    school.learner("W10", first="Zawadi")
    cards = school.get("/api/learners/id-cards", params={"grade_id": school.grade()["id"]})
    assert [x["admission_no"] for x in cards["cards"]] == ["W10"] and cards["cards"][0]["emergency"]
