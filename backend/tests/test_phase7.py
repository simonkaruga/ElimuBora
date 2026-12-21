import io
import random
import zipfile
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.db import SessionLocal, set_tenant
from app.models import BankQuestion, LmsFile, QuizAttempt, Timetable, TimetableLesson
from app.services import timetable as tt
from tests.conftest import School, unique_phone
from tests.test_phase4 import as_token, learner_login, parent_session

PDF = b"%PDF-1.4 test file"
JPG = b"\xff\xd8\xff\xe0 fake photo"


def up(who, path, *files, expect=200, **data):
    r = who.c.post(path, headers=who.h, data=data,
                   files=[("files", (name, io.BytesIO(body), "application/octet-stream")) for name, body in files])
    assert r.status_code == expect, r.text
    return r.json()


def code(who, method, path, **kw):
    return who.c.request(method, path, headers=who.h, **kw).status_code


def subjects(school):
    return {s["code"]: s["id"] for s in school.get("/api/setup/subjects")}


def staff(school, client, name, role="teacher"):
    phone = unique_phone()
    r = school.post("/api/setup/staff", {"full_name": name, "phone": phone, "role": role, "password": "password123"})
    tok = client.post("/api/auth/login", json={"identifier": phone, "password": "password123"})
    assert tok.status_code == 200, tok.text
    uid = next(s["user_id"] for s in school.get("/api/setup/staff") if s["full_name"] == name)
    return uid, as_token(client, tok.json()["token"]), r


# ================================================================== the solver on its own

def check_rules(p: tt.Problem, placed: dict) -> None:
    """No class, teacher or room twice at one moment; nobody taught while away or over their limit."""
    busy, count = {}, {}
    for i, (d, s) in placed.items():
        u = p.units[i]
        periods = p.bells[u.classes[0]]["periods"]
        if u.size == 2:
            assert periods[s]["end"] == periods[s + 1]["start"]
        for k in range(u.size):
            assert not periods[s + k].get("break")
            m = tt.period_mask(periods[s + k])
            assert not any(m & p.blocked.get(t, {}).get(d, 0) for t in u.teachers)
            for who in [("c", c) for c in u.classes] + [("t", t) for t in u.teachers] + [("r", x) for x in u.rooms]:
                assert not busy.get((who, d), 0) & m, f"{who} is in two places"
                busy[(who, d)] = busy.get((who, d), 0) | m
        for t in u.teachers:
            count[(t, d)] = count.get((t, d), 0) + u.size
    for (t, _d), n in count.items():
        assert n <= p.max_per_day.get(t, 99)


def bell(level):
    return next(b for b in tt.PRESETS if level in b["levels"])


def test_solver_fills_a_whole_school():
    """PP1 to Grade 9 with two streams each, the usual lessons, no teacher above 30 a week, labs shared."""
    bells, units, load_of, pool, load = {}, [], {}, {}, 0
    grades = [("pre_primary", "PP1"), ("pre_primary", "PP2"), *(("primary", f"Grade {i}") for i in range(1, 7)),
              *(("junior", f"Grade {i}") for i in range(7, 10))]
    for cls, (level, name) in enumerate(g for g in grades for _ in range(2)):
        bells[cls] = bell(level)
        for subj, n in tt.usual_for(level, name).items():
            team = pool.setdefault((level, subj) if name[-1] > "3" and level != "pre_primary" else cls, [])
            who = next((t for t in team if load_of[t] + n <= 30), None)
            if who is None:
                who = len(load_of)
                load_of[who] = 0
                team.append(who)
            load_of[who] += n
            load += 1
            lab = {"ISC": 1, "PTS": 2}.get(subj)
            units += [tt.Unit((cls,), load, (who,), (lab,), 2)] * bool(lab)
            units += [tt.Unit((cls,), load, (who,), (lab,) if lab else ()) for _ in range(n - 2 * bool(lab))]
    p = tt.Problem(bells, units)
    placed = tt.solve(p, seed=1)
    check_rules(p, placed)
    assert len(placed) == len(units) and sum(u.size for u in units) == 2 * (2 * 24 + 3 * 30 + 3 * 34 + 3 * 40)


