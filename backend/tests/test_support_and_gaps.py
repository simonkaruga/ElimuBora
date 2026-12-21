"""Support sessions, credit refunds, one trial per person, a school's own payout keys, virus scanning, and
WhatsApp templates outside the 24-hour window."""
import socket
import struct
import threading
from datetime import timedelta

from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import AssistantSession, SupportSession, Tenant
from app.security import seal, unseal
from app.services import messaging, payouts
from app.util import now

from tests.conftest import School, unique_phone
from tests.test_control import _admin, _login, as_token


def _admin_session(client) -> School:
    return as_token(client, _login(client, _admin(client)).json()["token"])  # debug: no two-step needed


def _tenant_id(s: School) -> int:
    return s.get("/api/auth/me")["active"]["tenant_id"]


def test_support_session_is_read_only_logged_and_the_school_can_end_it(client):
    school, admin = School(client), _admin_session(client)
    tid = _tenant_id(school)
    school.post("/api/learners", {"admission_no": "S1", "first_name": "Amani", "last_name": "Otieno",
                                  "grade_id": school.grade()["id"]})
    r = admin.post(f"/api/platform/schools/{tid}/support", {"reason": "Bursar cannot find receipts", "minutes": 15})
    sup = as_token(client, r["token"])
    me = sup.get("/api/auth/me")
    assert me["support"]["reason"] == "Bursar cannot find receipts" and me["active"]["tenant_id"] == tid
    assert me["memberships"] == [me["active"]]  # no way into the admin's own schools from here
    assert any(x["admission_no"] == "S1" for x in sup.get("/api/learners")["items"])
    # it can look but not change, and never download the whole school or read its own log
    assert "look but not change" in sup.post("/api/learners", {"admission_no": "S2", "first_name": "X",
                                                               "last_name": "Y", "grade_id": 1}, expect=403)["detail"]
    sup.get("/api/export/all.zip", expect=403)
    sup.get("/api/setup/support", expect=403)
    sup.get("/api/setup/payout-keys", expect=403)
    # the school sees who, why and which pages, and the start is in its activity log
    log = school.get("/api/setup/support")
    assert log["allowed"] is True
    row = log["sessions"][0]
    assert row["live"] and row["by"] == "Avinaya Admin" and "/api/learners" in row["pages"]
    assert any(a["action"] == "platform.support_started" for a in school.get("/api/audit"))
    # the school ends it: the token stops working at once
    school.post(f"/api/setup/support/{row['id']}/end")
    sup.get("/api/auth/me", expect=401)
    assert school.get("/api/setup/support")["sessions"][0]["ended_by"] == "school"


def test_school_can_switch_support_access_off(client):
    school, admin = School(client), _admin_session(client)
    tid = _tenant_id(school)
    sup = as_token(client, admin.post(f"/api/platform/schools/{tid}/support", {"reason": "Check fees page"})["token"])
    sup.get("/api/auth/me")
    school.put("/api/setup/support-access", {"allowed": False})
    sup.get("/api/auth/me", expect=401)  # the open session ended with it
    assert "switched off" in admin.post(f"/api/platform/schools/{tid}/support", {"reason": "Again please"},
                                        expect=403)["detail"]
    assert admin.get(f"/api/platform/schools/{tid}")["support_allowed"] is False
    school.put("/api/setup/support-access", {"allowed": True})
    admin.post(f"/api/platform/schools/{tid}/support", {"reason": "Again please"})


def test_support_session_ends_on_time_and_with_the_admin_account(client):
    school, admin = School(client), _admin_session(client)
    tid = _tenant_id(school)
    r = admin.post(f"/api/platform/schools/{tid}/support", {"reason": "Timetable question"})
    sup = as_token(client, r["token"])
    sup.get("/api/auth/me")
    with SessionLocal() as db:  # time runs out
        db.get(SupportSession, r["id"]).ends_at = now() - timedelta(seconds=1)
        db.commit()
    sup.get("/api/auth/me", expect=401)
    # a school token cannot open support sessions, and an agent cannot either
    school.post(f"/api/platform/schools/{tid}/support", {"reason": "Sneaky"}, expect=403)
    # Avinaya can end its own session
    r2 = admin.post(f"/api/platform/schools/{tid}/support", {"reason": "Second look"})
    admin.post(f"/api/platform/support/{r2['id']}/end")
    as_token(client, r2["token"]).get("/api/auth/me", expect=401)


def test_refund_takes_from_credit_and_is_logged(client):
    school, admin = School(client), _admin_session(client)
    tid = _tenant_id(school)
    admin.post("/api/platform/payments", {"tenant_id": tid, "amount_cents": 500000, "method": "manual",
                                          "reference": f"BANK{unique_phone()}"})
    credit = admin.get(f"/api/platform/schools/{tid}")["credit_cents"]
    assert credit >= 500000
    admin.post(f"/api/platform/schools/{tid}/refund", {"amount_cents": credit + 1, "reference": "REFX1"}, expect=409)
    ref = f"RF{unique_phone()}"
    out = admin.post(f"/api/platform/schools/{tid}/refund", {"amount_cents": 200000, "reference": ref,
                                                             "note": "Closed a stream"})
    assert out["credit_cents"] == credit - 200000
    assert admin.get(f"/api/platform/schools/{tid}")["credit_cents"] == credit - 200000
    admin.post(f"/api/platform/schools/{tid}/refund", {"amount_cents": 100, "reference": ref}, expect=409)
    assert any(a["action"] == "platform.credit_refunded"
               for a in admin.get(f"/api/platform/schools/{tid}")["activity"])


