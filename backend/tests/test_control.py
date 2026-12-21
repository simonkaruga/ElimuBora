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


# ------------------------------------------------------------------ super admin panel

def _admin_session(client):
    phone = _admin(client)
    return as_token(client, _login(client, phone).json()["token"])


def _sign_in(client, phone, password):
    return client.post("/api/auth/login", json={"identifier": phone, "password": password})


def test_avinaya_opens_a_school_and_manages_its_admins(client):
    av = _admin_session(client)
    head = unique_phone()
    made = av.post("/api/platform/schools", {"school_name": f"Avinaya Pilot {head}", "head_name": "Mary Head",
                                             "head_phone": head, "county": "Nakuru", "plan": "complete"})
    assert made["temp_password"] and made["own_password"] is False
    assert _sign_in(client, head, made["temp_password"]).status_code == 200  # the head can sign in with it
    sid = made["id"]
    detail = av.get(f"/api/platform/schools/{sid}")
    assert detail["plan"] == "complete" and [s["role"] for s in detail["staff"]] == ["director"]
    assert detail["staff"][0]["must_choose_password"] is True
    assert any(a["action"] == "platform.school_opened" for a in detail["activity"])

    # a bursar, then the same role again is refused
    bursar = unique_phone()
    added = av.post(f"/api/platform/schools/{sid}/admins", {"full_name": "Ben Bursar", "phone": bursar, "role": "bursar"})
    assert added["temp_password"] and _sign_in(client, bursar, added["temp_password"]).status_code == 200
    av.post(f"/api/platform/schools/{sid}/admins", {"full_name": "Ben Bursar", "phone": bursar, "role": "bursar"}, expect=409)

    # locked out: a new one-time password, the old sessions end
    old = as_token(client, _sign_in(client, bursar, added["temp_password"]).json()["token"])
    reset = av.post(f"/api/platform/schools/{sid}/staff/{added['membership_id']}/reset-password")
    assert reset["temp_password"] != added["temp_password"]
    old.get("/api/auth/me", expect=401)
    assert _sign_in(client, bursar, added["temp_password"]).status_code == 401
    assert _sign_in(client, bursar, reset["temp_password"]).status_code == 200

    # switch the bursar off and on; the only director cannot be switched off
    av.post(f"/api/platform/schools/{sid}/staff/{added['membership_id']}/active", {"active": False})
    director = next(s for s in av.get(f"/api/platform/schools/{sid}")["staff"] if s["role"] == "director")
    av.post(f"/api/platform/schools/{sid}/staff/{director['membership_id']}/active", {"active": False}, expect=409)
    av.post(f"/api/platform/schools/{sid}/staff/{added['membership_id']}/active", {"active": True})

    acts = {a["action"] for a in av.get("/api/platform/activity") if a["school_id"] == sid}
    assert {"platform.school_opened", "platform.admin_added", "platform.password_reset",
            "platform.staff_deactivated", "platform.staff_activated"} <= acts
    assert any(t["phone"] for t in av.get("/api/platform/team"))


def test_an_existing_account_keeps_its_own_password(client, school):
    av = _admin_session(client)
    made = av.post("/api/platform/schools", {"school_name": f"Second School {school.phone}", "head_name": "Dir Ector",
                                             "head_phone": school.phone})
    assert made["temp_password"] is None and made["own_password"] is True
    assert _sign_in(client, school.phone, "password123").status_code == 200


def test_only_avinaya_admins_reach_the_panel(client, school):
    av = _admin_session(client)
    agent = av.post("/api/platform/agents", {"full_name": "Field Agent", "phone": unique_phone(),
                                             "password": "password123", "commission_pct": 10})
    ag = as_token(client, client.post("/api/platform/login", json={"identifier": agent["phone"],
                                                                   "password": "password123"}).json()["token"])
    body = {"school_name": "Sneaky School", "head_name": "X Y", "head_phone": unique_phone()}
    for s in (ag, school):  # an agent, and a school's own director
        s.post("/api/platform/schools", body, expect=403)
        s.get("/api/platform/activity", expect=403)
    # an Avinaya account is never reset from the panel, even if it also works at a school
    admin_phone = _admin(client)
    sid = av.post("/api/platform/schools", {"school_name": f"Mixed {admin_phone}", "head_name": "Avi Naya",
                                            "head_phone": admin_phone})["id"]
    mid = av.get(f"/api/platform/schools/{sid}")["staff"][0]["membership_id"]
    av.post(f"/api/platform/schools/{sid}/staff/{mid}/reset-password", expect=403)
    av.get("/api/platform/schools/999999999", expect=404)


def test_go_live_test_commands_explain_what_is_missing(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "mpesa_env", "simulate")
    out = io.StringIO()
    with redirect_stdout(out):
        assert manage.test_mpesa(None) == 1
        monkeypatch.setattr(s, "sms_provider", "console")
        assert manage.test_sms("0700000001") == 1
    assert "sandbox or production" in out.getvalue() and "ELIMU_AT_API_KEY" in out.getvalue()


def test_health_reports_wal_archiving(client):
    from app.services import system
    with SessionLocal() as db:
        a = system.archiving(db)
    assert a["state"] in ("off", "ok")  # the test database does not archive; a server set up by compose does
    r = client.get("/api/health/all").json()
    assert r["archiving"] == a["state"]
