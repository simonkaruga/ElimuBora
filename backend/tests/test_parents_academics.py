from app.config import get_settings
from tests.conftest import School


def test_parent_otp_login_sees_only_own_children_and_pays(client, school):
    school.fee_structure()
    mine = school.learner("P1", first="Zawadi", guardian_phone="0798000123")
    school.learner("P2", first="Other")
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    r = client.post("/api/auth/otp/request", json={"phone": "+254 798 000 123"}).json()
    assert r["sent"] and r["debug_code"]
    assert client.post("/api/auth/otp/verify", json={"phone": "0798000123", "code": "000000"}).status_code == 400
    s = client.post("/api/auth/otp/verify", json={"phone": "0798000123", "code": r["debug_code"]}).json()
    h = {"Authorization": f"Bearer {s['token']}"}
    kids = client.get("/api/parent/children", headers=h).json()["children"]
    assert [k["id"] for k in kids] == [mine["id"]] and kids[0]["balance_cents"] == 1200000
    other = [x for x in school.get("/api/learners")["items"] if x["admission_no"] == "P2"][0]
    assert client.get(f"/api/parent/children/{other['id']}/statement", headers=h).status_code == 404
    pay = client.post("/api/parent/pay", json={"learner_id": mine["id"], "amount_cents": 10000}, headers=h).json()
    done = client.post(f"/api/mpesa/simulate/stk/{pay['checkout_request_id']}", headers=h).json()
    assert done["status"] == "success"
    assert client.get("/api/parent/children", headers=h).json()["children"][0]["balance_cents"] == 1190000
    assert client.get("/api/finance/payments", headers=h).status_code == 403


def test_parent_with_children_in_two_schools_picks_school(client):
    a, b = School(client), School(client)
    a.learner("M1", guardian_phone="0799111222")
    b.learner("M1", guardian_phone="0799111222")
    code = client.post("/api/auth/otp/request", json={"phone": "0799111222"}).json()["debug_code"]
    s = client.post("/api/auth/otp/verify", json={"phone": "0799111222", "code": code}).json()
    assert "token" not in s and len(s["memberships"]) == 2
    pick = client.post(f"/api/auth/use/{s['memberships'][1]['membership_id']}",
                       headers={"Authorization": f"Bearer {s['pick_token']}"}).json()
    h = {"Authorization": f"Bearer {pick['token']}"}
    assert len(client.get("/api/parent/children", headers=h).json()["children"]) == 1
    # a pick token alone cannot read school data
    assert client.get("/api/parent/children", headers={"Authorization": f"Bearer {s['pick_token']}"}).status_code == 403


def test_unknown_phone_gets_no_code(client):
    r = client.post("/api/auth/otp/request", json={"phone": "0700999888"}).json()
    assert "debug_code" not in r


def test_ussd_balance(client, school):
    school.fee_structure()
    school.learner("U1", first="Neema", guardian_phone="0788000777")
    school.post("/api/finance/invoices/generate", {"term_id": school.term()["id"]})
    r = client.post(f"/api/ussd?token={get_settings().inbound_sms_token}",
                    data={"phoneNumber": "+254788000777", "text": "1", "sessionId": "x", "serviceCode": "*384#"})
    assert r.text.startswith("END") and "Neema" in r.text and "KES 12,000" in r.text


def test_attendance_with_absence_sms(school):
    s = school.stream()
    a = school.learner("T1")
    b = school.learner("T2", first="Kip")
    from datetime import date
    r = school.post("/api/attendance", {"stream_id": s["id"], "day": date.today().isoformat(), "marks": [
        {"learner_id": a["id"], "status": "present"}, {"learner_id": b["id"], "status": "absent"}]})
    assert r["absence_sms"] == 1
    r = school.post("/api/attendance", {"stream_id": s["id"], "day": date.today().isoformat(), "marks": [
        {"learner_id": b["id"], "status": "absent"}]})
    assert r["absence_sms"] == 0  # resent offline batch does not SMS twice
    summ = school.get("/api/attendance/summary")
    row = next(x for x in summ["streams"] if x["stream_id"] == s["id"])
    assert row["present"] == 1 and row["absent"] == 1


def test_exam_ranking_analysis_and_report_cards(school):
    g = school.grade("Grade 7")
    term = school.term()
    learners = [school.learner(f"X{i}", first=n) for i, n in enumerate(["Ann", "Ben", "Cy"])]
    subjects = {s["code"]: s for s in school.get("/api/setup/subjects")}
    cbe = next(x for x in school.get("/api/setup/grading-schemes") if x["kind"] == "cbe")
    exam = school.post("/api/academics/exams", {"term_id": term["id"], "grade_id": g["id"],
                                               "grading_scheme_id": cbe["id"], "name": "End term"})
    scores = {"MAT": [92, 60, 60], "ENG": [80, 70, 40]}
    for code, vals in scores.items():
        school.put(f"/api/academics/exams/{exam['id']}/marks", {"subject_id": subjects[code]["id"], "marks": [
            {"learner_id": l["id"], "score": v} for l, v in zip(learners, vals)]})
    an = school.get(f"/api/academics/exams/{exam['id']}/analysis")
    ranks = {r["name"].split()[0]: r["rank"] for r in an["learners"]}
    assert ranks == {"Ann": 1, "Ben": 2, "Cy": 3}
    assert an["learners"][0]["subjects"]["MAT"]["grade"] == "EE1"
    # CBE task
    rub = next(r for r in school.get("/api/setup/rubrics") if r["name"].startswith("CBE 4"))
    task = school.post("/api/academics/tasks", {"term_id": term["id"], "grade_id": g["id"],
                                               "subject_id": subjects["ISC"]["id"], "scheme_id": rub["id"],
                                               "name": "Mixtures practical"})
    ee = next(lv for lv in rub["levels"] if lv["code"] == "EE")
    school.put(f"/api/academics/tasks/{task['id']}/results", {"results": [
        {"learner_id": learners[0]["id"], "rubric_level_id": ee["id"]}]})
    school.post("/api/academics/report-cards/generate", {"term_id": term["id"], "grade_id": g["id"],
                                                         "exam_id": exam["id"]})
    cards = school.get("/api/academics/report-cards", params={"term_id": term["id"], "grade_id": g["id"]})
    ann = next(c for c in cards if c["learner_id"] == learners[0]["id"])
    assert ann["data"]["exam"]["rank"] == 1 and ann["data"]["cbe"][0]["level"] == "EE"
    assert ann["teacher_comment"].startswith("Ann")
    school.post("/api/academics/report-cards/publish", {"term_id": term["id"], "grade_id": g["id"]}, expect=409)
    for c in cards:
        school.patch(f"/api/academics/report-cards/{c['id']}", {"approve": True})
    pub = school.post("/api/academics/report-cards/publish", {"term_id": term["id"], "grade_id": g["id"]})
    assert pub["published"] == 3