@pytest.mark.parametrize("seed", range(2))
def test_solver_holds_the_rules_when_every_period_is_taken(seed):
    """Six classes with no free period, sharing eight teachers across two sets of bells. Harder than a real school:
    one lesson may be left out (and is reported), but no rule is ever broken to squeeze it in."""
    rnd, units, bells, load = random.Random(seed), [], {}, 0
    for cls in range(6):
        level = "junior" if cls < 3 else "primary"
        bells[cls] = bell(level)
        for subj in range(8):
            n = 5 if level == "junior" else [5, 5, 5, 4, 4, 4, 4, 4][subj]
            load += 1
            double = rnd.random() < 0.3
            units += [tt.Unit((cls,), load, (subj,), (100,) if subj == 7 else (), 2)] * double
            units += [tt.Unit((cls,), load, (subj,), (100,) if subj == 7 else ()) for _ in range(n - 2 * double)]
    p = tt.Problem(bells, units)
    placed = tt.solve(p, seed=seed)
    check_rules(p, placed)
    assert len(placed) >= len(units) - 1


def test_solver_respects_limits_and_leaves_out_what_cannot_fit():
    b = {1: bell("junior")}
    units = [tt.Unit((1,), 1, (7,)) for _ in range(12)]
    p = tt.Problem(b, units, blocked={7: {0: tt.span(0, 1439), 4: tt.span(720, 1439)}}, max_per_day={7: 2})
    placed = tt.solve(p)
    check_rules(p, placed)
    assert len(placed) == 8  # four days open, two a day: four lessons are left out, not squeezed in


def test_usual_week_matches_the_published_totals():
    total = {k: sum(v.values()) for k, v in tt.USUAL.items()}
    # the published totals less the PPI lesson, which is held outside the daily periods
    assert total == {"pre_primary": 24, "lower": 30, "upper": 34, "junior": 40}
    assert tt.usual_for("primary", "Grade 2")["IND"] == 2 and "IND" not in tt.usual_for("primary", "Grade 5")
    assert tt.usual_for("primary", "Grade 3")["CRA"] == 7 and tt.usual_for("primary", "Grade 4")["CAS"] == 6
    assert tt.usual_for("senior", "Grade 10") == {}


# ================================================================== the timetable through the API

def small_school(school, client):
    """Two Grade 7 streams, two teachers, a lab, the usual junior day."""
    s = subjects(school)
    a, b = school.stream("Grade 7", "East"), school.stream("Grade 7", "West")
    t1, tok1, _ = staff(school, client, "Asha Maths")
    t2, _, _ = staff(school, client, "Ben Science")
    school.put("/api/timetable/bells", [bell("junior")])
    lab = school.post("/api/timetable/rooms", {"name": "Laboratory"})
    for st in (a, b):
        school.put(f"/api/timetable/loads/{st['id']}", [
            {"subject_id": s["MAT"], "teacher_id": t1, "lessons": 5},
            {"subject_id": s["ISC"], "teacher_id": t2, "room_id": lab["id"], "lessons": 5, "doubles": 1}])
    return s, a, b, t1, t2, tok1, lab


