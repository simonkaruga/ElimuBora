"""Phase 9: signing out everywhere, file space, the error log, the worker's chores, safe configuration."""
import threading
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app import main, manage, migrate, worker
from app.config import Settings, get_settings, problems
from app.db import SessionLocal, engine
from app.models import AuditLog, BackupRun, ErrorEvent, OtpCode, SystemStatus, Tenant, User
from app.services import errors, system
from app.util import now
from tests.conftest import School, unique_phone
from tests.test_phase4 import _platform_user
from tests.test_phase5 import as_token
from tests.test_phase7 import staff, up


def login(client, who: School, password="password123") -> School:
    r = client.post("/api/auth/login", json={"identifier": who.phone, "password": password})
    assert r.status_code == 200, r.text
    return as_token(client, r.json()["token"])


def alive(s: School) -> bool:
    code = s.c.get("/api/auth/me", headers=s.h).status_code
    assert code in (200, 401)
    return code == 200


# ------------------------------------------------------------------ signing out everywhere

def test_sign_out_everywhere_keeps_only_the_device_that_asked(school, client):
    phone, laptop = login(client, school), login(client, school)
    mine = as_token(client, laptop.post("/api/auth/sign-out-everywhere")["token"])
    assert alive(mine)
    assert not alive(phone) and not alive(laptop) and not alive(school)
    assert alive(login(client, school))


def test_a_new_password_ends_other_sessions(school, client):
    other = login(client, school)
    r = school.post("/api/auth/password/change", {"current_password": "password123", "new_password": "brand-new-9"})
    assert alive(as_token(client, r["token"])) and not alive(other) and not alive(school)
    session = login(client, school, "brand-new-9")
    code = client.post("/api/auth/password/reset/request", json={"phone": school.phone}).json()["debug_code"]
    r = client.post("/api/auth/password/reset", json={"phone": school.phone, "code": code, "new_password": "another-one-9"})
    assert r.status_code == 200 and not alive(session)


def test_an_admin_signs_out_a_colleague_but_not_another_schools(school, client):
    _, teacher, _ = staff(school, client, "Lost Phone")
    other = School(client)
    mid = next(s["membership_id"] for s in school.get("/api/setup/staff") if s["full_name"] == "Lost Phone")
    assert client.post(f"/api/setup/staff/{mid}/sign-out", headers=other.h).status_code == 404
    assert client.post(f"/api/setup/staff/{mid}/sign-out", headers=teacher.h).status_code == 403
    assert alive(teacher)
    school.post(f"/api/setup/staff/{mid}/sign-out")
    assert not alive(teacher) and alive(school)


def test_a_new_pin_signs_the_learner_out(school, client):
    l = school.learner("PIN9")
    acc = school.post("/api/lms/learner-accounts", {"learner_ids": [l["id"]]})
    r = client.post("/api/auth/learner-login", json={"school_code": acc["school_code"], "admission_no": "PIN9",
                                                     "pin": acc["accounts"][0]["pin"]})
    kid = as_token(client, r.json()["token"])
    assert alive(kid)
    school.post("/api/lms/learner-accounts", {"learner_ids": [l["id"]]})
    assert not alive(kid)


def test_partner_portal_sessions_end_too_and_guessing_is_slowed(client):
    admin = _platform_user(client, "admin")
    assert client.get("/api/platform/me", headers=admin.h).status_code == 200
    with SessionLocal() as db:
        uid = client.get("/api/platform/me", headers=admin.h).json()["user_id"]
        u = db.get(User, uid)
        phone, u.session_version = u.phone, u.session_version + 1
        db.commit()
    assert client.get("/api/platform/me", headers=admin.h).status_code == 401
    for _ in range(10):
        assert client.post("/api/platform/login", json={"identifier": phone, "password": "guess"}).status_code == 401
    assert client.post("/api/platform/login", json={"identifier": phone, "password": "password123"}).status_code == 429


# ------------------------------------------------------------------ file space

PDF = b"%PDF-1.4 " + b"x" * (600 * 1024)


def homework(school) -> int:
    g = school.grade("Grade 7")
    subj = school.get("/api/setup/subjects")[0]
    return school.post("/api/lms/assignments", {"grade_id": g["id"], "subject_id": subj["id"], "title": "Essay",
                                                "due_on": str(date.today())})["id"]


