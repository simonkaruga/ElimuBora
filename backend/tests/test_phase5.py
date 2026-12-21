from datetime import timedelta

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import func, select, text
from sqlalchemy.exc import ProgrammingError

from app.config import get_settings
from app.db import Base, SessionLocal, engine, set_tenant
from app.models import Job, Learner, Membership, User, UserMfa
from app.security import make_token, totp_now
from app.services import jobs
from tests.conftest import School, confirm_phone, unique_phone


def as_token(client, token) -> School:
    s = object.__new__(School)
    s.c, s.token, s.h = client, token, {"Authorization": f"Bearer {token}"}
    return s


# ------------------------------------------------------------------ migrations and row-level security

def test_migrations_match_the_models():
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_row_level_security_hides_other_schools(client):
    a, b = School(client), School(client)
    a.learner("RLS1")
    b.learner("RLS2")
    tid_a = a.get("/api/auth/me")["active"]["tenant_id"]
    tid_b = b.get("/api/auth/me")["active"]["tenant_id"]
    with SessionLocal() as db:
        everyone = db.scalar(select(func.count(Learner.id)))
        set_tenant(db, tid_a)
        # no tenant filter in the query: the database itself keeps school B out
        mine = db.scalars(select(Learner)).all()
        assert {l.tenant_id for l in mine} == {tid_a} and len(mine) < everyone
        assert db.get(Learner, db.scalar(select(Learner.id).limit(1))) is not None
        db.rollback()
    with SessionLocal() as db:
        set_tenant(db, tid_a)
        db.scalar(select(Learner.id).limit(1))  # opens the transaction under school A
        with pytest.raises(ProgrammingError):  # writing a row into school B is refused
            db.execute(text("INSERT INTO branches (tenant_id, name) VALUES (:t, 'sneaky')"), {"t": tid_b})
            db.flush()


def test_requests_are_scoped_in_the_database(school, client):
    school.learner("SC1")
    seen = []

    from app import deps
    original = deps.set_tenant

    def spy(db, tid):
        original(db, tid)
        seen.append(db.execute(text("SELECT current_setting('app.tenant_id', true)")).scalar())

    deps.set_tenant = spy
    try:
        school.get("/api/learners")
    finally:
        deps.set_tenant = original
    assert seen and seen[0] == str(school.get("/api/auth/me")["active"]["tenant_id"])


# ------------------------------------------------------------------ how someone signed in decides what they may open

def test_sms_code_never_opens_a_staff_role(school, client):
    # the director's phone is also a parent's phone at the same school
    school.learner("AMR1", guardian_phone=school.phone)
    code = client.post("/api/auth/otp/request", json={"phone": school.phone}).json()["debug_code"]
    s = client.post("/api/auth/otp/verify", json={"phone": school.phone, "code": code}).json()
    assert [m["role"] for m in s["memberships"]] == ["parent"]
    parent = as_token(client, s["token"])
    assert client.get("/api/finance/invoices", headers=parent.h).status_code == 403
    director_mid = school.get("/api/auth/me")["active"]["membership_id"]
    assert client.post(f"/api/auth/use/{director_mid}", headers=parent.h).status_code == 403
    # a token from before this rule (no amr) is treated like an SMS session
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.phone == "254" + school.phone[1:]))
        old = make_token(u, director_mid, timedelta(hours=1))
    assert client.get("/api/learners", headers={"Authorization": f"Bearer {old}"}).status_code == 403
    # a password chosen before the phone was proved opens this school's staff roles only
    assert {m["role"] for m in school.get("/api/auth/me")["memberships"]} == {"director"}
    confirm_phone(school)
    # then a password session may switch to the parent role and back
    pm = next(m for m in school.get("/api/auth/me")["memberships"] if m["role"] == "parent")
    assert school.post(f"/api/auth/use/{pm['membership_id']}")["active"]["role"] == "parent"


