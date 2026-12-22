"""A year (three terms) paid ahead at a discount: an offer that never makes a school overdue, money that goes to
it only on purpose, and the next three term invoices covered."""
from datetime import timedelta

from sqlalchemy import select

from app.db import SessionLocal
from app.models import PlatformInvoice, Tenant, Term
from app.services import billing
from tests.test_phase4 import _platform_user
from tests.test_phase6 import TODAY, add_learners, bill, c2b, put
from tests.test_phase7 import staff

CORE = billing.PLANS["core"]["rate_cents"]


def next_term(tid: int) -> None:
    """Move the school on to its next term (after Term 3, Term 1 of the next year): a new billing period."""
    with SessionLocal() as db:
        terms = db.scalars(select(Term).where(Term.tenant_id == tid).order_by(Term.start_date)).all()
        i = next(k for k, t in enumerate(terms) if t.is_current)
        terms[i].is_current = False
        db.flush()
        if i + 1 == len(terms):  # into the next school year
            for t in terms:
                t.start_date, t.end_date = t.start_date + timedelta(days=364), t.end_date + timedelta(days=364)
        terms[(i + 1) % len(terms)].is_current = True
        db.commit()


def pay(school, inv_id: int) -> None:
    req = school.post("/api/subscription/pay", {"phone": school.phone, "invoice_id": inv_id})
    school.post(f"/api/subscription/pay/{req['checkout_request_id']}/simulate")


def test_a_year_paid_ahead_covers_the_next_three_terms(school, client):
    add_learners(school, 4)
    tid = put(school, trial_ends_on=None, plan="core")
    term_inv = bill(tid)  # this term, billed as usual
    y = school.get("/api/subscription")["year"]
    assert y["pct"] == 10 and y["quote"]["amount_cents"] == 4 * round(CORE * 0.9) * 3
    assert y["quote"]["saving_cents"] == 4 * CORE * 3 - y["quote"]["amount_cents"]

    _, bursar, _ = staff(school, client, "Bo Bursar", "bursar")
    bursar.post("/api/subscription/year", expect=403)  # the director decides
    offer = school.post("/api/subscription/year")
    assert offer["kind"] == "year" and school.post("/api/subscription/year")["id"] == offer["id"]
    # an open offer is not money owed: nothing overdue, nothing locked, and plain payments skip it
    assert school.get("/api/subscription")["unpaid_cents"] == 4 * CORE
    req = school.post("/api/subscription/pay", {"phone": school.phone})
    assert req["amount_cents"] == 4 * CORE
    school.post(f"/api/subscription/pay/{req['checkout_request_id']}/simulate")
    sub = school.get("/api/subscription")
    assert next(i for i in sub["invoices"] if i["id"] == term_inv)["status"] == "paid"
    assert sub["year"]["offer"]["paid_cents"] == 0

    pay(school, offer["id"])
    sub = school.get("/api/subscription")
    assert sub["year"]["offer"] is None and sub["year"]["paid_ahead"]["terms_left"] == 3
    school.post("/api/subscription/year", expect=409)  # already paid ahead

    for left in (2, 1):
        next_term(tid)
        with SessionLocal() as db:
            inv = db.get(PlatformInvoice, bill(tid))
            assert (inv.amount_cents, inv.status, inv.reference) == (0, "paid", offer["number"])
        assert school.get("/api/subscription")["year"]["paid_ahead"]["terms_left"] == left
    next_term(tid)  # the third covered term, and a new learner has joined: only they are billed, at the discount
    school.post("/api/learners", {"admission_no": "PY1", "first_name": "New", "last_name": "One",
                                  "grade_id": school.grade("Grade 4")["id"], "guardians": []})
    with SessionLocal() as db:
        inv = db.get(PlatformInvoice, bill(tid))
        assert inv.amount_cents == round(CORE * 0.9) and inv.status == "unpaid"
    # the year is used up: the next term is billed in full
    next_term(tid)
    with SessionLocal() as db:
        assert db.get(PlatformInvoice, bill(tid)).amount_cents == 5 * CORE


def test_an_unpaid_offer_lapses_and_part_payments_become_credit(school, client):
    add_learners(school, 2)
    tid = put(school, trial_ends_on=None, plan="core")
    offer = school.post("/api/subscription/year")
    c2b(client, offer["number"], 100, f"YR{tid}")  # part of it, by paybill with the offer's number
    assert school.get("/api/subscription")["year"]["offer"]["paid_cents"] == 10000
    with SessionLocal() as db:
        t = db.get(Tenant, tid)
        billing.lapse_year_offers(db, t, TODAY + timedelta(days=13))
        assert billing.open_year_offer(db, tid) is not None
        billing.lapse_year_offers(db, t, TODAY + timedelta(days=15))
        db.commit()
    sub = school.get("/api/subscription")
    assert sub["year"]["offer"] is None and sub["credit_cents"] == 10000 and sub["billing"]["status"] == "active"


def test_avinaya_sets_the_discount_per_school(school, client):
    add_learners(school, 1)
    tid = put(school, trial_ends_on=None, plan="complete")
    admin = _platform_user(client, "admin")
    admin.patch(f"/api/platform/schools/{tid}", {"annual_discount_pct": 15})
    q = school.get("/api/subscription")["year"]["quote"]
    assert q["pct"] == 15 and q["amount_cents"] == round(billing.PLANS["complete"]["rate_cents"] * 0.85) * 3
    row = next(x for x in admin.get("/api/platform/schools") if x["id"] == tid)
    assert row["annual_discount_pct"] == 15 and row["default_discount_pct"] == 10
    r = client.patch(f"/api/platform/schools/{tid}", json={"annual_discount_pct": 51}, headers=admin.h)
    assert r.status_code == 422
    admin.patch(f"/api/platform/schools/{tid}", {"annual_discount_pct": None})
    assert school.get("/api/subscription")["year"]["pct"] == 10
