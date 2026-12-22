from datetime import date, timedelta

from app.services import payroll
from tests.conftest import School, unique_phone


def colleague(school: School, role="principal") -> School:
    """Another signed-in user in the same school, for two-person approvals."""
    phone = unique_phone()
    school.post("/api/setup/staff", {"full_name": f"Second {role}", "phone": phone, "role": role,
                                     "password": "password123"})
    r = school.c.post("/api/auth/login", json={"identifier": phone, "password": "password123"})
    assert r.status_code == 200, r.text
    other = object.__new__(School)
    other.c, other.phone, other.token = school.c, phone, r.json()["token"]
    other.h = {"Authorization": f"Bearer {other.token}"}
    return other


def tb_balanced(school):
    tb = school.get("/api/finance/books/trial-balance")
    assert tb["total_debit_cents"] == tb["total_credit_cents"]
    return {r["code"]: r["debit_cents"] - r["credit_cents"] for r in tb["rows"]}


# ------------------------------------------------------------------ payroll maths

def test_paye_nssf_shif_housing_levy_2026():
    rates = payroll.rates_for(date(2026, 3, 1))
    assert rates["nssf_uel_cents"] == 10800000 and rates["nssf_lel_cents"] == 900000
    c = payroll.compute(5000000, [], rates)  # KES 50,000
    assert c["nssf_cents"] == 300000
    assert c["shif_cents"] == 137500
    assert c["ahl_cents"] == 75000
    assert c["taxable_cents"] == 4487500
    # 24,000 x 10% + 8,333 x 25% + 12,542 x 30% = 8,245.85, less relief 2,400
    assert c["paye_cents"] == 584585
    assert c["net_cents"] == 5000000 - 300000 - 137500 - 75000 - 584585


def test_low_pay_has_no_paye_but_minimum_shif_and_nssf_cap():
    rates = payroll.rates_for(date(2026, 3, 1))
    low = payroll.compute(1000000, [], rates)
    assert low["paye_cents"] == 0 and low["shif_cents"] == 30000  # 2.75% of 10,000 is below the KES 300 floor
    high = payroll.compute(20000000, [], rates)
    assert high["nssf_cents"] == 648000  # capped at 6% of the KES 108,000 upper limit
    assert high["nssf_tier1_cents"] == 54000
    old = payroll.compute(20000000, [], payroll.rates_for(date(2025, 6, 1)))
    assert old["nssf_cents"] == 432000  # the 2025 cap, so old periods recompute correctly


def test_non_taxable_allowance_and_deductions():
    rates = payroll.rates_for(date(2026, 3, 1))
    c = payroll.compute(3000000, [{"kind": "earning", "name": "House", "amount_cents": 500000, "taxable": True},
                                  {"kind": "earning", "name": "Per diem", "amount_cents": 200000, "taxable": False},
                                  {"kind": "deduction", "name": "SACCO", "amount_cents": 100000}], rates)
    assert c["gross_cents"] == 3700000
    assert c["nssf_cents"] == 210000  # on 35,000 pensionable, not 37,000
    assert c["other_deductions_cents"] == 100000


# ------------------------------------------------------------------ payroll flow