def _enable_mfa(school: School) -> tuple[str, list[str]]:
    confirm_phone(school)
    setup = school.post("/api/auth/mfa/setup", {"password": "password123"})
    r = school.post("/api/auth/mfa/enable", {"code": totp_now(setup["secret"])})
    school.token, school.h = r["token"], {"Authorization": f"Bearer {r['token']}"}
    return setup["secret"], r["recovery_codes"]


def _login(client, phone, password="password123"):
    return client.post("/api/auth/login", json={"identifier": phone, "password": password})


def test_two_step_sign_in(school, client):
    school.post("/api/auth/mfa/setup", {"password": "wrong-password"}, expect=400)
    school.post("/api/auth/mfa/setup", {"password": "password123"}, expect=409)  # phone not confirmed yet
    old_token = school.token
    secret, recovery = _enable_mfa(school)
    assert len(recovery) == 10
    # the password-only session from before no longer opens the school
    assert client.get("/api/learners", headers={"Authorization": f"Bearer {old_token}"}).status_code == 403
    r = _login(client, school.phone).json()
    assert r["mfa_required"] and "token" not in r
    # the half-way token cannot be used for anything else
    assert client.post("/api/auth/use/1", headers={"Authorization": f"Bearer {r['mfa_token']}"}).status_code == 401
    assert client.post("/api/auth/mfa/verify", json={"mfa_token": r["mfa_token"], "code": "000000"}).status_code == 401
    with SessionLocal() as db:  # the code was used to enable; wait for the next one
        mfa = db.scalar(select(UserMfa).where(UserMfa.secret == secret))
        mfa.last_step -= 5
        db.commit()
    ok = client.post("/api/auth/mfa/verify", json={"mfa_token": r["mfa_token"], "code": totp_now(secret)})
    assert ok.status_code == 200 and ok.json()["token"]
    again = client.post("/api/auth/mfa/verify", json={"mfa_token": _login(client, school.phone).json()["mfa_token"],
                                                      "code": totp_now(secret)})
    assert again.status_code == 401  # the same code cannot be replayed
    rc = client.post("/api/auth/mfa/verify", json={"mfa_token": _login(client, school.phone).json()["mfa_token"],
                                                   "code": recovery[0].upper()})
    assert rc.status_code == 200  # a recovery code works once, case-insensitive
    rc2 = client.post("/api/auth/mfa/verify", json={"mfa_token": _login(client, school.phone).json()["mfa_token"],
                                                    "code": recovery[0]})
    assert rc2.status_code == 401
    me = as_token(client, ok.json()["token"])
    assert me.get("/api/auth/security")["recovery_codes_left"] == 9


def test_school_can_require_two_step_for_finance_roles(school, client):
    school.post("/api/auth/school-security", {"require_mfa": True}, expect=409)  # director first
    _enable_mfa(school)
    school.post("/api/auth/school-security", {"require_mfa": True})
    phone = unique_phone()
    school.post("/api/setup/staff", {"full_name": "Bea Bursar", "phone": phone, "role": "bursar",
                                     "password": "password123"})
    t_phone = unique_phone()
    school.post("/api/setup/staff", {"full_name": "Tom Teacher", "phone": t_phone, "role": "teacher",
                                     "password": "password123"})
    bursar = as_token(client, _login(client, phone).json()["token"])
    r = client.get("/api/finance/invoices", headers=bursar.h)
    assert r.status_code == 403 and "two-step" in r.json()["detail"]
    assert bursar.get("/api/auth/security")["required_for_me"] is True  # account pages still work
    teacher = as_token(client, _login(client, t_phone).json()["token"])
    assert client.get("/api/learners", headers=teacher.h).status_code == 200  # not a finance role
    _enable_mfa(bursar)
    assert client.get("/api/finance/invoices", headers=bursar.h).status_code == 200
    r = client.post("/api/auth/mfa/disable", headers=bursar.h, json={"password": "password123", "code": "123456"})
    assert r.status_code == 409  # the school rule keeps it on