def test_kemis_report_flags_bad_and_duplicate_ids(school):
    school.learner("K1", upi="ABC123", birth_cert_no="1234567", dob="2013-03-01", assessment_no="KN1")
    school.learner("K2", upi="ABC123", birth_cert_no="12AB", dob="2013-03-01")
    school.learner("K3", dob="2000-01-01")
    rep = school.get("/api/compliance/kemis/report")
    by = {r["admission_no"]: [i["problem"] for i in r["issues"]] for r in rep["learners"]}
    assert any("more than one learner" in p for p in by["K1"])
    assert any("digits only" in p for p in by["K2"])
    assert any("Missing UPI" in p for p in by["K3"]) and any("unusual" in p for p in by["K3"])
    csv_text = school.c.get("/api/compliance/kemis/export.csv", headers=school.h).text
    assert csv_text.splitlines()[0].startswith("UIC,UPI")


def test_capitation_tracker(client):
    s = School(client, kind="public")
    for i in range(4):
        s.learner(f"C{i}")
    term = s.term()
    vh = s.vote_heads()
    s.put("/api/compliance/capitation/rates", {"term_id": term["id"], "rates": [
        {"vote_head_id": vh["TUI"]["id"], "amount_per_learner_cents": 500000},
        {"vote_head_id": vh["RMI"]["id"], "amount_per_learner_cents": 100000}]})
    s.post("/api/compliance/capitation/receipts", {"term_id": term["id"], "vote_head_id": vh["TUI"]["id"],
                                                   "amount_cents": 1200000, "received_on": "2026-02-01"})
    cap = s.get("/api/compliance/capitation", params={"term_id": term["id"]})
    assert cap["expected_cents"] == 4 * 600000 and cap["received_cents"] == 1200000
    assert cap["shortfall_cents"] == 1200000 and cap["at_risk_learners"] == 4


def test_excel_import_with_aliases_and_opening_balance(school):
    csv_text = ("Adm No,Student Name,Class,Stream,Parent Phone,Fee Balance,Gender\n"
                "IM1,Akinyi Mary Odhiambo,7,North,0711222333,\"4,500\",Female\n"
                "IM2,Bad Row,Grade 99,,0711222334,,M\n"
                "IM3,Phone Bad,7,North,12345,,M\n")
    files = {"file": ("export.csv", csv_text, "text/csv")}
    dry = school.post("/api/learners/import", data={"dry_run": "true"}, files=files)
    assert dry["created"] == 1 and len(dry["errors"]) == 2
    assert school.get("/api/learners", params={"q": "IM1"})["total"] == 0
    files = {"file": ("export.csv", csv_text, "text/csv")}
    school.post("/api/learners/import", data={"dry_run": "false"}, files=files)
    found = school.get("/api/learners", params={"q": "Akinyi"})["items"][0]
    assert found["stream"] == "North" and found["balance_cents"] == 450000 and found["gender"] == "F"


def test_import_finds_the_header_under_a_letterhead_and_splits_class(school):
    csv_text = ("ST JUDE ACADEMY,,,,\n"
                "Class list - Term 1,,,,\n"
                ",,,,\n"
                "Admission Number,Student Full Name,Class/Stream,Parent/Guardian Phone,Balance (KES)\n"
                "LH1,Baraka Kiprop,7B,0711999001,1200\n"
                "LH2,Neema Achieng,Grade 7 East,0711999002,\n"
                "LH3,No Grade,Grade 99 West,0711999003,\n")
    out = school.post("/api/learners/import", data={"dry_run": "false"},
                      files={"file": ("zeraki.csv", csv_text, "text/csv")})
    assert out["created"] == 2 and [e["row"] for e in out["errors"]] == [7]  # the row number in the file
    a = school.get("/api/learners", params={"q": "Baraka"})["items"][0]
    b = school.get("/api/learners", params={"q": "Neema"})["items"][0]
    assert (a["grade"], a["stream"], a["balance_cents"]) == ("Grade 7", "B", 120000)
    assert (b["grade"], b["stream"]) == ("Grade 7", "East")
    r = school.c.get("/api/learners/import-template.xlsx", headers=school.h)
    assert r.status_code == 200 and r.content[:2] == b"PK"


def test_dashboard_and_export(school):
    school.fee_structure()
    school.learner("Z1")
    d = school.get("/api/dashboard")
    assert d["learners"] == 1 and len(d["collections_trend"]) == 30
    r = school.c.get("/api/export/all.zip", headers=school.h)
    assert r.status_code == 200 and r.content[:2] == b"PK"