def test_payroll_run_two_person_approval_posts_balanced_ledger(school):
    s1 = school.post("/api/hr/staff", {"full_name": "Jane Cook", "employer": "bom", "kra_pin": "A123456789B",
                                        "basic_salary_cents": 6000000, "pay_method": "mpesa",
                                        "mpesa_phone": "0712000001"})
    school.post(f"/api/hr/staff/{s1['id']}/pay-items", {"kind": "deduction", "name": "SACCO", "amount_cents": 50000})
    school.post("/api/hr/staff", {"full_name": "Peter TSC", "employer": "tsc", "basic_salary_cents": 6000000})
    school.post("/api/hr/staff", {"full_name": "No Pin", "employer": "bom", "basic_salary_cents": 1500000})
    period = date.today().replace(day=1).isoformat()
    run = school.post("/api/hr/payroll/runs", {"period": period})
    assert run["staff_count"] == 2  # TSC teacher is not on the school payroll
    assert any("No Pin" in w for w in run["warnings"])
    school.post("/api/hr/payroll/runs", {"period": period}, expect=409)
    school.post(f"/api/hr/payroll/runs/{run['id']}/approve", expect=403)  # preparer cannot approve
    head = colleague(school)
    approved = head.post(f"/api/hr/payroll/runs/{run['id']}/approve")
    assert approved["status"] == "approved"
    t = approved["totals"]
    bal = tb_balanced(school)
    assert bal["5000"] == t["gross_cents"]
    assert -bal["2150"] == t["net_cents"]
    assert -bal["2110"] == t["nssf_cents"] * 2
    school.post(f"/api/hr/payroll/runs/{run['id']}/pay", {"method": "bank"})
    school.post(f"/api/hr/payroll/runs/{run['id']}/remit", {"kind": "paye", "method": "bank"})
    school.post(f"/api/hr/payroll/runs/{run['id']}/remit", {"kind": "paye", "method": "bank"}, expect=409)
    bal = tb_balanced(school)
    assert bal.get("2150", 0) == 0 and bal.get("2100", 0) == 0
    csv = school.c.get(f"/api/hr/payroll/runs/{run['id']}/export/paye.csv", headers=school.h).text
    assert "A123456789B" in csv and "Peter TSC" not in csv


def test_leave_balance_overlap_and_approval(school):
    school.post("/api/hr/staff", {"full_name": "Dir Ector", "phone": school.phone, "basic_salary_cents": 0})
    annual = next(t for t in school.get("/api/hr/leave-types") if t["name"] == "Annual")
    monday = date.today() + timedelta(days=(7 - date.today().weekday()) % 7 + 7)
    r = school.post("/api/hr/leave", {"leave_type_id": annual["id"], "start_date": monday.isoformat(),
                                      "end_date": (monday + timedelta(days=6)).isoformat()})
    assert r["days"] == 5  # weekend not counted
    school.post("/api/hr/leave", {"leave_type_id": annual["id"], "start_date": (monday + timedelta(days=2)).isoformat(),
                                  "end_date": (monday + timedelta(days=3)).isoformat()}, expect=409)
    school.post(f"/api/hr/leave/{r['id']}/decide", {"decision": "approved"}, expect=403)  # not your own
    colleague(school).post(f"/api/hr/leave/{r['id']}/decide", {"decision": "approved"})
    me = school.get("/api/hr/me")
    # leave counts against the year it is taken in: late in December, two Mondays on is already next year
    left = 16 if monday.year == date.today().year else 21
    assert next(b for b in me["profile"]["leave"] if b["name"] == "Annual")["remaining"] == left


# ------------------------------------------------------------------ accounting

