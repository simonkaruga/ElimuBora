"""Deleting a parent's app account on request, as the privacy page promises."""
from sqlalchemy import select

from app.db import SessionLocal
from app.manage import close_parent
from app.models import PushDevice


def _sign_in(client, phone):
    code = client.post("/api/auth/otp/request", json={"phone": phone}).json()["debug_code"]
    return client.post("/api/auth/otp/verify", json={"phone": phone, "code": code})


def test_closed_parent_cannot_sign_back_in_until_undone(client, school):
    school.learner("C1", guardian_phone="0791222333")
    s = _sign_in(client, "0791222333").json()
    h = {"Authorization": f"Bearer {s['token']}"}
    token = "ExponentPushToken[closeParentTest123]"
    assert client.post("/api/parent/push", json={"token": token, "platform": "android"}, headers=h).status_code == 200

    assert close_parent("0791222333") == 0
    assert client.get("/api/parent/children", headers=h).status_code == 401  # signed out everywhere
    with SessionLocal() as db:
        assert db.scalar(select(PushDevice).where(PushDevice.token == token)) is None
    assert _sign_in(client, "0791222333").status_code == 403  # a new code does not reopen it
    assert len(school.get("/api/learners")["items"]) == 1  # the school keeps its records

    assert close_parent("0791222333", undo=True) == 0
    again = _sign_in(client, "0791222333")
    assert again.status_code == 200 and again.json()["token"]
    assert close_parent("0700000000") == 1  # nobody with that number