def test_generate_publish_and_who_sees_it(school, client):
    s, a, b, t1, t2, teacher, lab = small_school(school, client)
    chk = school.get("/api/timetable/check")
    assert chk["can_generate"] and not [p for p in chk["problems"] if p["level"] == "error"]
    g = school.post("/api/timetable/generate", {"name": "Term 1"})
    assert g["placed"] == g["lessons"] == 20 and g["missing"] == []
    t = school.get(f"/api/timetable/{g['id']}")
    seen = set()
    for x in t["lessons"]:
        for who in (("c", x["stream_id"]), ("t", x["teacher_id"]), ("r", x["room_id"])):
            if who[1]:
                assert (who, x["day"], x["period"]) not in seen
                seen.add((who, x["day"], x["period"]))
    for st in (a, b):  # the double science lesson is back to back, the rest are one a day
        days = [x["day"] for x in t["lessons"] if x["stream_id"] == st["id"] and x["subject_id"] == s["ISC"]]
        assert sorted(days.count(d) for d in set(days)) == [1, 1, 1, 2]
        assert len({x["day"] for x in t["lessons"] if x["stream_id"] == st["id"] and x["subject_id"] == s["MAT"]}) == 5

    phone = unique_phone()
    l = school.learner("T1", guardian_phone=phone)
    me, _, _ = learner_login(school, client, l)
    parent = parent_session(client, phone)
    assert teacher.get("/api/timetable/current")["timetable"] is None  # a draft is for those who make it
    assert code(teacher, "GET", f"/api/timetable/{g['id']}") == 403
    assert code(teacher, "POST", "/api/timetable/generate", json={}) == 403
    school.post(f"/api/timetable/{g['id']}/publish")
    assert len(teacher.get("/api/timetable/current")["timetable"]["lessons"]) == 20
    for view in (me.get("/api/timetable/my"), parent.get(f"/api/timetable/child/{l['id']}")):
        assert {x["stream_id"] for x in view["timetable"]["lessons"]} == {a["id"]}
        assert len(view["timetable"]["lessons"]) == 10
    other = school.learner("T2", first="Not", last="Mine")
    assert code(parent, "GET", f"/api/timetable/child/{other['id']}") == 404
    assert code(me, "GET", "/api/timetable/current") == 403

    g2 = school.post("/api/timetable/generate", {"name": "Term 1 v2"})
    school.post(f"/api/timetable/{g2['id']}/publish")  # only one is live
    assert [x["is_published"] for x in school.get("/api/timetable")] == [True, False]
    assert code(school, "DELETE", f"/api/timetable/{g2['id']}") == 409
    assert code(school, "DELETE", f"/api/timetable/{g['id']}") == 200


def test_moving_swapping_and_locking_by_hand(school, client):
    s, a, b, t1, t2, _, lab = small_school(school, client)
    tid = school.post("/api/timetable/generate", {})["id"]
    lessons = school.get(f"/api/timetable/{tid}")["lessons"]
    x = next(q for q in lessons if q["stream_id"] == a["id"] and q["subject_id"] == s["MAT"])
    other = next(q for q in lessons if q["stream_id"] == b["id"] and q["subject_id"] == s["MAT"])
    opts = school.get(f"/api/timetable/{tid}/lessons/{x['id']}/options")
    by = {(o["day"], o["period"]): o for o in opts}
    assert by[(x["day"], x["period"])]["state"] == "here"
    clash = by[(other["day"], other["period"])]  # the same teacher is in the other class then
    assert clash["state"] == "no" and "Asha Maths is teaching Grade 7 West" in clash["why"]
    url = f"/api/timetable/{tid}/lessons/{x['id']}"
    r = school.c.patch(url, headers=school.h, json={"day": other["day"], "period": other["period"]})
    assert r.status_code == 409 and "Asha Maths" in r.json()["detail"]
    for state in ("free", "swap"):
        o = next((o for o in school.get(url + "/options") if o["state"] == state), None)
        if o is None:
            continue
        before = {q["id"]: (q["day"], q["period"]) for q in school.get(f"/api/timetable/{tid}")["lessons"]}
        got = school.patch(url, {"day": o["day"], "period": o["period"]})
        assert (got["day"], got["period"]) == (o["day"], o["period"])
        after = {q["id"]: (q["day"], q["period"]) for q in school.get(f"/api/timetable/{tid}")["lessons"]}
        moved = {i for i in after if after[i] != before[i]}
        assert moved == {x["id"]} if state == "free" else len(moved) == 2 and x["id"] in moved
    assert code(school, "PATCH", url, json={"day": 0, "period": 2}) == 422  # break time
    assert code(school, "PATCH", url, json={"teacher_id": 999999}) == 422

    # a locked lesson stays put when the timetable is made again
    pin = school.patch(url, {"locked": True})
    g = school.post("/api/timetable/generate", {"name": "Again", "keep_locked_from": tid})
    kept = [q for q in school.get(f"/api/timetable/{g['id']}")["lessons"] if q["locked"]]
    assert [(q["stream_id"], q["subject_id"], q["day"], q["period"]) for q in kept] == \
        [(a["id"], s["MAT"], pin["day"], pin["period"])]
    assert g["placed"] == 20 and g["locks_dropped"] == 0

    # taking a lesson out lists it as missing; it can be put back where there is room
    assert code(school, "DELETE", url) == 200
    miss = school.get(f"/api/timetable/{tid}")["missing"]
    assert [(m["stream_id"], m["subject_id"], m["lessons"]) for m in miss] == [(a["id"], s["MAT"], 1)]
    opts = school.get(f"/api/timetable/{tid}/options?stream_id={a['id']}&subject_id={s['MAT']}")
    free = next(o for o in opts if o["state"] == "free")
    full = next(o for o in opts if o["state"] == "no")
    body = {"stream_id": a["id"], "subject_id": s["MAT"]}
    school.post(f"/api/timetable/{tid}/lessons", {**body, "day": full["day"], "period": full["period"]}, expect=409)
    back = school.post(f"/api/timetable/{tid}/lessons", {**body, "day": free["day"], "period": free["period"]})
    assert back["teacher_id"] == t1 and school.get(f"/api/timetable/{tid}")["missing"] == []


