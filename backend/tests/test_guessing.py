"""Limits on guessing: six-digit codes over a whole day, password sign-in per address, and staff records that
link only to people in the same school."""
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import update

from app.db import SessionLocal
from app.models import OtpCode
from app.routers import account, auth
from app.services import throttle
from app.util import normalize_phone, now

from .conftest import School, unique_phone


def test_sms_codes_cannot_be_guessed_all_day(school, client):
    phone = unique_phone()
    school.learner("G-1", guardian_phone=phone)
    wrong = 0
    for _ in range(3):  # three fresh codes, five wrong tries each: the day's limit
        client.post("/api/auth/otp/request", json={"phone": phone})
        for _ in range(5):
            r = client.post("/api/auth/otp/verify", json={"phone": phone, "code": "000000"})
            assert r.status_code == 400
            wrong += 1
    assert wrong == throttle.CODE_GUESSES_PER_DAY
    code = client.post("/api/auth/otp/request", json={"phone": phone}).json()["debug_code"]
    r = client.post("/api/auth/otp/verify", json={"phone": phone, "code": code})
    assert r.status_code == 429 and "hours" in r.json()["detail"]  # even the right code waits until tomorrow
    throttle.clear(f"otp-day:{normalize_phone(phone)}")
    r = client.post("/api/auth/otp/verify", json={"phone": phone, "code": code})
    assert r.status_code == 200 and r.json()["token"]


def test_a_right_code_clears_the_count(school, client):
    phone = unique_phone()
    school.learner("G-2", guardian_phone=phone)
    for _ in range(3):
        code = client.post("/api/auth/otp/request", json={"phone": phone}).json()["debug_code"]
        for _ in range(4):
            assert client.post("/api/auth/otp/verify", json={"phone": phone, "code": "000000"}).status_code == 400
        assert client.post("/api/auth/otp/verify", json={"phone": phone, "code": code}).status_code == 200


def test_reset_codes_cannot_be_guessed_all_day(school, client):
    for _ in range(3):
        client.post("/api/auth/password/reset/request", json={"phone": school.phone})
        for _ in range(5):
            r = client.post("/api/auth/password/reset", json={"phone": school.phone, "code": "000000",
                                                              "new_password": "a-new-password-1"})
            assert r.status_code == 400
    with SessionLocal() as db:  # an hour later: the per-hour limit on reset codes is not what stops this
        db.execute(update(OtpCode).where(OtpCode.phone == f"R{normalize_phone(school.phone)}")
                   .values(created_at=now() - timedelta(hours=2)))
        db.commit()
    code = client.post("/api/auth/password/reset/request", json={"phone": school.phone}).json()["debug_code"]
    r = client.post("/api/auth/password/reset", json={"phone": school.phone, "code": code,
                                                      "new_password": "a-new-password-1"})
    assert r.status_code == 429


def test_authenticator_codes_count_per_day_everywhere(school):
    uid = school.get("/api/auth/me")["user"]["id"]
    with SessionLocal() as db:
        for _ in range(throttle.CODE_GUESSES_PER_DAY):
            assert account._check_mfa_code(db, uid, "000000") is False
        with pytest.raises(HTTPException) as e:
            account._check_mfa_code(db, uid, "000000")
        assert e.value.status_code == 429
    throttle.clear(f"mfa-day:{uid}")


def test_one_address_cannot_try_many_accounts(client, monkeypatch):
    monkeypatch.setattr(auth, "LOGIN_FAILS_PER_ADDRESS", 3)
    throttle.clear("login-ip:testclient")  # wrong passwords in earlier tests came from the same address
    try:
        for _ in range(3):
            r = client.post("/api/auth/login", json={"identifier": unique_phone(), "password": "guess-123"})
            assert r.status_code == 401
        r = client.post("/api/auth/login", json={"identifier": unique_phone(), "password": "guess-123"})
        assert r.status_code == 429
    finally:
        throttle.clear("login-ip:testclient")


def test_a_staff_record_links_only_to_someone_in_the_school(school, client):
    other = School(client)
    outsider = other.get("/api/auth/me")["user"]["id"]
    mine = school.get("/api/auth/me")["user"]["id"]
    school.post("/api/hr/staff", {"full_name": "Not Ours", "user_id": outsider}, expect=404)
    s = school.post("/api/hr/staff", {"full_name": "Dir Ector", "user_id": mine})
    r = client.patch(f"/api/hr/staff/{s['id']}", json={"user_id": outsider}, headers=school.h)
    assert r.status_code == 404
