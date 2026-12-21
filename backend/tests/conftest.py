import itertools
import os

os.environ.setdefault("ELIMU_DATABASE_URL", "postgresql+psycopg:///elimubora_test")
os.environ["ELIMU_DEBUG"] = "true"
os.environ.setdefault("ELIMU_SIGNUP_LIMIT", "1000000")  # every test signs up its own school from one address
os.environ["ELIMU_MPESA_ENV"] = "simulate"
os.environ["ELIMU_SMS_PROVIDER"] = "console"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from sqlalchemy import create_engine, pool, text  # noqa: E402

from app import migrate  # noqa: E402
from app.db import engine  # noqa: E402
from app.main import app  # noqa: E402

_seq = itertools.count(1)


@pytest.fixture(scope="session", autouse=True)
def schema():
    """A fresh schema built by the migrations, exactly as production gets it (row-level security included)."""
    owner = create_engine(migrate._url(), poolclass=pool.NullPool)  # CI runs the API as a separate, plain role
    with owner.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()
    migrate.upgrade()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def unique_phone() -> str:
    return f"0711{next(_seq):06d}"


class School:
    """A freshly signed-up school with helpers, isolated from other tests by tenancy."""

    def __init__(self, client: TestClient, kind="private", levels=None):
        self.c = client
        self.phone = unique_phone()
        r = client.post("/api/auth/signup", json={
            "school_name": f"Test School {self.phone}", "kind": kind, "full_name": "Dir Ector",
            "phone": self.phone, "password": "password123",
            "levels": levels or ["pre_primary", "primary", "junior", "senior"]})
        assert r.status_code == 200, r.text
        self.token = r.json()["token"]
        self.h = {"Authorization": f"Bearer {self.token}"}
        self.paybill = str(500000 + next(_seq))
        self.patch("/api/setup/school", {"mpesa_shortcode": self.paybill})

    def get(self, url, expect=200, **kw):
        r = self.c.get(url, headers=self.h, **kw)
        assert r.status_code == expect, r.text
        return r.json()

    def post(self, url, json=None, expect=200, **kw):
        r = self.c.post(url, json=json, headers=self.h, **kw)
        assert r.status_code == expect, r.text
        return r.json()

    def put(self, url, json=None):
        r = self.c.put(url, json=json, headers=self.h)
        assert r.status_code == 200, r.text
        return r.json()

    def patch(self, url, json=None):
        r = self.c.patch(url, json=json, headers=self.h)
        assert r.status_code == 200, r.text
        return r.json()

    def grade(self, name="Grade 7"):
        return next(g for g in self.get("/api/setup/grades") if g["name"] == name)

    def term(self):
        return next(t for t in self.get("/api/setup/terms") if t["is_current"])

    def vote_heads(self):
        return {v["code"]: v for v in self.get("/api/setup/vote-heads")}

    def stream(self, grade_name="Grade 7", name="East"):
        g = self.grade(grade_name)
        for s in g["streams"]:
            if s["name"] == name:
                return s
        return self.post("/api/setup/streams", {"grade_id": g["id"], "name": name})

    def learner(self, adm, first="Amani", last="Otieno", grade="Grade 7", guardian_phone=None, **extra):
        g = self.grade(grade)
        s = self.stream(grade)
        body = {"admission_no": adm, "first_name": first, "last_name": last, "grade_id": g["id"],
                "stream_id": s["id"], "gender": "F",
                "guardians": [{"full_name": f"Parent {last}", "phone": guardian_phone or unique_phone()}], **extra}
        return self.post("/api/learners", body)

    def fee_structure(self, grade="Grade 7", tuition=1000000, activity=200000, transport=None):
        vh = self.vote_heads()
        items = [{"vote_head_id": vh["TUI"]["id"], "amount_cents": tuition},
                 {"vote_head_id": vh["ACT"]["id"], "amount_cents": activity}]
        if transport:
            items.append({"vote_head_id": vh["TRN"]["id"], "amount_cents": transport})
        return self.put("/api/setup/fee-structures", {"term_id": self.term()["id"], "grade_id": self.grade(grade)["id"],
                                                      "items": items})


def confirm_phone(s: School) -> None:
    """Prove the phone with the SMS code, as a director does before two-step sign-in or their parent account."""
    s.post("/api/auth/phone/confirm", {"code": s.post("/api/auth/phone/request")["debug_code"]})


@pytest.fixture
def school(client):
    return School(client)
