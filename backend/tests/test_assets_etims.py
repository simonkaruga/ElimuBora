"""Fixed assets through the books, and expenses without a supplier's eTIMS invoice."""
from datetime import date

from app.db import SessionLocal
from app.routers.assets import due_to, months_between
from app.models import FixedAsset
from app.services import ledger


def balances(s):
    tid = s.get("/api/auth/me")["school"]["id"]
    with SessionLocal() as db:
        return {c: ledger.balance_of(db, tid, c) for c in ("1500", "1590", "1020", "3100", "5200", "4R03")}


def test_depreciation_maths():
    a = FixedAsset(acquired_on=date(2026, 1, 15), cost_cents=1_200_000, salvage_cents=0, life_years=5,
                   method="straight", depreciated_cents=0)
    assert months_between(date(2026, 1, 15), date(2026, 1, 31)) == 1
    assert due_to(a, date(2026, 12, 31)) == 240_000  # 12 of 60 months
    assert due_to(a, date(2040, 1, 1)) == 1_200_000  # never more than cost
    r = FixedAsset(acquired_on=date(2026, 1, 1), cost_cents=1_000_000, salvage_cents=0, method="reducing",
                   rate_percent=25, depreciated_cents=0)
    assert due_to(r, date(2026, 12, 31)) == 250_000
    land = FixedAsset(acquired_on=date(2020, 1, 1), cost_cents=5_000_000, salvage_cents=0, life_years=None,
                      method="straight", depreciated_cents=0)
    assert due_to(land, date(2030, 1, 1)) == 0


def test_asset_life_in_the_books(school):
    bus = school.post("/api/accounting/assets", {
        "tag": "VEH-001", "name": "School bus KDA 123X", "category": "vehicles", "acquired_on": "2026-01-10",
        "cost_cents": 6_000_000, "salvage_cents": 0, "life_years": 5, "paid_from": "bank"})
    school.post("/api/accounting/assets", {"tag": "VEH-001", "name": "dup", "category": "other",
                                           "acquired_on": "2026-01-10", "cost_cents": 100}, expect=409)
    school.post("/api/accounting/assets", {"tag": "LND-1", "name": "Plot", "category": "land",
                                           "acquired_on": "2010-01-01", "cost_cents": 50_000_000,
                                           "life_years": 50, "paid_from": "donation"})
    b = balances(school)
    assert b["1500"] == 56_000_000 and b["1020"] == -6_000_000 and b["3100"] == -50_000_000
    r = school.post("/api/accounting/assets/depreciate", {"upto": "2026-06-30"})
    assert r == {"assets": 1, "total_cents": 600_000}  # 6 of 60 months; land is not depreciated
    assert school.post("/api/accounting/assets/depreciate", {"upto": "2026-06-30"})["total_cents"] == 0
    reg = school.get("/api/accounting/assets")
    assert reg["book_value_cents"] == 55_400_000
    # sold in August for 5.5M: catch up July and August (200,000), book value 5.2M, gain 300,000
    out = school.post(f"/api/accounting/assets/{bus['id']}/dispose", {"disposed_on": "2026-08-15",
                                                                     "proceeds_cents": 5_500_000})
    assert out["gain_cents"] == 300_000 and out["status"] == "disposed"
    b = balances(school)
    assert b["1500"] == 50_000_000 and b["1590"] == 0 and b["5200"] == 800_000 and b["4R03"] == -300_000
    school.post(f"/api/accounting/assets/{bus['id']}/dispose", {"disposed_on": "2026-08-15"}, expect=409)


def test_cash_box_and_closed_books_hold_for_assets(school):
    r = school.c.post("/api/accounting/assets", headers=school.h, json={
        "tag": "PC-1", "name": "Laptop", "category": "computers", "acquired_on": str(date.today()),
        "cost_cents": 8_000_000, "life_years": 3, "paid_from": "cash"})
    assert r.status_code == 409 and "Cash on hand" in r.json()["detail"]


def test_etims_check_lists_expenses_without_an_invoice(school):
    sup = school.post("/api/accounting/suppliers", {"name": "Naivasha Hardware"})
    pinned = school.post("/api/accounting/suppliers", {"name": "Unga Ltd", "kra_pin": "P051234567X"})
    a = school.post("/api/accounting/bills", {"supplier_id": sup["id"], "description": "Paint",
                                              "account_code": "5120", "amount_cents": 500_000})
    school.post("/api/accounting/bills", {"supplier_id": pinned["id"], "description": "Flour",
                                          "account_code": "5100", "amount_cents": 900_000,
                                          "etims_invoice_no": "KRA-0001"})
    today = str(date.today())
    c = school.get("/api/accounting/etims-check", params={"start": today, "end": today})
    assert c["bills"] == 2 and c["missing_cents"] == 500_000
    assert [s["name"] for s in c["suppliers_without_pin"]] == ["Naivasha Hardware"]
    school.post(f"/api/accounting/bills/{a['id']}/etims", {"etims_invoice_no": "kra-0099"})
    c = school.get("/api/accounting/etims-check", params={"start": today, "end": today})
    assert c["missing"] == []