def test_password_reset_and_change(school, client):
    r = school.c.post("/api/auth/password/reset/request", json={"phone": school.phone}).json()
    nobody = client.post("/api/auth/password/reset/request", json={"phone": "0799000111"}).json()
    assert nobody.keys() == {"sent", "expires_in"}  # same answer: does not reveal who has an account
    bad = client.post("/api/auth/password/reset", json={"phone": school.phone, "code": "000000",
                                                         "new_password": "newpassword1"})
    assert bad.status_code == 400
    weak = client.post("/api/auth/password/reset", json={"phone": school.phone, "code": r["debug_code"],
                                                          "new_password": "short"})
    assert weak.status_code == 422
    ok = client.post("/api/auth/password/reset", json={"phone": school.phone, "code": r["debug_code"],
                                                        "new_password": "newpassword1"})
    assert ok.status_code == 200
    assert _login(client, school.phone).status_code == 401
    s = as_token(client, _login(client, school.phone, "newpassword1").json()["token"])
    s.post("/api/auth/password/change", {"current_password": "nope", "new_password": "another-pass1"}, expect=400)
    s.post("/api/auth/password/change", {"current_password": "newpassword1", "new_password": "another-pass1"})
    assert _login(client, school.phone, "another-pass1").status_code == 200
    # a reset code is not a sign-in code
    assert client.post("/api/auth/otp/verify", json={"phone": school.phone, "code": r["debug_code"]}).status_code == 400


def test_password_reset_needs_the_authenticator_when_two_step_is_on(school, client):
    secret, recovery = _enable_mfa(school)
    r = client.post("/api/auth/password/reset/request", json={"phone": school.phone}).json()
    unknown = client.post("/api/auth/password/reset/request", json={"phone": "0799000111"}).json()
    assert set(r) - {"debug_code"} == set(unknown)  # the answer does not say who has an account or two-step on
    body = {"phone": school.phone, "code": r["debug_code"], "new_password": "takeover-pass1"}
    assert client.post("/api/auth/password/reset", json=body).status_code == 403  # SIM swap alone fails
    assert client.post("/api/auth/password/reset", json={**body, "mfa_code": "000000"}).status_code == 401
    assert client.post("/api/auth/password/reset", json={**body, "mfa_code": recovery[1]}).status_code == 200


def test_login_is_throttled(client):
    s = School(client)
    for _ in range(10):
        assert _login(client, s.phone, "wrong-pass").status_code == 401
    assert _login(client, s.phone).status_code == 429  # locked, even with the right password
    from app.services import throttle
    throttle.clear(f"login:254{s.phone[1:]}")
    assert _login(client, s.phone).status_code == 200


# ------------------------------------------------------------------ background jobs

@pytest.fixture
def queue_everything(monkeypatch):
    monkeypatch.setattr(get_settings(), "inline_job_limit", 0)


def test_big_work_is_queued_and_run_by_the_worker(school, client, queue_everything):
    school.fee_structure()
    for i in range(3):
        school.learner(f"JOB{i}")
    r = school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    assert r["queued"] and r["job"]["status"] == "queued" and r["job"]["size"] == 3
    assert school.get("/api/finance/invoices")["total"] == 0  # nothing until the worker runs
    other = School(client)
    assert client.get(f"/api/jobs/{r['job']['id']}", headers=other.h).status_code == 404
    assert jobs.run_pending() >= 1
    done = school.get(f"/api/jobs/{r['job']['id']}")
    assert done["status"] == "done" and done["result"]["created"] == 3, done
    assert school.get("/api/finance/invoices")["total"] == 3
    # dry runs are never queued: the preview comes back straight away
    dry = school.post("/api/finance/reminders", {"dry_run": True})
    assert dry["dry_run"] is True and "queued" not in dry


def test_failed_jobs_are_recorded(school, client, queue_everything):
    school.learner("JF1")
    r = school.post("/api/messages/bulk", {"body": "Hello {learner}", "target": "all"})
    with SessionLocal() as db:  # the sender left the school before the job ran
        job = db.get(Job, r["job"]["id"])
        m = db.get(Membership, job.payload["membership_id"])
        m.is_active = False
        db.commit()
    jobs.run_pending()
    with SessionLocal() as db:
        job = db.get(Job, r["job"]["id"])
        assert job.status == "failed" and "no longer has access" in job.error
