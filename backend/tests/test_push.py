"""Push notifications to the parent app: registering a phone, what queues a push, and sending through Expo."""
from datetime import date

from sqlalchemy import select

from app.db import SessionLocal
from app.models import PushDevice, PushMessage
from app.services import push

from tests.conftest import School, unique_phone

TOKEN = "ExponentPushToken[abcdefghijklmnop1234]"


def _parent(client, phone: str) -> dict:
    code = client.post("/api/auth/otp/request", json={"phone": phone}).json()["debug_code"]
    token = client.post("/api/auth/otp/verify", json={"phone": phone, "code": code}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _queued(token: str) -> list[PushMessage]:
    with SessionLocal() as db:
        return list(db.scalars(select(PushMessage).where(PushMessage.token == token).order_by(PushMessage.id)))


def _clear(token: str) -> None:
    with SessionLocal() as db:
        for m in db.scalars(select(PushMessage).where(PushMessage.token == token)):
            m.status = "sent"
        db.commit()


def test_parent_app_gets_receipts_notices_and_absences(client):
    school, phone = School(client), unique_phone()
    l = school.learner("P1", first="Wanjiru", guardian_phone=phone)
    h = _parent(client, phone)
    tok = TOKEN.replace("abc", "p01")
    assert client.post("/api/parent/push", json={"token": "not-a-token", "platform": "android"}, headers=h).status_code == 422
    assert client.post("/api/parent/push", json={"token": tok, "platform": "android"}, headers=h).status_code == 200
    # staff cannot register a phone for parents' news
    assert client.post("/api/parent/push", json={"token": tok, "platform": "android"}, headers=school.h).status_code == 403

    school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 50000, "method": "cash"})
    q = _queued(tok)
    assert len(q) == 1 and q[0].kind == "receipt" and q[0].title.startswith("Test School")
    assert "received KES 500" in q[0].body and not q[0].body.startswith("Test School")  # name is the title
    assert q[0].data == {"learner_id": l["id"]}

    school.post("/api/messages/notices", {"title": "Sports day", "body": "Friday at 9am."})
    assert [m.kind for m in _queued(tok)][-1] == "notice"

    # marked absent without SMS: the app still hears, once
    stream = school.stream()
    mark = {"stream_id": stream["id"], "day": str(date.today()), "marks": [{"learner_id": l["id"], "status": "absent"}], "notify_absent": False}
    school.post("/api/attendance", mark)
    assert [m.kind for m in _queued(tok)].count("absence") == 1


def test_sending_through_expo_and_dropping_dead_phones(client, monkeypatch):
    school, phone = School(client), unique_phone()
    school.learner("P2", guardian_phone=phone)
    h = _parent(client, phone)
    live, dead = TOKEN.replace("abc", "l02"), TOKEN.replace("abc", "d02")
    for t in (live, dead):
        client.post("/api/parent/push", json={"token": t, "platform": "ios"}, headers=h)
    with SessionLocal() as db:  # anything else still queued from other tests must not get in the way
        for m in db.scalars(select(PushMessage).where(PushMessage.status == "pending")):
            m.status = "sent"
        db.commit()
    school.post("/api/messages/notices", {"title": "Half term", "body": "Closes Thursday."})
    assert len(_queued(live)) == len(_queued(dead)) == 1

    sent = []

    class Res:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{"status": "ok", "id": "x"} if m["to"] == live else
                             {"status": "error", "message": "gone", "details": {"error": "DeviceNotRegistered"}}
                             for m in self.payload]}

    def fake_post(url, json, headers, timeout):
        sent.extend(json)
        return Res(json)

    monkeypatch.setattr(push.httpx, "post", fake_post)
    with SessionLocal() as db:
        assert push.send_pending(db) == 1
    assert {m["to"] for m in sent} == {live, dead} and sent[0]["title"].startswith("Test School")
    assert _queued(live)[0].status == "sent" and _queued(dead)[0].status == "failed"
    with SessionLocal() as db:  # the dead phone is forgotten, the live one kept
        assert db.scalar(select(PushDevice).where(PushDevice.token == dead)) is None
        assert db.scalar(select(PushDevice).where(PushDevice.token == live)) is not None

    # the push service down: retried, then given up after three tries
    school.post("/api/messages/notices", {"title": "Rain", "body": "Bring umbrellas."})

    def down(*a, **kw):
        raise ConnectionError("no route")

    monkeypatch.setattr(push.httpx, "post", down)
    for _ in range(3):
        with SessionLocal() as db:
            push.send_pending(db)
    m = _queued(live)[-1]
    assert m.status == "failed" and m.attempts == 3 and "ConnectionError" in m.error

    # sign-out removes the phone
    client.post("/api/parent/push/remove", json={"token": live, "platform": "ios"}, headers=h)
    with SessionLocal() as db:
        assert db.scalar(select(PushDevice).where(PushDevice.token == live)) is None


def test_a_phone_moves_to_the_parent_now_signed_in(client):
    school, a, b = School(client), unique_phone(), unique_phone()
    school.learner("P3", guardian_phone=a)
    school.learner("P4", guardian_phone=b)
    tok = TOKEN.replace("abc", "m03")
    client.post("/api/parent/push", json={"token": tok, "platform": "android"}, headers=_parent(client, a))
    client.post("/api/parent/push", json={"token": tok, "platform": "android"}, headers=_parent(client, b))
    with SessionLocal() as db:
        rows = db.scalars(select(PushDevice).where(PushDevice.token == tok)).all()
    assert len(rows) == 1
    _clear(tok)