def test_check_explains_overload_and_setup_is_validated(school, client):
    s, a, b, t1, t2, _, lab = small_school(school, client)
    school.put(f"/api/timetable/teachers/{t1}", {"max_per_day": 1, "unavailable": [{"day": 4}]})
    texts = [p["text"] for p in school.get("/api/timetable/check")["problems"]]
    assert "Asha Maths has 10 lessons a week but is free for 4." in texts
    g = school.post("/api/timetable/generate", {})
    assert g["placed"] == 14 and sum(m["lessons"] for m in g["missing"]) == 6  # says what is missing
    bad = bell("junior")
    assert code(school, "PUT", "/api/timetable/bells", json=[bad, bad]) == 422
    overlap = {**bad, "periods": [{"name": "1", "start": "08:00", "end": "09:00"},
                                  {"name": "2", "start": "08:30", "end": "09:10"}]}
    assert code(school, "PUT", "/api/timetable/bells", json=[overlap]) == 422
    loads = f"/api/timetable/loads/{a['id']}"
    assert code(school, "PUT", loads, json=[{"subject_id": s["MAT"], "lessons": 3, "doubles": 2}]) == 422
    assert code(school, "PUT", loads, json=[{"subject_id": s["MAT"], "lessons": 3, "teacher_id": 999999}]) == 422
    usual = {x["subject_id"]: x["lessons"] for x in school.get(f"/api/timetable/loads/usual/{a['id']}")}
    assert usual[s["ISC"]] == 5 and sum(usual.values()) == 40


def test_timetable_and_bank_stay_inside_the_school(school, client):
    s, a, *_rest, lab = small_school(school, client)
    tid = school.post("/api/timetable/generate", {})["id"]
    lesson = school.get(f"/api/timetable/{tid}")["lessons"][0]
    q = school.post("/api/lms/bank", {"subject_id": s["MAT"], "kind": "short", "prompt": "2+2", "answer": ["4"]})
    other = School(client)
    for method, path in (("GET", f"/api/timetable/{tid}"), ("DELETE", f"/api/timetable/{tid}"),
                         ("POST", f"/api/timetable/{tid}/publish"), ("DELETE", f"/api/timetable/rooms/{lab['id']}"),
                         ("DELETE", f"/api/timetable/{tid}/lessons/{lesson['id']}"),
                         ("DELETE", f"/api/lms/bank/{q['id']}")):
        assert code(other, method, path) == 404, path
    assert code(other, "PUT", f"/api/timetable/loads/{a['id']}", json=[]) == 404
    mine = other.stream("Grade 7", "East")
    assert code(other, "PUT", f"/api/timetable/loads/{mine['id']}",
                json=[{"subject_id": s["MAT"], "lessons": 3}]) == 404
    with SessionLocal() as db:  # and at the database, whatever the code asks for
        set_tenant(db, other.get("/api/auth/me")["school"]["id"])
        for m in (TimetableLesson, BankQuestion, LmsFile):
            assert db.query(m).count() == 0
        assert db.execute(text("SELECT count(*) FROM teaching_loads")).scalar() == 0