def test_file_space_is_limited_per_school(school, client):
    admin = _platform_user(client, "admin")
    tid = school.get("/api/auth/me")["active"]["tenant_id"]
    with SessionLocal() as db:  # the trial counts as Complete
        assert school.get("/api/lms/storage")["limit_bytes"] == get_settings().storage_mb_complete * 1024 ** 2
        assert db.get(Tenant, tid).storage_limit_mb is None
    r = client.patch(f"/api/platform/schools/{tid}", headers=admin.h, json={"storage_limit_mb": 1})
    assert r.status_code == 200
    a = homework(school)
    up(school, f"/api/lms/assignments/{a}/files", ("one.pdf", PDF))
    r = up(school, f"/api/lms/assignments/{a}/files", ("two.pdf", PDF), expect=413)
    assert "file space is full" in r["detail"]
    s = school.get("/api/lms/storage")
    assert s["used_bytes"] == len(PDF) and s["by_kind"]["homework"]["files"] == 1 and s["largest"][0]["name"] == "one.pdf"
    row = next(x for x in client.get("/api/platform/system", headers=admin.h).json()["storage"] if x["id"] == tid)
    assert row["custom"] and row["pct"] == round(100 * len(PDF) / 1024 ** 2)
    client.patch(f"/api/platform/schools/{tid}", headers=admin.h, json={"storage_limit_mb": None})
    up(school, f"/api/lms/assignments/{a}/files", ("two.pdf", PDF))


def test_two_uploads_at_once_cannot_both_take_the_last_space(school, client):
    with SessionLocal() as db:
        db.get(Tenant, school.get("/api/auth/me")["active"]["tenant_id"]).storage_limit_mb = 1
        db.commit()
    ids = [homework(school), homework(school)]
    codes = []

    def go(a):
        r = TestClient(main.app).post(f"/api/lms/assignments/{a}/files", headers=school.h,
                                      files=[("files", ("a.pdf", PDF, "application/pdf"))])
        codes.append(r.status_code)
    ts = [threading.Thread(target=go, args=(a,)) for a in ids]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes) == [200, 413]


def test_clearing_old_handed_in_work_keeps_marks(school, client):
    l = school.learner("CLR1")
    acc = school.post("/api/lms/learner-accounts", {"learner_ids": [l["id"]]})
    r = client.post("/api/auth/learner-login", json={"school_code": acc["school_code"], "admission_no": "CLR1",
                                                     "pin": acc["accounts"][0]["pin"]})
    kid = as_token(client, r.json()["token"])
    a = homework(school)
    up(school, f"/api/lms/assignments/{a}/files", ("sheet.pdf", PDF))
    up(kid, f"/api/lms/my/assignments/{a}/files", ("mine.pdf", PDF))
    kid.post(f"/api/lms/my/assignments/{a}/submit", {"answer": "see file"})
    with SessionLocal() as db:
        db.execute(text("UPDATE assignments SET due_on = :d WHERE id = :a"), {"d": date.today() - timedelta(days=90), "a": a})
        db.commit()
    soon = str(date.today() - timedelta(days=5))
    before = str(date.today() - timedelta(days=60))
    _, teacher, _ = staff(school, client, "Tidy Teacher")
    assert client.post("/api/lms/storage/clear", headers=teacher.h, json={"before": before}).status_code == 403
    assert client.post("/api/lms/storage/clear", headers=school.h, json={"before": soon}).status_code == 422
    assert School(client).post("/api/lms/storage/clear", {"before": before})["files"] == 0  # another school's stays
    # handed in late (today) and not marked yet: not old work, whatever the homework's date
    assert school.get(f"/api/lms/storage?before={before}")["old"]["files"] == 0
    with SessionLocal() as db:
        db.execute(text("UPDATE lms_files SET created_at = now() - interval '90 days' WHERE tenant_id = :t"), {"t": school.get("/api/auth/me")["school"]["id"]})
        db.commit()
    assert school.get(f"/api/lms/storage?before={before}")["old"]["files"] == 0  # old, but still waiting for a mark
    with SessionLocal() as db:
        db.execute(text("UPDATE submissions SET score = 7 WHERE assignment_id = :a"), {"a": a})
        db.commit()
    assert school.get(f"/api/lms/storage?before={before}")["old"] == {"before": before, "files": 1, "bytes": len(PDF)}
    assert school.post("/api/lms/storage/clear", {"before": before}) == {"files": 1, "bytes": len(PDF)}
    d = school.get(f"/api/lms/assignments/{a}")
    assert "see file" in str(d) and "sheet.pdf" in str(d) and "mine.pdf" not in str(d)


# ------------------------------------------------------------------ the error log