def test_bill_voucher_approval_and_petty_cash(school):
    sup = school.post("/api/accounting/suppliers", {"name": "Naivasha Wholesalers"})
    vh = school.vote_heads()
    po = school.post("/api/accounting/orders", {"supplier_id": sup["id"], "account_code": "5100",
                                                "vote_head_id": vh["ACT"]["id"],
                                                "lines": [{"description": "Maize 90kg", "qty": 10,
                                                           "unit_cents": 450000}]})
    assert po["total_cents"] == 4500000
    head = colleague(school)
    school.post("/api/accounting/bills", {"supplier_id": sup["id"], "po_id": po["id"], "description": "Maize",
                                          "account_code": "5100", "amount_cents": 4500000}, expect=409)  # unapproved
    head.post(f"/api/accounting/orders/{po['id']}/approve")
    bill = school.post("/api/accounting/bills", {"supplier_id": sup["id"], "po_id": po["id"], "description": "Maize",
                                                 "account_code": "5100", "vote_head_id": vh["ACT"]["id"],
                                                 "amount_cents": 4500000})
    assert school.get("/api/accounting/suppliers")[0]["owed_cents"] == 4500000
    school.post("/api/accounting/vouchers", {"bill_id": bill["id"], "description": "Pay maize",
                                             "amount_cents": 5000000}, expect=422)  # more than owed
    v = school.post("/api/accounting/vouchers", {"bill_id": bill["id"], "description": "Pay maize",
                                                 "amount_cents": 4500000, "method": "bank"})
    school.post(f"/api/accounting/vouchers/{v['id']}/approve", expect=403)  # same person
    school.post(f"/api/accounting/vouchers/{v['id']}/pay", {}, expect=409)  # not approved yet
    head.post(f"/api/accounting/vouchers/{v['id']}/approve")
    school.post(f"/api/accounting/vouchers/{v['id']}/pay", {"reference": "CHQ 001"})
    assert school.get("/api/accounting/bills?status=paid")[0]["balance_cents"] == 0
    # petty cash: cannot spend money the box does not hold
    pv = school.post("/api/accounting/vouchers", {"payee": "Fundi", "description": "Fix tap", "account_code": "5120",
                                                  "amount_cents": 150000, "method": "petty_cash"})
    head.post(f"/api/accounting/vouchers/{pv['id']}/approve")
    school.post(f"/api/accounting/vouchers/{pv['id']}/pay", {}, expect=422)
    school.post("/api/accounting/transfers", {"from_account": "1020", "to_account": "1005", "amount_cents": 500000})
    school.post(f"/api/accounting/vouchers/{pv['id']}/pay", {})
    bal = tb_balanced(school)
    assert bal["1005"] == 350000 and bal["5100"] == 4500000 and bal.get("2200", 0) == 0
    report = school.get(f"/api/accounting/reports/vote-heads?term_id={school.term()['id']}")
    assert next(r for r in report["rows"] if r["code"] == "ACT")["spent_cents"] == 4500000
    inc = school.get("/api/accounting/reports/income-statement")
    assert inc["total_expenses_cents"] == 4650000
    assert school.get("/api/accounting/reports/balance-sheet")["balanced"]


def test_budget_vs_actual_flags_overspend(school):
    vh = school.vote_heads()
    term = school.term()
    school.put("/api/accounting/budgets", {"term_id": term["id"], "lines": [
        {"vote_head_id": vh["RMI"]["id"], "amount_cents": 100000}]})
    head = colleague(school)
    v = school.post("/api/accounting/vouchers", {"payee": "Mason", "description": "Wall", "account_code": "5120",
                                                 "vote_head_id": vh["RMI"]["id"], "amount_cents": 150000})
    head.post(f"/api/accounting/vouchers/{v['id']}/approve")
    school.post(f"/api/accounting/vouchers/{v['id']}/pay", {})
    row = next(r for r in school.get(f"/api/accounting/reports/vote-heads?term_id={term['id']}")["rows"]
               if r["code"] == "RMI")
    assert row["over_budget"] and row["used_pct"] == 150.0


def test_bank_reconciliation_auto_match_and_bank_charges(school):
    school.fee_structure()
    l = school.learner("R001")
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 800000, "method": "bank",
                                          "reference": "EFT778"})
    today = date.today().isoformat()
    csv = (f"Bank statement,,,\nDate,Description,Money in,Money out\n"
           f"{today},EFT DEPOSIT REF EFT778,8000.00,\n{today},LEDGER FEES,,150.00\n")
    r = school.post("/api/accounting/bank/import", files={"file": ("stmt.csv", csv.encode(), "text/csv")},
                    data={"account_code": "1020"})
    assert r["added"] == 2 and r["auto_matched"] == 1
    again = school.post("/api/accounting/bank/import", files={"file": ("stmt.csv", csv.encode(), "text/csv")},
                        data={"account_code": "1020"})
    assert again["added"] == 0 and again["duplicates_skipped"] == 2
    rec = school.get("/api/accounting/bank/reconciliation")
    assert not rec["reconciled"] and len(rec["unmatched_statement_lines"]) == 1
    charge = rec["unmatched_statement_lines"][0]
    school.post(f"/api/accounting/bank/lines/{charge['id']}/post", {"account_code": "5180"})
    rec = school.get("/api/accounting/bank/reconciliation")
    assert rec["reconciled"] and rec["difference_cents"] == 0
    assert rec["book_balance_cents"] == rec["statement_balance_cents"] == 785000