# ================================================================== files

def test_homework_files_both_ways(school, client):
    phone = unique_phone()
    l = school.learner("F1", first="Zuri", guardian_phone=phone)
    l2 = school.learner("F2", first="Juma", guardian_phone=unique_phone())
    a = school.post("/api/lms/assignments", {"grade_id": school.grade()["id"], "title": "Map work",
                                             "due_on": str(date.today() + timedelta(days=1)), "max_score": 10})
    sheet = up(school, f"/api/lms/assignments/{a['id']}/files", ("Map sheet.pdf", PDF))[0]
    me, _, _ = learner_login(school, client, l)
    mate, _, _ = learner_login(school, client, l2)
    parent = parent_session(client, phone)
    hw = me.get("/api/lms/my")["homework"][0]
    assert hw["files"][0]["name"] == "Map sheet.pdf"
    r = client.get(f"/api/lms/files/{sheet['id']}", headers=me.h)
    assert r.content == PDF and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("attachment") and r.headers["x-content-type-options"] == "nosniff"

    mine = f"/api/lms/my/assignments/{a['id']}"
    me.post(f"{mine}/submit", {"answer": " "}, expect=422)  # nothing to hand in yet
    photo = up(me, f"{mine}/files", ("../../page 1.JPG", JPG))[0]
    assert photo["name"] == "page 1.jpg"
    roster = school.get(f"/api/lms/assignments/{a['id']}")["roster"]
    assert all(not r["files"] for r in roster)  # attached but not handed in
    me.post(f"{mine}/submit", {"answer": ""})
    row = next(r for r in school.get(f"/api/lms/assignments/{a['id']}")["roster"] if r["learner_id"] == l["id"])
    assert row["files"][0]["id"] == photo["id"] and row["submitted_at"]

    path = f"/api/lms/files/{photo['id']}"
    assert [code(w, "GET", path) for w in (school, me, parent, mate, School(client))] == [200, 200, 200, 404, 404]
    assert code(school, "DELETE", path) == 403 and code(mate, "DELETE", path) == 404
    assert code(me, "DELETE", path) == 200
    assert me.get("/api/lms/my")["homework"][0]["status"] == "pending"  # nothing left, so not handed in
    up(me, f"{mine}/files", ("a.jpg", JPG))
    me.post(f"{mine}/submit", {"answer": "See photo"})
    school.post(f"/api/lms/assignments/{a['id']}/mark", [{"learner_id": l["id"], "score": 8}])
    up(me, f"{mine}/files", ("late.jpg", JPG), expect=409)
    names = zipfile.ZipFile(io.BytesIO(client.get("/api/export/all.zip", headers=school.h).content)).namelist()
    assert any(n.endswith("-Map sheet.pdf") for n in names) and "timetable_lessons.csv" in names


