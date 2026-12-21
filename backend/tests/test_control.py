"""Avinaya's control of the platform: admins need two-step sign-in, and only the server can add or remove them."""
import io
from contextlib import redirect_stdout

from sqlalchemy import select

from app import manage
from app.config import get_settings
from app.db import SessionLocal
from app.models import PlatformUser, User
from app.security import hash_password, totp_now

from tests.conftest import School, unique_phone


def as_token(client, token) -> School:
    s = object.__new__(School)
    s.c, s.token, s.h = client, token, {"Authorization": f"Bearer {token}"}
    return s


def _admin(client):
    phone = unique_phone()
    with SessionLocal() as db:
        u = User(full_name="Avinaya Admin", phone="254" + phone[1:], password_hash=hash_password("password123"))
        db.add(u)
        db.flush()
        db.add(PlatformUser(user_id=u.id, role="admin"))
        db.commit()
    return phone


def _login(client, phone, **extra):
    return client.post("/api/platform/login", json={"identifier": phone, "password": "password123", **extra})


def test_admin_must_turn_on_two_step_before_the_portal_opens(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "debug", False)
    phone = _admin(client)
    r = _login(client, phone)
    assert r.status_code == 200 and r.json()["me"]["mfa_required"] is True
    s = as_token(client, r.json()["token"])
    # only the set-up screen works
    assert s.get("/api/platform/overview", expect=403)["detail"].startswith("Turn on two-step")
    assert s.get("/api/platform/schools", expect=403)
    assert s.post("/api/platform/agents", {"full_name": "X", "phone": unique_phone(), "password": "password123",
                                           "commission_pct": 10}, expect=403)
    assert s.get("/api/platform/me")["mfa_required"] is True
    # wrong password, then the real set-up
    s.post("/api/platform/mfa/setup", {"password": "nope"}, expect=400)
    secret = s.post("/api/platform/mfa/setup", {"password": "password123"})["secret"]
    s.post("/api/platform/mfa/enable", {"code": "000000" if totp_now(secret) != "000000" else "111111"}, expect=422)
    done = s.post("/api/platform/mfa/enable", {"code": totp_now(secret)})
    assert len(done["recovery_codes"]) >= 8 and done["me"]["mfa"] is True and done["me"]["mfa_required"] is False
    assert s.get("/api/platform/overview")["schools"] >= 0
    # from now on the password alone does not sign in
    assert _login(client, phone).json() == {"mfa_required": True}
    assert _login(client, phone, code="123456").status_code == 401
    assert _login(client, phone, code=done["recovery_codes"][0]).status_code == 200
    assert _login(client, phone, code=done["recovery_codes"][0]).status_code == 401  # a recovery code works once


def test_agents_are_not_forced_and_debug_does_not_force(client, monkeypatch):
    phone = _admin(client)
    s = as_token(client, _login(client, phone).json()["token"])
    assert s.get("/api/platform/me")["mfa_required"] is False  # tests run in debug mode
    agent = s.post("/api/platform/agents", {"full_name": "Field Agent", "phone": unique_phone(), "password": "password123",
                                            "commission_pct": 10})
    monkeypatch.setattr(get_settings(), "debug", False)
    r = client.post("/api/platform/login", json={"identifier": agent["phone"], "password": "password123"})
    a = as_token(client, r.json()["token"])
    assert r.json()["me"]["mfa_required"] is False
    a.get("/api/platform/agent/leads")


def test_school_staff_cannot_reach_the_portal(client, school):
    """A school director's token, even the owner of a school, never opens the platform."""
    school.get("/api/platform/overview", expect=403)
    school.post("/api/platform/mfa/setup", {"password": "password123"}, expect=403)


def test_server_commands_list_and_remove_admins(client):
    first, second = _admin(client), _admin(client)
    out = io.StringIO()
    with redirect_stdout(out):
        assert manage.list_admins() == 0
    assert "254" + first[1:] in out.getvalue() and "TWO-STEP OFF" in out.getvalue()
    token = _login(client, second).json()["token"]
    s = as_token(client, token)
    s.get("/api/platform/me")
    with redirect_stdout(io.StringIO()):
        assert manage.remove_admin(second) == 0
    s.get("/api/platform/me", expect=401)  # signed out everywhere at once
    assert _login(client, second).status_code == 401
    with redirect_stdout(io.StringIO()):
        assert manage.remove_admin(unique_phone()) == 1  # not an admin


def test_the_last_admin_cannot_be_removed(client):
    with SessionLocal() as db:
        active = db.scalars(select(PlatformUser).where(PlatformUser.role == "admin", PlatformUser.is_active)).all()
        keep = active[0] if active else None
        for pu in active[1:]:
            pu.is_active = False
        db.commit()
        phone = db.scalar(select(User.phone).where(User.id == keep.user_id)) if keep else None
    if phone is None:
        phone = _admin(client)
        phone = "254" + phone[1:]
    out = io.StringIO()
    with redirect_stdout(out):
        assert manage.remove_admin(phone) == 1
    assert "last active admin" in out.getvalue()


def test_signups_from_one_address_are_limited(client, monkeypatch):
    from app.services import throttle
    key = "signup-ip:testclient"
    throttle.clear(key)
    monkeypatch.setattr(get_settings(), "signup_limit", 2)
    try:
        for i in range(2):
            r = client.post("/api/auth/signup", json={"school_name": f"Burst School {i} {unique_phone()}", "full_name": "A B",
                                                      "phone": unique_phone(), "password": "password123"})
            assert r.status_code == 200, r.text
        r = client.post("/api/auth/signup", json={"school_name": f"Burst School 3 {unique_phone()}", "full_name": "A B",
                                                  "phone": unique_phone(), "password": "password123"})
        assert r.status_code == 429
    finally:
        throttle.clear(key)  # the other tests sign up from the same address


def test_callbacks_fail_closed_when_the_secret_is_unset(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "mpesa_callback_token", "")
    assert client.post("/api/mpesa/c2b/confirmation", json={"TransID": "X"}).status_code == 403
    assert client.post("/api/mpesa/c2b/confirmation?token=", json={"TransID": "X"}).status_code == 403
    monkeypatch.setattr(s, "inbound_sms_token", "short")
    assert client.post("/api/ussd?token=short", data={"phoneNumber": "0712000000", "text": "1"}).status_code == 403
    monkeypatch.setattr(s, "debug", False)
    monkeypatch.setattr(s, "whatsapp_app_secret", "")
    assert client.post("/api/whatsapp/webhook", json={"entry": []}).status_code == 403
