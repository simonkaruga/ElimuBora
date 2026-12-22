"""Fingerprint, face and card scanners: ZKTeco push, card readers with a key, and the gate page."""
from datetime import datetime, timedelta

from sqlalchemy import select

from app.db import SessionLocal
from app.models import AttendanceRecord, Message
from app.routers import bus
from app.services.mpesa import EAT
from tests.conftest import School, unique_phone
from tests.test_phase6 import put
from tests.test_phase7 import staff


def serial() -> str:
    return f"CKJ{unique_phone()[-7:]}"


def zk_line(code: str, at: datetime, verify: int = 1) -> str:
    return f"{code}\t{at.astimezone(EAT):%Y-%m-%d %H:%M:%S}\t0\t{verify}\t0\t0\t0"


def zk_post(client, sn: str, lines: list[str]):
    return client.post(f"/iclock/cdata?SN={sn}&table=ATTLOG&Stamp=9999", content="\n".join(lines).encode())


def record(learner_id: int):
    with SessionLocal() as db:
        return db.scalar(select(AttendanceRecord).where(AttendanceRecord.learner_id == learner_id))


def test_a_fingerprint_scanner_marks_learners_present_and_clocks_staff_in(school, client):
    amani = school.learner("G7-101")
    late = school.learner("G7-102", "Baraka")
    school.post("/api/hr/staff", {"full_name": "Grace Guard", "staff_no": "S-09"})
    school.put("/api/gate/settings", {"late_after": "07:45", "tell_parents": "off"})
    sn = serial()
    school.post("/api/gate/devices", {"name": "Main gate", "kind": "zkteco", "serial_no": sn.lower()})
    hello = client.get(f"/iclock/cdata?SN={sn}&options=all")
    assert hello.status_code == 200 and "TransFlag" in hello.text and "TimeZone=3" in hello.text
    today = datetime.now(EAT).replace(second=0, microsecond=0)
    early, after = today.replace(hour=7, minute=10), today.replace(hour=8, minute=5)
    if after > datetime.now(EAT):  # the test runs before 8: use yesterday, which the scanner may still send
        early, after = early - timedelta(days=1), after - timedelta(days=1)
    lines = [zk_line("G7-101", early), zk_line("g7-102", after, 15), zk_line("S-09", early, 1),
             zk_line("9999", early, 2), "rubbish"]
    r = zk_post(client, sn, lines)
    assert r.status_code == 200 and r.text == "OK: 4"
    assert zk_post(client, sn, lines).text == "OK: 0"  # the scanner sent them again: nothing changes
    assert record(amani["id"]).status == "present" and record(late["id"]).status == "late"
    day = early.date().isoformat()
    log = school.get(f"/api/gate/log?day={day}")
    assert log["unknown"] == ["9999"] and log["learners_in"] == 2
    assert {s["method"] for s in log["scans"]} == {"fingerprint", "face", "card"}
    report = school.get(f"/api/gate/staff-report?start={day}&end={day}")
    assert [(x["name"], x["first_in"], x["late"]) for x in report] == [("Grace Guard", "07:10", False)]
    assert client.get(f"/iclock/getrequest?SN={sn}").text == "OK"
    assert school.get("/api/gate/devices")[0]["last_seen_at"]


def test_scanners_are_refused_when_unknown_off_or_not_in_the_plan(school, client):
    assert client.get("/iclock/cdata?SN=NOSUCH1&options=all").status_code == 404
    sn = serial()
    d = school.post("/api/gate/devices", {"name": "Gate", "kind": "zkteco", "serial_no": sn, "allowed_ip": "10.1.2.3"})
    assert client.get(f"/iclock/cdata?SN={sn}").status_code == 403  # the test client is not 10.1.2.3
    school.put(f"/api/gate/devices/{d['id']}", {"name": "Gate", "kind": "zkteco", "serial_no": sn, "is_active": False})
    assert client.get(f"/iclock/cdata?SN={sn}").status_code == 403
    school.put(f"/api/gate/devices/{d['id']}", {"name": "Gate", "kind": "zkteco", "serial_no": sn})
    assert client.get(f"/iclock/cdata?SN={sn}").status_code == 200
    other = School(client)  # the same serial number cannot be claimed by another school
    r = other.c.post("/api/gate/devices", json={"name": "Mine", "kind": "zkteco", "serial_no": sn}, headers=other.h)
    assert r.status_code == 409 and other.get("/api/gate/devices") == []
    put(school, plan="core", trial_ends_on=None)
    assert client.get(f"/iclock/cdata?SN={sn}").status_code == 402
    assert school.c.get("/api/gate/log", headers=school.h).status_code == 402


def test_a_card_reader_posts_scans_with_its_key(school, client):
    l = school.learner("G7-201")
    d = school.post("/api/gate/devices", {"name": "Library reader", "kind": "reader", "direction": "in"})
    assert d["key"] and school.get("/api/gate/devices")[0].get("key") is None  # shown once
    school.post("/api/gate/tags", {"code": "04 a1 b2 c3", "learner_id": l["id"]})
    at = datetime.now(EAT).isoformat()
    body = {"punches": [{"code": "04A1B2C3", "at": at}, {"code": "04A1B2C3", "at": at}]}
    assert client.post("/api/gate/punch", json=body, headers={"X-Device-Key": "wrong"}).status_code == 401
    r = client.post("/api/gate/punch", json=body, headers={"X-Device-Key": d["key"]})
    assert r.json() == {"saved": 1, "received": 2} and record(l["id"]).status == "present"
    key2 = school.post(f"/api/gate/devices/{d['id']}/new-key")["key"]
    assert client.post("/api/gate/punch", json=body, headers={"X-Device-Key": d["key"]}).status_code == 401
    assert client.post("/api/gate/punch", json=body, headers={"X-Device-Key": key2}).json()["saved"] == 0


