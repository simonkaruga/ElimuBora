"""Phase 8: blocks in the timetable, cover for absent teachers, pocket money by M-Pesa, bus check-in."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pytest

from app.db import SessionLocal
from app.models import Message, Payment, StkRequest, TimetableLesson, WalletTxn
from app.routers import cover as cover_mod
from app.services import mpesa
from app.services import timetable as tt
from tests.conftest import School, unique_phone
from tests.test_phase4 import learner_login, parent_session
from tests.test_phase7 import bell, check_rules, code, staff, subjects


def texts(phone, kind=None):
    with SessionLocal() as db:
        q = db.query(Message).filter(Message.to_phone == "254" + phone[1:]).order_by(Message.id)
        return [m.body for m in q if kind is None or m.kind == kind]


# ================================================================== blocks: the solver

def test_solver_places_option_blocks_of_a_senior_school():
    """Grades 10 to 12, four classes each. Every grade has three option blocks (all four classes, five subjects at
    once) and a joint games lesson for two pairs of classes; the rest are ordinary lessons, 40 a week."""
    units, load, teacher = [], 0, 1000
    bells = {c: bell("senior") for c in range(12)}
    lab = {1: 500, 2: 501}
    for g in range(3):
        classes = tuple(range(g * 4, g * 4 + 4))
        for b in range(3):  # 3 blocks x 5 lessons
            load += 1
            who = tuple(range(teacher, teacher + 5))
            teacher += 5
            rooms = (lab[1], lab[2]) if b < 2 else ()
            units += [tt.Unit(classes, load, who, rooms, 2)] + [tt.Unit(classes, load, who, rooms)] * 3
        for pair in (classes[:2], classes[2:]):  # games
            load += 1
            units += [tt.Unit(pair, load, (900 + g,), (600,))] * 2
        for subj in range(5):  # 23 ordinary lessons
            n = 5 if subj < 4 else 3
            for c in classes:
                load += 1
                units += [tt.Unit((c,), load, (2000 + g * 10 + subj,))] * n
    p = tt.Problem(bells, units)
    placed = tt.solve(p, seed=3)
    check_rules(p, placed)
    assert len(placed) == len(units)


# ================================================================== blocks: through the API

def block_school(school, client):
    """Two Grade 10 classes: maths on their own, games together, and an option block of three subjects."""
    s = subjects(school)
    a, b = school.stream("Grade 10", "East"), school.stream("Grade 10", "West")
    codes = list(s)
    t = {n: staff(school, client, n) for n in ("Asha Maths", "Ben Games", "Cate Physics", "Dan History", "Eve Art")}
    ids = {k: v[0] for k, v in t.items()}
    school.put("/api/timetable/bells", [bell("senior")])
    lab = school.post("/api/timetable/rooms", {"name": "Laboratory"})
    for st in (a, b):
        school.put(f"/api/timetable/loads/{st['id']}", [
            {"subject_id": s[codes[0]], "teacher_id": ids["Asha Maths"], "lessons": 5}])
    games = school.post("/api/timetable/blocks", {"name": "Games", "stream_ids": [a["id"], b["id"]], "lessons": 2,
                                                  "options": [{"subject_id": s[codes[1]],
                                                               "teacher_id": ids["Ben Games"]}]})
    opt = school.post("/api/timetable/blocks", {
        "name": "Option A", "stream_ids": [a["id"], b["id"]], "lessons": 4, "doubles": 1, "options": [
            {"subject_id": s[codes[2]], "teacher_id": ids["Cate Physics"], "room_id": lab["id"]},
            {"subject_id": s[codes[3]], "teacher_id": ids["Dan History"]},
            {"subject_id": s[codes[4]], "teacher_id": ids["Eve Art"]}]})
    return s, codes, a, b, t, ids, lab, games, opt


def test_blocks_are_generated_and_move_whole(school, client):
    s, codes, a, b, t, ids, lab, games, opt = block_school(school, client)
    chk = school.get("/api/timetable/check")
    assert not [p for p in chk["problems"] if p["level"] == "error"] and chk["lessons"] == 16
    g = school.post("/api/timetable/generate", {"name": "T"})
    assert g["placed"] == g["lessons"] == 16 and g["missing"] == []
    assert school.get("/api/timetable")[0]["lessons"] == 16  # a block counts once
    table = school.get(f"/api/timetable/{g['id']}")
    slots = defaultdict(list)
    for x in table["lessons"]:
        if x["block_id"] == opt["id"]:
            slots[(x["day"], x["period"])].append((x["stream_id"], x["teacher_id"]))
    assert len(slots) == 4
    for rows in slots.values():  # both classes, all three teachers, at the same time
        assert len(rows) == 6 and {r[0] for r in rows} == {a["id"], b["id"]} and len({r[1] for r in rows}) == 3

    # moving a block takes every class and option with it
    x = next(x for x in table["lessons"] if x["block_id"] == games["id"])
    opts = school.get(f"/api/timetable/{g['id']}/lessons/{x['id']}/options")
    free = next(o for o in opts if o["state"] == "free")
    school.patch(f"/api/timetable/{g['id']}/lessons/{x['id']}", {"day": free["day"], "period": free["period"]})
    after = school.get(f"/api/timetable/{g['id']}")["lessons"]
    there = [y for y in after if y["block_id"] == games["id"] and (y["day"], y["period"]) == (free["day"],
                                                                                             free["period"])]
    assert {y["stream_id"] for y in there} == {a["id"], b["id"]}
    # a swap with one class's ordinary lesson: the lesson goes where the block was, unless the teacher is taken
    swap = next(o for o in school.get(f"/api/timetable/{g['id']}/lessons/{x['id']}/options") if o["state"] == "swap")
    school.patch(f"/api/timetable/{g['id']}/lessons/{x['id']}", {"day": swap["day"], "period": swap["period"]})
    after = school.get(f"/api/timetable/{g['id']}")["lessons"]
    single = defaultdict(set)
    for y in after:  # still nobody in two places
        single[("c", y["stream_id"], y["day"], y["period"])].add(y["block_id"] or -y["id"])
        single[("t", y["teacher_id"], y["day"], y["period"])].add(y["block_id"] or -y["id"])
    assert all(len(v) == 1 for v in single.values())

    # a teacher already in the block at that time cannot take a second option of it
    phys = next(y for y in after if y["block_id"] == opt["id"] and y["teacher_id"] == ids["Cate Physics"])
    assert code(school, "PATCH", f"/api/timetable/{g['id']}/lessons/{phys['id']}",
                json={"teacher_id": ids["Dan History"]}) == 409
    busy = {y["teacher_id"] for y in after if (y["day"], y["period"]) == (phys["day"], phys["period"])}
    if ids["Ben Games"] not in busy:
        school.patch(f"/api/timetable/{g['id']}/lessons/{phys['id']}", {"teacher_id": ids["Ben Games"]})
        both = [y for y in school.get(f"/api/timetable/{g['id']}")["lessons"] if y["teacher_id"] == ids["Ben Games"]
                and (y["day"], y["period"]) == (phys["day"], phys["period"])]
        assert len(both) == 2  # the option changed for both classes

    # lock the block, make a new timetable: it stays
    school.patch(f"/api/timetable/{g['id']}/lessons/{x['id']}", {"locked": True})
    g2 = school.post("/api/timetable/generate", {"name": "T2", "keep_locked_from": g["id"]})
    assert g2["placed"] == 16 and g2["locks_dropped"] == 0
    kept = [y for y in school.get(f"/api/timetable/{g2['id']}")["lessons"] if y["locked"]]
    assert {(y["stream_id"], y["day"], y["period"]) for y in kept} == {
        (st["id"], swap["day"], swap["period"]) for st in (a, b)}

    # take it out and place it again
    r = school.c.delete(f"/api/timetable/{g2['id']}/lessons/{kept[0]['id']}", headers=school.h)
    assert r.status_code == 200
    miss = school.get(f"/api/timetable/{g2['id']}")["missing"]
    assert [(m["block_id"], m["lessons"], sorted(m["stream_ids"])) for m in miss] == [
        (games["id"], 1, sorted([a["id"], b["id"]]))]
    o = next(o for o in school.get(f"/api/timetable/{g2['id']}/options?block_id={games['id']}")
             if o["state"] == "free")
    school.post(f"/api/timetable/{g2['id']}/lessons", {"block_id": games["id"], "day": o["day"],
                                                       "period": o["period"]})
    assert school.get(f"/api/timetable/{g2['id']}")["missing"] == []


def test_block_rules(school, client):
    s, codes, a, b, t, ids, lab, games, opt = block_school(school, client)
    base = {"name": "X", "stream_ids": [a["id"], b["id"]], "lessons": 1}
    one = {"subject_id": s[codes[0]], "teacher_id": ids["Asha Maths"]}
    two = {"subject_id": s[codes[1]], "teacher_id": ids["Asha Maths"]}
    school.post("/api/timetable/blocks", {**base, "options": [one, two]}, expect=422)  # one teacher, two options
    school.post("/api/timetable/blocks", {**base, "stream_ids": [a["id"]], "options": [one]}, expect=422)
    school.put("/api/timetable/bells", [bell("senior"), bell("primary")])
    g3 = school.stream("Grade 3", "East")
    school.post("/api/timetable/blocks", {**base, "stream_ids": [a["id"], g3["id"]], "options": [one]}, expect=422)
    other = School(client)
    other.post("/api/timetable/blocks", {**base, "options": [one]}, expect=404)
    assert code(other, "DELETE", f"/api/timetable/blocks/{opt['id']}") == 404
    assert code(t["Asha Maths"][1], "POST", "/api/timetable/blocks", json={**base, "options": [one]}) == 403
    # a deleted block stays in the timetable already made
    g = school.post("/api/timetable/generate", {"name": "T"})
    n = len(school.get(f"/api/timetable/{g['id']}")["lessons"])
    assert code(school, "DELETE", f"/api/timetable/blocks/{games['id']}") == 200
    assert len(school.get(f"/api/timetable/{g['id']}")["lessons"]) == n


def test_learners_see_the_option_they_chose(school, client):
    s, codes, a, b, t, ids, lab, games, opt = block_school(school, client)
    phone = unique_phone()
    l = school.learner("S1", grade="Grade 10", guardian_phone=phone)
    l2 = school.learner("S2", grade="Grade 10")
    other = school.learner("S3", grade="Grade 7")
    g = school.post("/api/timetable/generate", {"name": "T"})
    school.post(f"/api/timetable/{g['id']}/publish")
    hist = opt["options"][1]
    saved = school.put(f"/api/timetable/blocks/{opt['id']}/learners", {"choices": {l["id"]: hist["id"]}})
    assert [o["learners"] for o in saved["options"]] == [0, 1, 0]
    assert code(school, "PUT", f"/api/timetable/blocks/{opt['id']}/learners",
                json={"choices": {other["id"]: hist["id"]}}) == 422
    who = {x["id"]: x["option_id"] for x in school.get(f"/api/timetable/blocks/{opt['id']}/learners")}
    assert who == {l["id"]: hist["id"], l2["id"]: None}

    def options(session, path):
        return [x["option_id"] for x in session.get(path)["timetable"]["lessons"] if x["block_id"] == opt["id"]]

    me, _, _ = learner_login(school, client, l)
    assert options(me, "/api/timetable/my") == [hist["id"]] * 4
    assert options(parent_session(client, phone), f"/api/timetable/child/{l['id']}") == [hist["id"]] * 4
    me2, _, _ = learner_login(school, client, l2)
    assert len(options(me2, "/api/timetable/my")) == 12  # nothing chosen: all three options

    # saving the block again keeps the choice; changing that option to another subject drops it
    body = {"name": "Option A", "stream_ids": opt["stream_ids"], "lessons": 4, "doubles": 1,
            "options": [{k: o[k] for k in ("id", "subject_id", "teacher_id", "room_id")} for o in opt["options"]]}
    assert school.put(f"/api/timetable/blocks/{opt['id']}", body)["options"][1]["learners"] == 1
    body["options"][1]["subject_id"] = s[codes[5]]
    assert school.put(f"/api/timetable/blocks/{opt['id']}", body)["options"][1]["learners"] == 0


# ================================================================== cover

def next_weekday(n: int):
    d = cover_mod.today() + timedelta(days=1)
    while d.weekday() != n:
        d += timedelta(days=1)
    return d


@pytest.fixture
def covered(school, client):
    """Grade 7 East and West; Asha teaches maths, Ben science in both; Cate teaches English to West only. Everything
    is on known periods so each test can say who is free."""
    s = subjects(school)
    a, b = school.stream("Grade 7", "East"), school.stream("Grade 7", "West")
    t = {n: staff(school, client, n) for n in ("Asha", "Ben", "Cate")}
    school.put("/api/timetable/bells", [bell("junior")])
    rows = {a["id"]: [("MAT", "Asha"), ("ISC", "Ben")], b["id"]: [("MAT", "Asha"), ("ISC", "Ben"), ("ENG", "Cate")]}
    for sid, subs in rows.items():
        school.put(f"/api/timetable/loads/{sid}", [{"subject_id": s[c], "teacher_id": t[n][0], "lessons": 1}
                                                   for c, n in subs])
    g = school.post("/api/timetable/generate", {"name": "T"})
    want = {(a["id"], s["MAT"]): 0, (a["id"], s["ISC"]): 1, (b["id"], s["MAT"]): 1, (b["id"], s["ISC"]): 0,
            (b["id"], s["ENG"]): 3}
    with SessionLocal() as db:  # all on Tuesday: Asha P1 East, P2 West; Ben P1 West, P2 East; Cate after break West
        for x in db.query(TimetableLesson).filter(TimetableLesson.timetable_id == g["id"]):
            x.day, x.period = 1, want[(x.stream_id, x.subject_id)]
        db.commit()
    school.post(f"/api/timetable/{g['id']}/publish")
    return school, client, t, a, b


def test_cover_from_absence_to_sms(covered):
    school, client, t, a, b = covered
    asha, ben, cate = (t[n][0] for n in ("Asha", "Ben", "Cate"))
    tue = next_weekday(1).isoformat()
    ab = school.post("/api/timetable/absences", {"user_id": asha, "start_date": tue, "end_date": tue,
                                                 "reason": "Workshop"})
    d = school.get(f"/api/timetable/cover?day={tue}")
    assert [x["classes"] for x in d["lessons"]] == ["Grade 7 East", "Grade 7 West"]
    first, second = d["lessons"]
    assert [x["id"] for x in first["free"] if x["auto"]] == [cate]  # Ben is teaching; the director does not teach
    assert "teaches this class" in second["free"][0]["why"]
    put = {"day": tue, "absent_id": asha, "start": first["start"]}
    assert code(school, "PUT", "/api/timetable/cover", json={**put, "cover_id": ben}) == 409
    assert code(school, "PUT", "/api/timetable/cover", json={**put, "cover_id": asha}) == 409
    assert code(school, "PUT", "/api/timetable/cover", json=put) == 422  # neither a teacher nor work
    r = school.post("/api/timetable/cover/fill", {"day": tue})
    assert r["filled"] == 2 and all(x["cover"]["cover_id"] == cate for x in r["lessons"])
    n = school.post("/api/timetable/cover/notify", {"day": tue})
    assert n["sent"] == 1 and n["failed"] == []
    cate_tok = t["Cate"][1]
    assert [c["absent"] for c in cate_tok.get("/api/timetable/cover/my")] == ["Asha", "Asha"]
    assert code(cate_tok, "GET", f"/api/timetable/cover?day={tue}") == 403
    assert school.post("/api/timetable/cover/notify", {"day": tue})["sent"] == 0  # nobody is told twice
    phone = next(s["phone"] for s in school.get("/api/setup/staff") if s["full_name"] == "Cate")
    got = texts("0" + phone[3:], "cover")
    assert len(got) == 1 and "Grade 7 East Mathematics" in got[0] and "Grade 7 West Mathematics" in got[0]

    # leave the class with work instead: Cate is told she is not needed
    school.put("/api/timetable/cover", {**put, "note": "Exercise 4 in the library"})
    assert "no longer need to cover Grade 7 East" in texts("0" + phone[3:], "cover")[-1]

    # Cate falls ill too: the cover she has is flagged
    school.post("/api/timetable/absences", {"user_id": cate, "start_date": tue, "end_date": tue})
    d = school.get(f"/api/timetable/cover?day={tue}")
    assert "away" in d["lessons"][1]["cover"]["problem"]

    # Asha comes after all: the cover is listed as not needed, and can be cleared
    assert code(school, "DELETE", f"/api/timetable/absences/{ab['id']}") == 200
    d = school.get(f"/api/timetable/cover?day={tue}")
    assert [x["absent"] for x in d["lessons"]] == ["Cate"] and len(d["not_needed"]) == 2
    for c in d["not_needed"]:
        assert code(school, "DELETE", f"/api/timetable/cover/{c['id']}") == 200
    assert cate_tok.get("/api/timetable/cover/my") == []
    assert code(School(client), "DELETE", f"/api/timetable/absences/{ab['id']}") == 404


def test_cover_part_day_leave_and_limits(covered):
    school, client, t, a, b = covered
    asha, ben, cate = (t[n][0] for n in ("Asha", "Ben", "Cate"))
    day = next_weekday(1)
    iso = day.isoformat()
    p1 = bell("junior")["periods"][0]
    # away for the first lesson only
    ab = school.post("/api/timetable/absences", {"user_id": asha, "start_date": iso, "end_date": iso,
                                                 "start": "08:00", "end": p1["end"]})
    d = school.get(f"/api/timetable/cover?day={iso}")
    assert [x["start"] for x in d["lessons"]] == [p1["start"]]
    assert code(school, "DELETE", f"/api/timetable/absences/{ab['id']}") == 200
    # approved leave counts by itself
    prof = school.post("/api/hr/staff", {"full_name": "Asha", "user_id": asha, "basic_salary_cents": 3000000})
    lt = next(x for x in school.get("/api/hr/leave-types") if x["days_per_year"] >= 5)
    lv = school.post("/api/hr/leave", {"staff_id": prof["id"], "leave_type_id": lt["id"], "start_date": iso,
                                       "end_date": iso, "reason": "Family"})
    assert school.get(f"/api/timetable/cover?day={iso}")["lessons"] == []  # not approved yet
    school.post(f"/api/hr/leave/{lv['id']}/decide", {"decision": "approved"})
    d = school.get(f"/api/timetable/cover?day={iso}")
    assert len(d["lessons"]) == 2 and d["absences"][0]["source"] == "leave"
    # Cate may only teach two lessons a day: one of her own and one cover
    school.put(f"/api/timetable/teachers/{cate}", {"max_per_day": 2, "unavailable": []})
    assert school.post("/api/timetable/cover/fill", {"day": iso})["filled"] == 1
    # the day before has no such lessons, and past days are closed
    assert school.get(f"/api/timetable/cover?day={(day - timedelta(days=1)).isoformat()}")["lessons"] == []
    past = (cover_mod.today() - timedelta(days=1)).isoformat()
    assert code(school, "POST", "/api/timetable/cover/fill", json={"day": past}) == 422


# ================================================================== pocket money by M-Pesa

def books(school):
    w = school.get("/api/ops/wallets")
    assert w["total_held_cents"] == w["ledger_cents"]
    return w["total_held_cents"]


def test_parent_tops_up_pocket_money(school, client):
    phone = unique_phone()
    l = school.learner("W1", guardian_phone=phone)
    parent = parent_session(client, phone)
    r = parent.post(f"/api/parent/children/{l['id']}/wallet/topup", {"amount_cents": 50000})
    cid = r["checkout_request_id"]
    assert parent.get(f"/api/parent/pay/{cid}")["status"] == "pending"
    done = parent.post(f"/api/mpesa/simulate/stk/{cid}")
    assert done["status"] == "success" and done["wallet_balance_cents"] == 50000 and done["payment_id"] is None
    parent.post(f"/api/mpesa/simulate/stk/{cid}")  # the result sent again
    assert parent.get(f"/api/parent/children/{l['id']}/wallet")["balance_cents"] == 50000 == books(school)
    assert parent.get("/api/parent/receipts") == []  # not a fee payment
    assert "500 pocket money received" in texts(phone, "wallet")[-1]
    cancelled = parent.post(f"/api/parent/children/{l['id']}/wallet/topup", {"amount_cents": 20000})
    parent.post(f"/api/mpesa/simulate/stk/{cancelled['checkout_request_id']}?success=false")
    assert books(school) == 50000
    stranger = school.learner("W2")
    assert code(parent, "POST", f"/api/parent/children/{stranger['id']}/wallet/topup",
                json={"amount_cents": 1000}) == 404


def callbacks(checkout: str, paybill: str, ref: str):
    """The two messages Safaricom sends for one prompt: its result, and the paybill payment."""
    with SessionLocal() as db:
        req = db.query(StkRequest).filter(StkRequest.checkout_request_id == checkout).one()
        stk = mpesa.simulated_stk_callback(req)
    meta = stk["Body"]["stkCallback"]["CallbackMetadata"]["Item"]
    c2b = {"TransID": meta[1]["Value"], "TransAmount": str(meta[0]["Value"]), "BusinessShortCode": paybill,
           "BillRefNumber": ref, "MSISDN": "254700111222", "TransTime": "20260601101500", "FirstName": "A"}
    return stk, c2b


@pytest.mark.parametrize("order", ["stk first", "paybill first"])
@pytest.mark.parametrize("ref", ["PMW5", "W5", "garbled"])
def test_one_mpesa_payment_counts_once(school, client, order, ref):
    """However the paybill message reads and whichever comes first, the money is pocket money, once."""
    phone = unique_phone()
    l = school.learner("W5", guardian_phone=phone)
    parent = parent_session(client, phone)
    cid = parent.post(f"/api/parent/children/{l['id']}/wallet/topup", {"amount_cents": 30000})["checkout_request_id"]
    stk, c2b = callbacks(cid, school.paybill, ref)

    def handle(fn, body):
        with SessionLocal() as db:
            fn(db, body)
            db.commit()

    steps = [(mpesa.handle_stk_callback, stk), (mpesa.handle_c2b_confirmation, c2b)]
    for fn, body in steps if order == "stk first" else steps[::-1]:
        handle(fn, body)
    handle(mpesa.handle_c2b_confirmation, c2b)
    assert books(school) == 30000
    assert parent.get(f"/api/parent/pay/{cid}")["status"] == "success"
    with SessionLocal() as db:
        assert db.query(WalletTxn).filter(WalletTxn.learner_id == l["id"]).count() == 1
        live = db.query(Payment).filter(Payment.reference == c2b["TransID"], Payment.status != "voided").count()
        assert live == 0
    assert school.get(f"/api/learners/{l['id']}/statement")["balance_cents"] == 0


def test_paybill_account_pm_is_pocket_money(school):
    l = school.learner("ADM/77")
    r = school.post("/api/mpesa/simulate/c2b", {"amount_cents": 15000, "bill_ref": "pm adm/77"})
    assert r["status"] == "pocket_money" and books(school) == 15000
    # a school whose admission numbers start with PM still gets fees
    pm = school.learner("PM200")
    school.learner("200")
    r = school.post("/api/mpesa/simulate/c2b", {"amount_cents": 15000, "bill_ref": "PM200"})
    assert (r["status"], r["learner_id"]) == ("matched", pm["id"])
    # the office cannot turn a fee receipt into pocket money by typing its code, nor receipt a top-up as fees
    school.post("/api/ops/wallet", {"learner_id": l["id"], "kind": "deposit", "amount_cents": 15000,
                                    "method": "mpesa", "reference": r["trans_id"]}, expect=422)
    top = school.post("/api/mpesa/simulate/c2b", {"amount_cents": 100, "bill_ref": "PMADM/77"})
    school.post("/api/finance/payments", {"learner_id": l["id"], "amount_cents": 100, "method": "mpesa",
                                          "reference": top["trans_id"]}, expect=422)


# ================================================================== bus check-in

@pytest.fixture
def bus(school, client):
    v = school.post("/api/ops/vehicles", {"reg_no": "KDA 001A", "capacity": 10})
    r = school.post("/api/ops/routes", {"name": "Town", "vehicle_id": v["id"], "term_fee_cents": 0, "stops": [
        {"name": "Market", "pickup_time": "06:30"}, {"name": "Bridge", "pickup_time": "06:45"}]})
    kids = []
    for i, (stop, way) in enumerate([(1, "both"), (0, "both"), (0, "morning")]):
        phone = unique_phone()
        l = school.learner(f"B{i}", first=f"Kid{i}", guardian_phone=phone)
        school.post("/api/ops/routes/assign", {"learner_id": l["id"], "route_id": r["id"],
                                               "stop_id": r["stops"][stop]["id"], "direction": way})
        kids.append((l["id"], phone))
    day = cover_mod.today().isoformat()

    def check(who, kid, event, direction="morning", expect=200, **kw):
        return who.post("/api/ops/bus/check", {"route_id": r["id"], "direction": direction, "day": day,
                                               "learner_id": kid[0], "event": event, **kw}, expect=expect)
    return school, client, r, kids, day, check


def test_bus_morning_and_evening(bus):
    school, client, r, kids, day, check = bus
    _, assistant, _ = staff(school, client, "Bus Assistant", role="staff")
    trip = assistant.get(f"/api/ops/bus/{r['id']}/morning")
    assert [x["name"].split()[0] for x in trip["learners"]] == ["Kid1", "Kid2", "Kid0"]  # in pick-up order
    assert check(assistant, kids[0], "boarded") ["texted"]
    again = check(assistant, kids[0], "boarded")
    assert again["state"] == "boarded" and not again["texted"]
    assert "Kid0 got on the Town bus (KDA 001A)" in texts(kids[0][1], "bus")[0] and len(texts(kids[0][1], "bus")) == 1
    check(assistant, kids[0], "missed", expect=409)
    # a phone that was offline: recorded at the real time, too late to text
    late = check(assistant, kids[1], "boarded", at=(datetime.now(timezone.utc) - timedelta(hours=3)).isoformat())
    assert late["state"] == "boarded" and not late["texted"]
    body = {"route_id": r["id"], "direction": "morning", "day": day}
    assert "Kid2" in school.post("/api/ops/bus/finish", body, expect=409)["detail"]
    done = assistant.post("/api/ops/bus/finish", {**body, "mark_missed": True})
    assert done["finished_at"] and [x["state"] for x in done["learners"]] == ["dropped", "missed", "dropped"]
    assert "was not on the Town bus" in texts(kids[2][1], "bus")[-1]
    assert len(texts(kids[0][1], "bus")) == 1  # arrival is off unless the school turns it on

    # home: only the two who ride both ways; the bus cannot be closed with a child on it
    trip = assistant.get(f"/api/ops/bus/{r['id']}/evening")
    assert [x["name"].split()[0] for x in trip["learners"]] == ["Kid0", "Kid1"]
    for k in kids[:2]:
        check(assistant, k, "boarded", "evening")
    check(assistant, kids[0], "dropped", "evening")
    ev = {**body, "direction": "evening"}
    assert "Kid1" in school.post("/api/ops/bus/finish", {**ev, "mark_missed": True}, expect=409)["detail"]
    check(assistant, kids[1], "dropped", "evening")
    assistant.post("/api/ops/bus/finish", ev)
    assert "got off the Town bus (KDA 001A) at Bridge" in texts(kids[0][1], "bus")[-1]
    over = school.get("/api/ops/bus")["routes"][0]
    assert over["morning"]["missed"] == 1 and over["evening"]["dropped"] == 2

    parent = parent_session(client, kids[0][1])
    mine = parent.get(f"/api/parent/children/{kids[0][0]}/bus")
    assert mine["route"]["stop"] == "Bridge" and [t["state"] for t in mine["trips"]] == ["dropped", "dropped"]
    assert code(parent, "GET", f"/api/parent/children/{kids[1][0]}/bus") == 404
    assert code(parent, "GET", "/api/ops/bus") == 403


def test_bus_mistakes_settings_and_isolation(bus):
    school, client, r, kids, day, check = bus
    check(school, kids[0], "missed")
    check(school, kids[0], "undo")
    assert "ignore our last message" in texts(kids[0][1], "bus")[-1]
    assert check(school, kids[0], "boarded")["texted"]
    school.put("/api/ops/bus/settings", {"texts": ["missed"]})
    assert not check(school, kids[1], "boarded")["texted"]
    rider = school.learner("B9", first="Guest")  # not on the route, but on the bus
    check(school, (rider["id"], ""), "boarded")
    trip = school.get(f"/api/ops/bus/{r['id']}/morning")
    assert [x["expected"] for x in trip["learners"] if x["name"].startswith("Guest")] == [False]
    other = School(client)
    check(other, kids[0], "boarded", expect=404)
    assert code(other, "GET", f"/api/ops/bus/{r['id']}/morning") == 404
    # closing yesterday's trip late tells nobody "this morning"
    school.put("/api/ops/bus/settings", {"texts": ["missed"]})
    before = len(texts(kids[2][1], "bus"))
    school.post("/api/ops/bus/finish", {"route_id": r["id"], "direction": "morning", "mark_missed": True,
                                        "day": (cover_mod.today() - timedelta(days=1)).isoformat()})
    assert len(texts(kids[2][1], "bus")) == before
    old = (cover_mod.today() - timedelta(days=30)).isoformat()
    school.post("/api/ops/bus/check", {"route_id": r["id"], "direction": "morning", "day": old,
                                       "learner_id": kids[0][0], "event": "boarded"}, expect=422)