def test_file_checks_and_shared_files(school, client):
    l = school.learner("F3")
    a = school.post("/api/lms/assignments", {"grade_id": school.grade()["id"], "title": "Essay",
                                             "due_on": str(date.today()), "max_score": 10})
    url = f"/api/lms/assignments/{a['id']}/files"
    up(school, url, ("page.html", b"<script>alert(1)</script>"), expect=422)
    up(school, url, ("page.pdf", b"<script>alert(1)</script>"), expect=422)  # a name is not proof
    up(school, url, ("empty.txt", b""), expect=422)
    up(school, url, ("big.pdf", PDF + b"0" * (10 * 1024 * 1024)), expect=413)
    up(school, url, *[(f"{i}.pdf", PDF) for i in range(6)], expect=422)
    up(school, url, *[(f"{i}.pdf", PDF) for i in range(5)])
    up(school, url, ("6.pdf", PDF), expect=422)

    g7, g8 = school.grade()["id"], school.grade("Grade 8")["id"]
    res = up(school, "/api/lms/resources/file", ("Past paper.pdf", PDF), grade_id=g7, title="Past paper 2025")
    far = up(school, "/api/lms/resources/file", ("g8.pdf", PDF), grade_id=g8, title="Grade 8 only")
    me, _, _ = learner_login(school, client, l)
    assert [r["title"] for r in me.get("/api/lms/my")["resources"]] == ["Past paper 2025"]
    assert code(me, "GET", f"/api/lms/files/{res['files'][0]['id']}") == 200
    assert code(me, "GET", f"/api/lms/files/{far['files'][0]['id']}") == 404
    assert code(me, "DELETE", f"/api/lms/files/{res['files'][0]['id']}") == 404
    assert code(school, "DELETE", f"/api/lms/resources/{res['id']}") == 200
    assert code(school, "GET", f"/api/lms/files/{res['files'][0]['id']}") == 404  # gone with its notes


# ================================================================== question bank and randomised quizzes

def questions(n, points=1):
    return [{"kind": "single", "prompt": f"Question {i}", "options": [f"right {i}", f"b{i}", f"c{i}", f"d{i}"],
             "answer": [0], "points": points} for i in range(n)]


def test_bank_search_draw_and_from_quiz(school):
    s, g7 = subjects(school), school.grade()["id"]
    for i, q in enumerate(questions(6)):
        school.post("/api/lms/bank", {**q, "subject_id": s["MAT"], "grade_id": g7 if i < 4 else None,
                                      "topic": "Fractions" if i % 2 else "Decimals",
                                      "difficulty": "easy" if i < 3 else "hard"})
    b = school.get(f"/api/lms/bank?subject_id={s['MAT']}&grade_id={g7}")
    assert b["total"] == 6 and b["topics"] == ["Decimals", "Fractions"]
    assert school.get(f"/api/lms/bank?subject_id={s['MAT']}&grade_id={school.grade('Grade 8')['id']}")["total"] == 2
    assert school.get("/api/lms/bank?topic=fractions&difficulty=easy")["total"] == 1
    assert school.get("/api/lms/bank?search=question%203")["total"] == 1
    d = school.get(f"/api/lms/bank/draw?subject_id={s['MAT']}&easy=2&hard=5")
    assert [q["difficulty"] for q in d["questions"]] == ["easy"] * 2 + ["hard"] * 3
    assert d["short"] == ["3 of 5 hard"] and len({q["id"] for q in d["questions"]}) == 5

    z = school.post("/api/lms/quizzes", {"grade_id": g7, "subject_id": s["MAT"], "title": "Mixed",
                                         "questions": questions(8)})
    r = school.post(f"/api/lms/bank/from-quiz/{z['id']}?topic=Mixed")
    assert r == {"added": 2, "skipped": 6}
    q = school.get("/api/lms/bank?search=question%207")["questions"][0]
    school.put(f"/api/lms/bank/{q['id']}", {**q, "prompt": "Changed in the bank"})
    assert "Changed in the bank" not in str(school.get(f"/api/lms/quizzes/{z['id']}"))
    assert code(school, "POST", "/api/lms/bank", json={**questions(1)[0], "subject_id": s["MAT"], "answer": [9]}) == 422