def test_term_close_locks_the_period(school):
    school.fee_structure()
    l = school.learner("C001")
    term = school.term()
    pack = school.get(f"/api/accounting/term-close/{term['id']}")
    assert any(c["key"] == "tb" and c["ok"] for c in pack["checklist"])
    school.post(f"/api/accounting/term-close/{term['id']}", {"force": True})
    # anything dated inside the closed term is refused; voiding later is the way to correct
    school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 1000, "method": "cash"}, expect=409)
    school.post(f"/api/accounting/term-close/{term['id']}/reopen")
    school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 1000, "method": "cash"})


# ------------------------------------------------------------------ operations

def test_transport_route_fee_is_billed_and_capacity_enforced(school):
    school.fee_structure(transport=300000)
    v = school.post("/api/ops/vehicles", {"reg_no": "kbz 123a", "capacity": 1})
    route = school.post("/api/ops/routes", {"name": "Kayole", "vehicle_id": v["id"], "term_fee_cents": 400000,
                                            "stops": [{"name": "Stage 1", "pickup_time": "06:30"},
                                                      {"name": "Far end", "fee_cents": 550000}]})
    far = route["stops"][1]
    a = school.learner("T001")
    b = school.learner("T002", first="Baraka")
    school.post("/api/ops/routes/assign", {"learner_id": a["id"], "route_id": route["id"], "stop_id": far["id"]})
    school.post("/api/ops/routes/assign", {"learner_id": b["id"], "route_id": route["id"]}, expect=409)  # bus full
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    assert school.get(f"/api/learners/{a['id']}")["balance_cents"] == 1200000 + 550000
    assert school.get(f"/api/learners/{b['id']}")["balance_cents"] == 1200000  # not on transport
    m = school.get(f"/api/ops/routes/{route['id']}/manifest")
    assert m["learners"][0]["stop"] == "Far end"
    assert school.post(f"/api/ops/routes/{route['id']}/sms", {"message": "Bus running 20 minutes late"})["sent"] == 1


def test_boarding_allocation_bills_boarding_and_checks_gender(school):
    dorm = school.post("/api/ops/dormitories", {"name": "Kilimanjaro", "gender": "M", "capacity": 2})
    girl = school.learner("D001")  # helper makes gender F
    school.post("/api/ops/beds/allocate", {"learner_id": girl["id"], "dormitory_id": dorm["id"]}, expect=422)
    boy = school.learner("D002", first="Brian", gender="M")
    school.post("/api/ops/beds/allocate", {"learner_id": boy["id"], "dormitory_id": dorm["id"], "bed_no": "4A"})
    d = school.get("/api/ops/dormitories")[0]
    assert d["occupied"] == 1 and d["learners"][0]["bed_no"] == "4A"
    detail = school.get(f"/api/learners/{boy['id']}")
    assert detail["is_boarder"]