def test_the_gate_page_scans_in_and_out_and_keeps_the_teachers_register(school, client):
    school.learner("G7-301", guardian_phone=(phone := unique_phone()))
    b = school.learner("G7-302", "Baraka")
    school.put("/api/gate/settings", {"tell_parents": "sms"})
    _, guard, _ = staff(school, client, "Gate Guard", role="staff")
    first = guard.post("/api/gate/scan", {"code": "g7-301", "typed": True})
    assert first["direction"] == "in" and first["name"].startswith("Amani") and first["kind"] == "learner"
    assert first["has_photo"] is False  # the guard sees the passport photo when there is one
    assert guard.post("/api/gate/scan", {"code": "G7-301"})["direction"] == "out"
    with SessionLocal() as db:
        texts = [m.body for m in db.scalars(select(Message).where(Message.to_phone.contains(phone[-9:]),
                                                                  Message.kind == "gate"))]
    assert len(texts) == 2 and "arrived at school" in texts[0] and "left school" in texts[1]
    # a teacher marked Baraka absent before the scan: the register stands
    stream = school.stream()
    school.post("/api/attendance", {"stream_id": stream["id"], "day": datetime.now(EAT).date().isoformat(),
                                    "marks": [{"learner_id": b["id"], "status": "absent"}], "notify_absent": False})
    guard.post("/api/gate/scan", {"code": "G7-302"})
    assert record(b["id"]).status == "absent"
    r = guard.c.post("/api/gate/scan", json={"code": "NOBODY"}, headers=guard.h)
    assert r.status_code == 404 and "not linked" in r.json()["detail"]
    later = (datetime.now(EAT) - timedelta(days=8)).isoformat()  # queued offline far too long ago
    assert guard.c.post("/api/gate/scan", json={"code": "G7-301", "at": later}, headers=guard.h).status_code == 422


def test_cards_link_to_one_person_in_one_school(school, client):
    l = school.learner("G7-401")
    t = school.post("/api/gate/tags", {"code": "ABC123", "learner_id": l["id"]})
    r = school.c.post("/api/gate/tags", json={"code": "abc123", "learner_id": l["id"]}, headers=school.h)
    assert r.status_code == 409
    assert school.get("/api/gate/tags?q=amani")[0]["code"] == "ABC123"
    assert [p["number"] for p in school.get("/api/gate/people?q=G7-40")] == ["G7-401"]
    other = School(client)
    assert other.c.delete(f"/api/gate/tags/{t['id']}", headers=other.h).status_code == 404
    r = other.c.post("/api/gate/tags", json={"code": "X1", "learner_id": l["id"]}, headers=other.h)
    assert r.status_code == 404  # another school's learner
    _, teacher, _ = staff(school, client, "Tim Teacher")
    assert teacher.c.post("/api/gate/devices", json={"name": "x1", "kind": "reader"}, headers=teacher.h).status_code == 403


def test_parents_see_which_stop_the_bus_is_near():
    class S:  # stand-ins for route stops
        def __init__(self, i, name, lat, lng):
            self.id, self.sequence, self.name, self.lat, self.lng = i, i, name, lat, lng

    class R:
        stops = [S(1, "Kayole", -1.2760, 36.9100), S(2, "Donholm", -1.2950, 36.8890),
                 S(3, "Jogoo Road", -1.2980, 36.8600), S(4, "No place yet", None, None)]

    n = bus.near(R, R.stops[2], -1.2948, 36.8885)  # by Donholm
    assert n["stop"] == "Donholm" and n["stops_away"] == 1 and 2 < n["km_to_yours"] < 4
    assert [s["here"] for s in n["stops"]] == [False, True, False, False]
    assert bus.near(type("E", (), {"stops": [S(1, "x", None, None)]}), None, -1.29, 36.88) is None


def test_an_open_scanner_heard_from_a_new_address_is_logged(school, client):
    from app.models import AuditLog, GateDevice
    sn = serial()
    d = school.post("/api/gate/devices", {"name": "Side gate", "kind": "zkteco", "serial_no": sn})
    assert client.get(f"/iclock/cdata?SN={sn}").status_code == 200
    assert client.get(f"/iclock/cdata?SN={sn}").status_code == 200  # same address: nothing to note
    with SessionLocal() as db:
        db.get(GateDevice, d["id"]).last_ip = "10.9.9.9"
        db.commit()
    assert client.get(f"/iclock/cdata?SN={sn}").status_code == 200
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.action == "gate.device_new_address",
                                                 AuditLog.entity_id == d["id"])).all()
    assert len(logs) == 1 and logs[0].data == {"before": "10.9.9.9", "now": "testclient"}
    # locked to the address it uses now, as the button on the gate page does
    seen = next(x for x in school.get("/api/gate/devices") if x["id"] == d["id"])
    school.put(f"/api/gate/devices/{d['id']}", {**{k: seen[k] for k in ("name", "kind", "serial_no", "direction",
                                                                        "is_active")}, "allowed_ip": "10.1.1.1"})
    assert client.get(f"/iclock/cdata?SN={sn}").status_code == 403