def test_each_learner_gets_their_own_paper_marked_fairly(school, client):
    g7 = school.grade()["id"]
    body = {"grade_id": g7, "title": "Random ten", "max_attempts": 2, "pick_count": 5, "shuffle_questions": True,
            "shuffle_options": True}
    uneven = questions(10)
    uneven[0]["points"] = 3
    assert code(school, "POST", "/api/lms/quizzes", json={**body, "questions": uneven}) == 422
    assert code(school, "POST", "/api/lms/quizzes", json={**body, "questions": questions(4)}) == 422
    z = school.post("/api/lms/quizzes", {**body, "questions": questions(10, points=2)})
    assert z["total_points"] == 10 and z["paper_size"] == 5
    school.post(f"/api/lms/quizzes/{z['id']}/publish")
    papers, right_places = [], set()
    for n in range(3):
        me, _, _ = learner_login(school, client, school.learner(f"R{n}", first=f"Learner{n}"))
        seen: set[int] = set()
        for _attempt in range(2):
            st = me.post(f"/api/lms/my/quizzes/{z['id']}/start")
            qs = st["quiz"]["questions"]
            assert len(qs) == 5 and "answer" not in str(qs) and not seen & {q["id"] for q in qs}
            seen |= {q["id"] for q in qs}  # the second attempt is all new questions
            place = {str(q["id"]): next(i for i, o in enumerate(q["options"]) if o.startswith("right")) for q in qs}
            right_places |= set(place.values())
            papers.append([q["id"] for q in qs])
            # right on the first four as they appear on screen, wrong on the last
            answers = {k: [p] for k, p in place.items()}
            last = str(qs[-1]["id"])
            answers[last] = [(place[last] + 1) % 4]
            sub = f"/api/lms/my/attempts/{st['attempt_id']}/submit"
            me.post(sub, {"answers": answers, "final": False})
            again = me.post(f"/api/lms/my/quizzes/{z['id']}/start")  # resume: same paper, same order, same answers
            assert again["quiz"]["questions"] == qs and again["saved_answers"] == answers
            res = me.post(sub, {"answers": answers})
            assert (res["score"], res["max_score"], res["percent"]) == (8, 10, 80.0)
            for q, r in zip(qs, res["review"]):
                assert r["options"] == q["options"] and r["options"][r["answer"][0]].startswith("right")
                assert r["your_answer"] == answers[str(q["id"])]
        quiz = me.get("/api/lms/my")["quizzes"][0]
        assert quiz["best_percent"] == 80 and quiz["question_count"] == 5 and quiz["total_points"] == 10
    assert len({tuple(p) for p in papers}) > 1 and len(right_places) > 1
    r = school.get(f"/api/lms/quizzes/{z['id']}/results")
    assert r["mean_percent"] == 80 and r["taken"] == 3
    assert sum(i["answered"] for i in r["items"]) == 15  # each question is judged on those who had it
    assert sum(i["correct"] for i in r["items"]) == 12
    with SessionLocal() as db:
        assert all(a.paper for a in db.query(QuizAttempt).filter_by(quiz_id=z["id"]))


def test_plan_gates_the_timetable(school):
    from tests.test_phase6 import put
    put(school, trial_ends_on=date.today() - timedelta(days=1), plan="free")
    assert code(school, "GET", "/api/timetable/setup") == 402 and code(school, "GET", "/api/timetable") == 402
    put(school, plan="core")
    assert code(school, "GET", "/api/timetable/setup") == 200


def test_demo_school_seeds_from_nothing(schema):
    """The demo goes through the same functions as the app, so it breaks when one of them moves: keep it running."""
    from app import seed_demo
    from app.models import BusCheck, LessonBlock, LessonCover, PlatformInvoice, Tenant, TeachingLoad
    from app.services import billing
    seed_demo.run()
    with SessionLocal() as db:
        t = db.query(Tenant).filter_by(slug="demo-academy").one()
        assert billing.state(db, t)["status"] == "active"
        assert db.query(PlatformInvoice).filter_by(tenant_id=t.id).one().status == "paid"
        live = db.query(Timetable).filter_by(tenant_id=t.id, is_published=True).one()
        want = sum(x.lessons for x in db.query(TeachingLoad).filter_by(tenant_id=t.id))
        rows = db.query(TimetableLesson).filter_by(timetable_id=live.id)
        assert rows.filter(TimetableLesson.block_id.is_(None)).count() == want > 600
        want = sum(b.lessons * len(b.classes) * len(b.options) for b in db.query(LessonBlock).filter_by(tenant_id=t.id))
        assert rows.filter(TimetableLesson.block_id.is_not(None)).count() == want == 96
        assert db.query(BusCheck).filter_by(tenant_id=t.id).count() > 20
        assert db.query(LessonCover).filter_by(tenant_id=t.id).count() > 0