def test_one_free_trial_per_phone(client):
    first = School(client)
    assert first.get("/api/auth/me")["billing"]["status"] == "trial"
    r = client.post("/api/auth/signup", json={"school_name": f"Second {first.phone}", "full_name": "Dir Ector",
                                              "phone": first.phone, "password": "password123"})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        t = db.scalar(select(Tenant).where(Tenant.name == f"Second {first.phone}"))
        assert t.trial_ends_on is None


def test_sealed_values_open_only_with_the_same_key():
    sealed = seal("initiator-password-blob")
    assert sealed.startswith("v1.") and "initiator" not in sealed and seal("x") != seal("x")
    assert unseal(sealed) == "initiator-password-blob"
    tampered = sealed[:-6] + ("A" if sealed[-6] != "A" else "B") + sealed[-5:]
    assert unseal(tampered) is None and unseal("nonsense") is None


def test_school_payout_keys_are_used_and_never_shown(client):
    school = School(client)
    tid = _tenant_id(school)
    assert school.get("/api/setup/payout-keys") == {"set": False, "shortcode": None, "initiator": None,
                                                    "updated_at": None}
    out = school.put("/api/setup/payout-keys", {"consumer_key": "ck-1234567890", "consumer_secret": "cs-SECRET-123456",
                                                "shortcode": "600123", "initiator": "apiop",
                                                "security_credential": "CRED" * 10})
    assert out["set"] and out["shortcode"] == "600123"
    assert "SECRET" not in str(school.get("/api/setup/payout-keys"))
    with SessionLocal() as db:
        keys = payouts.keys_for(db, tid)
        assert keys.own and keys.shortcode == "600123" and keys.auth == ("ck-1234567890", "cs-SECRET-123456")
        assert keys.credential == "CRED" * 10
    assert any(a["action"] == "school.payout_keys_set" for a in school.get("/api/audit"))
    school.c.delete("/api/setup/payout-keys", headers=school.h)
    with SessionLocal() as db:
        assert payouts.keys_for(db, tid) is None or not payouts.keys_for(db, tid).own


def test_payout_keys_need_two_step_sign_in_outside_debug(client, monkeypatch):
    school = School(client)
    monkeypatch.setattr(get_settings(), "debug", False)
    r = client.put("/api/setup/payout-keys", headers=school.h,
                   json={"consumer_key": "ck-1234567890", "consumer_secret": "cs-1234567890", "shortcode": "600123",
                         "initiator": "apiop", "security_credential": "C" * 30})
    assert r.status_code == 403 and "two-step" in r.json()["detail"]


class FakeClamd:
    """Answers INSTREAM like clamd: FOUND when the file holds the EICAR test text."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                buf = b""
                while not buf.startswith(b"zINSTREAM\0") or not self._done(buf[10:]):
                    got = conn.recv(65536)
                    if not got:
                        break
                    buf += got
                data = self._payload(buf[10:])
                conn.sendall(b"stream: Eicar-Test-Signature FOUND\0" if b"EICAR-STANDARD" in data else b"stream: OK\0")

    @staticmethod
    def _chunks(raw):
        i = 0
        while i + 4 <= len(raw):
            (n,) = struct.unpack(">I", raw[i:i + 4])
            yield n, raw[i + 4:i + 4 + n]
            i += 4 + n

    def _done(self, raw):
        return any(n == 0 for n, _ in self._chunks(raw))

    def _payload(self, raw):
        return b"".join(part for n, part in self._chunks(raw) if n)

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


def test_uploads_are_scanned_for_viruses(client, monkeypatch):
    from app.services import antivirus
    clamd = FakeClamd()
    s = get_settings()
    monkeypatch.setattr(s, "clamav_host", "127.0.0.1")
    monkeypatch.setattr(s, "clamav_port", clamd.port)
    try:
        assert antivirus.scan(b"hello" * 50000) is None  # several chunks
        assert antivirus.scan(b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*") \
            == "Eicar-Test-Signature"
    finally:
        clamd.close()
    # scanner down and required: uploads wait rather than slip in unscanned
    from fastapi import HTTPException
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    monkeypatch.setattr(s, "clamav_port", free.getsockname()[1])  # bound, never listening: refused
    free.close()
    try:
        antivirus.check("notes.txt", b"hello")
        raise AssertionError("expected a refusal")
    except HTTPException as e:
        assert e.status_code == 503
    monkeypatch.setattr(s, "clamav_required", False)
    antivirus.check("notes.txt", b"hello")  # allowed through, with a warning in the log


def test_whatsapp_uses_templates_outside_the_window(client, monkeypatch):
    s = get_settings()
    phone = "254" + unique_phone()[1:]
    with SessionLocal() as db:
        assert messaging.whatsapp_route(db, phone, "otp") is None
        assert messaging.whatsapp_route(db, phone, "reminder") is None
        monkeypatch.setattr(s, "whatsapp_otp_template", "eb_code")
        monkeypatch.setattr(s, "whatsapp_notice_template", "eb_notice")
        assert messaging.whatsapp_route(db, phone, "otp") == "template"
        assert messaging.whatsapp_route(db, phone, "reminder") == "template"
        db.add(AssistantSession(phone=phone, state={}, last_inbound_at=now() - timedelta(hours=2)))
        db.commit()
        assert messaging.whatsapp_route(db, phone, "reminder") == "text"
    otp = messaging.whatsapp_payload(phone, "Your code is 123456", "eb_code", "123456")
    assert otp["type"] == "template" and otp["template"]["name"] == "eb_code"
    assert otp["template"]["components"][1]["parameters"][0]["text"] == "123456"
    note = messaging.whatsapp_payload(phone, "Fees due\n\nFriday   please", "eb_notice")
    assert note["template"]["components"][0]["parameters"][0]["text"] == "Fees due Friday please"
    assert messaging.whatsapp_payload(phone, "hi")["text"] == {"body": "hi"}
