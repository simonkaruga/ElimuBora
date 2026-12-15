from tests.conftest import School


def bal(school, lid):
    return school.get(f"/api/learners/{lid}")["balance_cents"]


def test_signup_seeds_school(school):
    assert len(school.get("/api/setup/grades")) >= 10
    assert "TUI" in school.vote_heads()
    assert any(r["name"].startswith("CBE 8-level") for r in school.get("/api/setup/rubrics"))
    assert school.term()["is_current"]


def test_invoice_generation_is_idempotent_and_applies_discounts(school):
    school.fee_structure(transport=300000)
    a = school.learner("A001")
    b = school.learner("A002", first="Baraka")
    vh = school.vote_heads()
    school.put(f"/api/learners/{b['id']}/optional-items", {"vote_head_ids": [vh["TRN"]["id"]]})
    school.post(f"/api/learners/{a['id']}/discounts", {"name": "Sibling", "percent": 10})
    r = school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    assert r["created"] == 2
    again = school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    assert again["created"] == 0 and again["skipped_already_billed"] == 2
    assert bal(school, a["id"]) == 1200000 - 120000  # 10% off 12,000
    assert bal(school, b["id"]) == 1500000  # includes transport


def test_c2b_auto_match_is_idempotent_and_sends_receipt(school):
    school.fee_structure()
    l = school.learner("ADM-0457")
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    # parent types it slightly differently; normalisation still matches exactly one learner
    r = school.post("/api/mpesa/simulate/c2b", {"amount_cents": 500000, "bill_ref": "adm 457", "trans_id": "SAB123XYZ"})
    assert r["status"] == "matched" and r["learner_id"] == l["id"]
    again = school.post("/api/mpesa/simulate/c2b", {"amount_cents": 500000, "bill_ref": "adm 457",
                                                     "trans_id": "SAB123XYZ"})
    assert again["receipt_no"] == r["receipt_no"]  # duplicate callback is a no-op
    assert bal(school, l["id"]) == 700000
    msgs = school.get("/api/messages", params={"kind": "receipt"})["items"]
    assert any("Balance KES 7,000" in m["body"] for m in msgs)


def test_c2b_callback_endpoint_requires_token(client, school):
    body = {"TransID": "QWE1", "TransAmount": "100", "BusinessShortCode": school.paybill, "BillRefNumber": "X"}
    assert client.post("/api/mpesa/c2b/confirmation", json=body).status_code == 403
    ok = client.post("/api/mpesa/c2b/confirmation?token=dev-callback-token", json=body)
    assert ok.json()["ResultCode"] == 0


def test_unmatched_payment_gets_suggestions_and_can_be_assigned(school):
    school.fee_structure()
    phone = "0722000111"
    l = school.learner("B100", first="Wanjiru", last="Kamau", guardian_phone=phone)
    school.learner("B200", first="Juma", last="Mwangi")
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    r = school.post("/api/mpesa/simulate/c2b", {"amount_cents": 300000, "bill_ref": "B1000", "phone": "254722000111",
                                                 "first_name": "PETER", "last_name": "KAMAU"})
    assert r["status"] == "unmatched"
    queue = school.get("/api/finance/unmatched")
    item = next(q for q in queue if q["receipt_no"] == r["receipt_no"])
    top = item["suggestions"][0]
    assert top["learner_id"] == l["id"]
    assert any("guardian's registered phone" in why for why in top["reasons"])
    school.post(f"/api/finance/payments/{item['id']}/assign", {"learner_id": l["id"], "from_suggestion": True})
    assert bal(school, l["id"]) == 900000
    # ledger still balances after suspense release
    tb = school.get("/api/finance/books/trial-balance")
    assert tb["total_debit_cents"] == tb["total_credit_cents"]


def test_allocation_pays_arrears_first_then_vote_head_priority(school):
    school.fee_structure()
    l = school.learner("C1")
    vh = school.vote_heads()
    school.post("/api/finance/invoices", {"learner_id": l["id"], "kind": "opening_balance",
                                         "lines": [{"description": "Balance b/f", "amount_cents": 50000}]})
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    p = school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 150000, "method": "cash"})
    detail = school.get(f"/api/finance/payments/{p['id']}")
    allocs = {a["vote_head"]: a["amount_cents"] for a in detail["allocations"]}
    assert allocs["Balance brought forward"] == 50000
    assert allocs[vh["TUI"]["name"]] == 100000  # tuition (priority 10) before activity


def test_void_and_refund_with_audit_and_balanced_books(school):
    school.fee_structure(tuition=100000, activity=0)
    l = school.learner("D1")
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    p = school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 150000, "method": "cheque",
                                              "reference": "CHQ001"})
    assert bal(school, l["id"]) == -50000  # overpayment = credit
    school.post("/api/finance/refunds", {"learner_id": l["id"], "amount_cents": 50000, "method": "cash",
                                         "reason": "Overpaid"})
    assert bal(school, l["id"]) == 0
    school.post("/api/finance/refunds", {"learner_id": l["id"], "amount_cents": 1, "method": "cash",
                                         "reason": "No credit"}, expect=422)
    school.post(f"/api/finance/payments/{p['id']}/void", {"reason": "Cheque bounced"})
    assert bal(school, l["id"]) == 100000 + 50000  # refund stands; original receipt gone
    actions = [a["action"] for a in school.get("/api/audit")]
    assert "payment.voided" in actions and "payment.refunded" in actions
    tb = school.get("/api/finance/books/trial-balance")
    assert tb["total_debit_cents"] == tb["total_credit_cents"]


