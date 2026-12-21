"""After the trial, unpaid: a quick first invoice, reminders that keep coming while read-only, the director
alone once it has gone on too long, and a call from ElimuBora (never an automatic suspension)."""
from datetime import timedelta

from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Message, PlatformInvoice, Tenant
from app.services import billing
from app.util import normalize_phone
from tests.test_phase4 import _platform_user, as_token
from tests.test_phase6 import TODAY, add_learners, age, bill, put, status
from tests.test_phase7 import staff
from tests.test_support_and_gaps import _admin_session


def texts(phone: str) -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(Message).where(
            Message.kind == "billing", Message.to_phone == normalize_phone(phone)))


def remind(tid: int, day) -> int:
    with SessionLocal() as db:
        n = billing.remind(db, db.get(Tenant, tid), day)
        db.commit()
        return n


def test_the_first_invoice_after_a_trial_is_due_in_a_week(school, client):
    add_learners(school, 1)
    tid = put(school, trial_ends_on=TODAY - timedelta(days=1), plan="core")
    with SessionLocal() as db:
        due = db.get(PlatformInvoice, bill(tid)).due_on
    assert due == TODAY + timedelta(days=get_settings().first_invoice_due_days)

    other = type(school)(client)  # a school that never had a trial is billed on the usual terms
    add_learners(other, 1)
    oid = put(other, trial_ends_on=None, plan="core")
    with SessionLocal() as db:
        assert db.get(PlatformInvoice, bill(oid)).due_on == TODAY + timedelta(days=get_settings().invoice_due_days)


def test_read_only_reminders_repeat_weekly_to_the_director_and_bursar(school, client):
    s = get_settings()
    add_learners(school, 1)
    staff(school, client, "Bea Bursar", "bursar")
    bursar = next(x["phone"] for x in school.get("/api/setup/staff") if x["full_name"] == "Bea Bursar")
    tid = put(school, trial_ends_on=None, plan="core")
    bill(tid)
    age(tid, s.grace_days + 1)  # read-only from today
    assert remind(tid, TODAY) == 2 and texts(school.phone) == 1 and texts(bursar) == 1
    assert remind(tid, TODAY) == 0 and remind(tid, TODAY + timedelta(days=s.locked_remind_days - 1)) == 0
    assert remind(tid, TODAY + timedelta(days=s.locked_remind_days)) == 2  # a week on, again
    assert texts(school.phone) == 2
    with SessionLocal() as db:
        last = db.scalars(select(Message.body).where(Message.kind == "billing").order_by(Message.id.desc())).first()
    assert "read-only" in last and "days so far" in last and "only the director" in last
    # once only the director can sign in, that is said at once, then weekly
    late = TODAY + timedelta(days=s.staff_block_days)
    assert remind(tid, late) == 2
    with SessionLocal() as db:
        last = db.scalars(select(Message.body).where(Message.kind == "billing").order_by(Message.id.desc())).first()
    assert "only the director can sign in" in last
    assert remind(tid, late) == 0 and remind(tid, late + timedelta(days=s.locked_remind_days)) == 2


def test_long_unpaid_leaves_only_the_director_who_can_still_pay_and_export(school, client):
    s = get_settings()
    add_learners(school, 1)
    _, teacher, _ = staff(school, client, "Tim Teacher", "teacher")
    _, bursar, _ = staff(school, client, "Ben Bursar", "bursar")
    tid = put(school, trial_ends_on=None, plan="core")
    bill(tid)
    age(tid, s.grace_days + s.staff_block_days)  # the last day staff can still read
    b = teacher.get("/api/auth/me")["billing"]
    assert b["read_only"] and not b["staff_blocked"] and "only the director" in b["message"]
    assert status(teacher, "/api/learners") == 200

    age(tid, s.grace_days + s.staff_block_days + 1)
    b = teacher.get("/api/auth/me")["billing"]  # signing in still works, to be told why
    assert b["staff_blocked"] and "only the director" in b["message"]
    for who in (teacher, bursar):
        assert status(who, "/api/learners") == 402
    assert status(school, "/api/learners") == 200 and status(school, "/api/export/all.zip") == 200
    assert school.get("/api/subscription")["unpaid_cents"] > 0
    assert status(school, "/api/messages/notices", "POST", json={"title": "x", "body": "y"}) == 402  # still read-only

    # Avinaya's support view keeps working
    admin = _admin_session(client)
    r = admin.post(f"/api/platform/schools/{tid}/support", {"reason": "Unpaid school", "minutes": 15})
    assert status(as_token(client, r["token"]), "/api/learners") == 200

    # paying opens every account again at once
    req = school.post("/api/subscription/pay", {"phone": school.phone})
    school.post(f"/api/subscription/pay/{req['checkout_request_id']}/simulate")
    assert status(teacher, "/api/learners") == 200 and not teacher.get("/api/auth/me")["billing"]["read_only"]


def test_avinaya_is_told_once_to_call_a_school_unpaid_for_months(school, client):
    s = get_settings()
    add_learners(school, 1)
    tid = put(school, trial_ends_on=None, plan="core")
    bill(tid)
    admin = _platform_user(client, "admin")
    age(tid, s.grace_days + s.followup_after_locked_days - 1)
    with SessionLocal() as db:
        assert not billing.follow_up(db, db.get(Tenant, tid), TODAY)
    assert all(c["id"] != tid for c in admin.get("/api/platform/overview")["to_call"])

    age(tid, s.grace_days + s.followup_after_locked_days)
    with SessionLocal() as db:
        t = db.get(Tenant, tid)
        assert billing.follow_up(db, t, TODAY) and not billing.follow_up(db, t, TODAY)
        db.commit()
    row = next(c for c in admin.get("/api/platform/overview")["to_call"] if c["id"] == tid)
    assert row["locked_days"] == s.followup_after_locked_days and row["unpaid_cents"] > 0
    assert next(x for x in admin.get("/api/platform/schools") if x["id"] == tid)["staff_blocked"]
    with SessionLocal() as db:  # nothing was suspended by itself
        assert (db.get(Tenant, tid).settings or {}).get("platform_status", "active") == "active"