def test_library_overdue_fine_is_invoiced(school, client):
    l = school.learner("L001")
    book = school.post("/api/ops/books", {"title": "Blossoms of the Savannah", "isbn": "9789966", "copies": 1})
    again = school.post("/api/ops/books", {"title": "Blossoms of the Savannah", "isbn": "9789966", "copies": 1})
    assert again["id"] == book["id"] and again["copies"] == 2
    loan = school.post("/api/ops/loans", {"book_id": book["id"], "learner_id": l["id"], "days": 1})
    from app.db import SessionLocal
    from app.models import Loan
    with SessionLocal() as db:  # pretend it went out three weeks ago
        ln = db.get(Loan, loan["id"])
        ln.issued_on, ln.due_on = date.today() - timedelta(days=21), date.today() - timedelta(days=7)
        db.commit()
    assert school.get("/api/ops/loans?status=overdue")[0]["days_late"] == 7
    r = school.post(f"/api/ops/loans/{loan['id']}/return", {"bill_fine": True})
    assert r["fine_cents"] == 7000 and r["fine_invoice_id"]
    assert school.get(f"/api/learners/{l['id']}")["balance_cents"] == 7000


def test_stores_weighted_average_issue_and_count(school):
    sup = school.post("/api/accounting/suppliers", {"name": "Unga Ltd"})
    item = school.post("/api/ops/stock", {"name": "Maize flour", "unit": "kg", "reorder_level": 5})
    school.post(f"/api/ops/stock/{item['id']}/receive", {"qty": 1, "total_cost_cents": 100,
                                                         "paid_from": "petty_cash"}, expect=422)  # empty float
    school.post(f"/api/ops/stock/{item['id']}/receive", {"qty": 10, "total_cost_cents": 100000, "paid_from": "bank"})
    school.post(f"/api/ops/stock/{item['id']}/receive", {"qty": 10, "total_cost_cents": 120000,
                                                         "supplier_id": sup["id"]})
    assert school.get("/api/accounting/bills?status=open")[0]["amount_cents"] == 120000
    out = school.post(f"/api/ops/stock/{item['id']}/issue", {"qty": 5, "issued_to": "Kitchen"})
    assert out["qty_on_hand"] == 15 and out["value_cents"] == 165000  # 5 x 110 average
    school.post(f"/api/ops/stock/{item['id']}/issue", {"qty": 50, "issued_to": "Kitchen"}, expect=422)
    counted = school.post(f"/api/ops/stock/{item['id']}/count", {"counted_qty": 4})
    assert counted["low"] and counted["value_cents"] == 44000
    bal = tb_balanced(school)
    assert bal["1040"] == 44000 and bal["5100"] == 55000 and bal["5190"] == 121000


def test_pocket_money_wallet(school, client):
    l = school.learner("W001", guardian_phone="0722555666")
    school.post("/api/ops/wallet", {"learner_id": l["id"], "kind": "deposit", "amount_cents": 100000})
    school.post("/api/ops/wallet", {"learner_id": l["id"], "kind": "spend", "amount_cents": 30000})
    school.post("/api/ops/wallet", {"learner_id": l["id"], "kind": "spend", "amount_cents": 90000}, expect=422)
    w = school.get(f"/api/ops/wallet/{l['id']}")
    assert w["balance_cents"] == 70000
    ws = school.get("/api/ops/wallets")
    assert ws["total_held_cents"] == ws["ledger_cents"] == 70000
    bal = tb_balanced(school)
    assert -bal["4R01"] == 30000
    otp = client.post("/api/auth/otp/request", json={"phone": "0722555666"}).json()
    tok = client.post("/api/auth/otp/verify", json={"phone": "0722555666", "code": otp["debug_code"]}).json()["token"]
    pw = client.get(f"/api/parent/children/{l['id']}/wallet", headers={"Authorization": f"Bearer {tok}"}).json()
    assert pw["balance_cents"] == 70000


def test_cross_school_isolation_for_phase3(client):
    a, b = School(client), School(client)
    s = a.post("/api/hr/staff", {"full_name": "Secret Salary", "basic_salary_cents": 9900000})
    assert b.c.get(f"/api/hr/staff/{s['id']}", headers=b.h).status_code == 404
    sup = a.post("/api/accounting/suppliers", {"name": "A only"})
    r = b.c.post("/api/accounting/bills", headers=b.h, json={"supplier_id": sup["id"], "description": "xx",
                                                             "account_code": "5199", "amount_cents": 100})
    assert r.status_code == 404