@pytest.fixture
def clean_errors():
    with SessionLocal() as db:
        db.execute(text("DELETE FROM error_events"))
        db.execute(text("DELETE FROM system_status"))
        db.execute(text("UPDATE users SET is_active = is_active"))
        db.commit()


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(errors, "notify", lambda t: out.append(t) or True)
    return out


def test_an_unexpected_error_is_kept_without_personal_data(school, clean_errors, monkeypatch, sent):
    from app.routers import learners
    c = TestClient(main.app, raise_server_exceptions=False)
    l = school.learner("ERR1", first="Wanjiru")

    def boom(*_a, **_k):
        raise ValueError("bad value 'Wanjiru Otieno' for 0711222333 and jane@example.com")
    monkeypatch.setattr(learners.balances, "position", boom)
    for _ in range(3):
        r = c.get(f"/api/learners/{l['id']}?note=secret", headers=school.h)
    assert r.status_code == 500 and r.json()["code"] in r.json()["detail"]
    with SessionLocal() as db:
        e = db.scalars(select(ErrorEvent)).one()
        assert (e.count, e.kind, e.place) == (3, "ValueError", "GET /api/learners/{learner_id}")
        assert e.school_id and e.fingerprint[:8].upper() == r.json()["code"]
        for secret in ("Wanjiru", "0711222333", "jane@", "note=secret"):
            assert secret not in f"{e.message} {e.place}"
        assert "learners.py" in e.trace
    # one alert for the three, none for later repeats, and one more when it comes back after being fixed
    assert errors.send_alerts() == 1 and len(sent) == 1 and "ValueError" in sent[0]
    c.get(f"/api/learners/{l['id']}", headers=school.h)
    assert errors.send_alerts() == 0
    admin = _platform_user(school.c, "admin")
    row = admin.get("/api/platform/errors")[0]
    assert row["count"] == 4 and row["school"].startswith("Test School")
    admin.post(f"/api/platform/errors/{row['id']}/resolve")
    assert admin.get("/api/platform/errors") == [] and errors.send_alerts() == 0
    c.get(f"/api/learners/{l['id']}", headers=school.h)
    assert errors.send_alerts() == 1
    assert school.c.get("/api/platform/errors", headers=school.h).status_code == 403


def test_masking():
    assert errors.mask('duplicate key value violates unique constraint "users_phone_key"\nDETAIL:  Key (phone)=(0711)') \
        == 'duplicate key value violates unique constraint "users_phone_key"'
    assert errors.mask("Key (full_name)=(Jane Doe) exists") == "Key (full_name)=(…) exists"
    assert errors.mask("could not convert string to float: 'Jane Wanjiru'") == "could not convert string to float: '…'"
    assert errors.mask("call +254711222333 or a.b@c.co.ke") == "call # or (email)"
    assert errors.mask_path("/learners/123/pay?phone=0711#x") == "/learners/#/pay"


def test_browser_errors_need_a_session_and_are_capped(school, client, clean_errors, monkeypatch):
    body = {"kind": "TypeError", "message": "x is undefined", "page": "/learners/44?q=Jane",
            "stack": "TypeError: Jane Doe 0711222333\n    at Fees (https://app.example/assets/index-abc.js?v=1:10:5)"}
    assert client.post("/api/errors/browser", json=body).status_code == 401
    assert school.post("/api/errors/browser", body)["code"]
    with SessionLocal() as db:
        e = db.scalars(select(ErrorEvent)).one()
        assert (e.source, e.place, e.trace) == ("browser", "/learners/#", "at Fees (/assets/index-abc.js:10:5)")
    monkeypatch.setattr(errors, "BROWSER_PER_HOUR", 1)
    assert school.post("/api/errors/browser", {**body, "kind": "RangeError"})["code"] is None  # new kinds are capped
    assert school.post("/api/errors/browser", body)["code"]  # known ones still count


# ------------------------------------------------------------------ worker, backups, health

def test_worker_beats_and_stops_when_told(clean_errors, monkeypatch):
    ran = []
    monkeypatch.setattr(worker, "sweep", lambda: ran.append(1) or (_ for _ in ()).throw(RuntimeError("not yet")))
    stop = threading.Event()
    t = threading.Thread(target=worker.loop, args=(stop,))
    t.start()
    for _ in range(50):
        time.sleep(0.1)
        with SessionLocal() as db:
            if db.get(SystemStatus, "worker") and db.scalar(select(ErrorEvent).where(ErrorEvent.source == "worker")):
                break
    stop.set()
    t.join(10)
    assert not t.is_alive() and ran  # a failing chore is recorded and does not stop the loop
    with SessionLocal() as db:
        assert system.worker(db)["state"] == "ok"
        assert db.scalar(select(ErrorEvent).where(ErrorEvent.source == "worker")).place == "billing sweep"