def test_duplicate_reference_rejected_and_in_kind_needs_description(school):
    l = school.learner("E1")
    school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 1000, "method": "bank",
                                          "reference": "FT123"})
    school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 1000, "method": "bank",
                                          "reference": "FT123"}, expect=409)
    school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 1000, "method": "in_kind"}, expect=422)
    school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 450000, "method": "in_kind",
                                          "in_kind_description": "2 bags of maize"})


def test_stk_push_simulated_end_to_end(school):
    school.fee_structure()
    l = school.learner("F1")
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    r = school.post("/api/mpesa/stk", {"learner_id": l["id"], "phone": "0712345678", "amount_cents": 10000})
    cid = r["checkout_request_id"]
    assert school.get(f"/api/mpesa/stk/{cid}")["status"] == "pending"
    done = school.post(f"/api/mpesa/simulate/stk/{cid}")
    assert done["status"] == "success" and done["receipt_no"]
    assert bal(school, l["id"]) == 1200000 - 10000


def test_statement_import_skips_duplicates(school):
    l = school.learner("G1")
    csv_text = ("Some Bank Ltd statement\n\nReceipt No.,Completion Time,Details,Paid In\n"
                "RK1,2026-12-01 10:00:00,G1,5000\nRK2,2026-12-02 10:00:00,unknown,2500\n")
    files = {"file": ("statement.csv", csv_text, "text/csv")}
    r = school.post("/api/finance/statements/import", data={"method": "mpesa", "dry_run": "false"}, files=files)
    assert r["new"] == 2 and r["matched"] == 1 and r["unmatched"] == 1
    files = {"file": ("statement.csv", csv_text, "text/csv")}
    r2 = school.post("/api/finance/statements/import", data={"method": "mpesa", "dry_run": "false"}, files=files)
    assert r2["duplicates"] == 2 and r2["new"] == 0
    assert bal(school, l["id"]) == -500000


def test_arrears_ageing_plan_and_reminders(school):
    school.fee_structure()
    l = school.learner("H1")
    school.post("/api/finance/invoices", {"learner_id": l["id"], "kind": "opening_balance",
                                         "lines": [{"description": "2025 balance", "amount_cents": 300000}]})
    rep = school.get("/api/finance/arrears")
    row = next(r for r in rep["items"] if r["learner_id"] == l["id"])
    assert row["balance_cents"] == 300000
    school.post("/api/finance/plans", {"learner_id": l["id"],
                                       "instalments": [{"due_on": "2020-01-01", "amount_cents": 100000},
                                                       {"due_on": "2099-01-01", "amount_cents": 200000}]})
    row = next(r for r in school.get("/api/finance/arrears")["items"] if r["learner_id"] == l["id"])
    assert row["plan"]["on_track"] is False
    school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 100000, "method": "cash"})
    row = next(r for r in school.get("/api/finance/arrears")["items"] if r["learner_id"] == l["id"])
    assert row["plan"]["on_track"] is True and row["cleared"] is True
    rem = school.post("/api/finance/reminders", {"learner_ids": [l["id"]], "dry_run": True})
    assert rem["messages"] == 1 and rem["cost_cents"] > 0 and "KES 2,000" in rem["preview"][0]["text"]


def test_tenant_isolation(client):
    a, b = School(client), School(client)
    la = a.learner("ISO1")
    r = client.get(f"/api/learners/{la['id']}", headers=b.h)
    assert r.status_code == 404
    assert all(x["id"] != la["id"] for x in b.get("/api/learners")["items"])


def test_role_permissions(client, school):
    school.post("/api/setup/staff", {"full_name": "Tea Cher", "phone": "0733000001", "role": "teacher",
                                     "password": "password123"})
    t = client.post("/api/auth/login", json={"identifier": "0733000001", "password": "password123"}).json()
    h = {"Authorization": f"Bearer {t['token']}"}
    assert client.get("/api/finance/payments", headers=h).status_code == 403
    assert client.get("/api/learners", headers=h).status_code == 200


def test_suggestions_read_letter_o_as_zero_and_grade_hints(school):
    l = school.learner("1005", first="Sifa", last="Mwangi")
    r = school.post("/api/mpesa/simulate/c2b", {"amount_cents": 1000, "bill_ref": "1O05"})
    item = next(q for q in school.get("/api/finance/unmatched") if q["receipt_no"] == r["receipt_no"])
    assert item["suggestions"][0]["learner_id"] == l["id"] and item["suggestions"][0]["confidence"] >= 70