def test_late_backups_raise_one_alert_a_day(client, clean_errors, monkeypatch, sent):
    monkeypatch.setattr(get_settings(), "expect_backups", True)
    owner = migrate.create_engine(migrate._url())

    def backup(sql, **kw):
        with owner.begin() as c:
            c.execute(text(sql), kw)
    backup("DELETE FROM backup_runs")
    with SessionLocal() as db:
        system.watch(db)  # a new installation has a day to make its first one
        system.watch(db)
        assert sent == []
        db.get(SystemStatus, "watch_started").at = now() - timedelta(days=2)
        db.commit()
        system.watch(db)
        system.watch(db)
        assert len(sent) == 1 and "never been a good one" in sent[0]
        assert client.get("/api/health/all").status_code == 503
        backup("INSERT INTO backup_runs (status, finished_at, verified) VALUES ('ok', now(), true)")
        system.put(db, "worker")
        db.commit()
        system.watch(db)
        assert client.get("/api/health/all").json() == {"ok": True, "worker": "ok", "backups": "ok", "archiving": "off"}
        backup("INSERT INTO backup_runs (status, finished_at, error) VALUES ('failed', now(), 'disk full')")
        system.watch(db)
        assert len(sent) == 2 and db.scalar(select(BackupRun.error).where(BackupRun.status == "failed")) == "disk full"
    owner.dispose()


def test_tidy_drops_old_codes_only(clean_errors):
    with SessionLocal() as db:
        db.add_all([OtpCode(phone="T-old", code_hash="x", expires_at=now(), created_at=now() - timedelta(days=40)),
                    OtpCode(phone="T-new", code_hash="x", expires_at=now())])
        db.commit()
        system.tidy(db)
        assert db.scalars(select(OtpCode.phone).where(OtpCode.phone.like("T-%"))).all() == ["T-new"]


def test_health_says_when_the_database_is_gone(client, monkeypatch):
    assert client.get("/api/health").json()["ok"] is True

    class Gone:
        def connect(self):
            raise OSError
    monkeypatch.setattr(main, "engine", Gone())
    assert client.get("/api/health").status_code == 503


# ------------------------------------------------------------------ configuration and the database role

def test_unsafe_settings_are_refused():
    good = dict(secret_key="k" * 40, debug=False, inbound_sms_token="r" * 20, _env_file=None)
    assert problems(Settings(**good), "enforced")[0] == []
    assert len(problems(Settings(**{**good, "secret_key": "short"}), "bypassed")[0]) == 2
    live = Settings(**{**good, "inbound_sms_token": "dev-inbound-sms"}, mpesa_env="production", sms_provider="africastalking", whatsapp_token="t",
                    mpesa_callback_token="dev-callback-token", whatsapp_app_secret="")
    assert len(problems(live)[0]) == 3


def test_create_admin_command(client, monkeypatch, capsys):
    import io
    phone = unique_phone()
    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    assert manage.create_admin(phone, "First Admin") == 1
    monkeypatch.setattr("sys.stdin", io.StringIO("a-long-password-1\n"))
    assert manage.create_admin(phone, "First Admin") == 0
    r = client.post("/api/platform/login", json={"identifier": phone, "password": "a-long-password-1"})
    assert r.json()["me"]["role"] == "admin"


def test_the_apps_own_role_cannot_rewrite_history(school):
    """Only where the API runs as its own role (CI and Docker); a developer's database has one role for all."""
    role = get_settings().db_app_role
    if not role:
        pytest.skip("ELIMU_DB_APP_ROLE is not set")
    with SessionLocal() as db:
        assert db.scalar(text("SELECT current_user")) == role
        assert db.scalar(select(AuditLog.id).limit(1))
    for sql in ("UPDATE audit_logs SET action = 'x'", "DELETE FROM audit_logs", "DELETE FROM backup_runs",
                "UPDATE alembic_version SET version_num = '0001'", "ALTER TABLE learners DISABLE ROW LEVEL SECURITY",
                "DROP TABLE learners"):
        with engine.connect() as c, pytest.raises(Exception, match="permission denied|must be owner"):
            c.execute(text(sql))
