"""Exam analysis by class and by teacher: the grid principals use to see where results rise or fall."""
from tests.test_phase7 import staff


def test_class_by_subject_grid_and_teacher_results(client, school):
    g = school.grade("Grade 7")
    east, west = school.stream("Grade 7", "East"), school.stream("Grade 7", "West")
    a = school.learner("E1", first="Ann", stream_id=east["id"])
    b = school.learner("W1", first="Ben", stream_id=west["id"])
    subj = {s["code"]: s["id"] for s in school.get("/api/setup/subjects")}
    mary, mary_h, _ = staff(school, client, "Mary Wanjiku")
    john, _, _ = staff(school, client, "John Kamau")
    school.put(f"/api/timetable/loads/{east['id']}", [
        {"subject_id": subj["MAT"], "teacher_id": mary, "lessons": 5},
        {"subject_id": subj["ENG"], "teacher_id": john, "lessons": 5}])
    school.put(f"/api/timetable/loads/{west['id']}", [{"subject_id": subj["MAT"], "teacher_id": mary, "lessons": 5}])

    scheme = next(x for x in school.get("/api/setup/grading-schemes") if x["kind"] == "cbe")
    term = school.term()

    def exam(name, mat, eng):
        e = school.post("/api/academics/exams", {"term_id": term["id"], "grade_id": g["id"],
                                                "grading_scheme_id": scheme["id"], "name": name})
        for code, (va, vb) in (("MAT", mat), ("ENG", eng)):
            school.put(f"/api/academics/exams/{e['id']}/marks", {"subject_id": subj[code], "marks": [
                {"learner_id": a["id"], "score": va}, {"learner_id": b["id"], "score": vb}]})
        return e

    exam("Opener", mat=(50, 40), eng=(60, 70))
    second = exam("Mid term", mat=(70, 60), eng=(50, 80))
    an = school.get(f"/api/academics/exams/{second['id']}/analysis")

    subjects = {s["code"]: s for s in an["subjects"]}
    assert subjects["MAT"]["deviation"] == 20.0  # 65 now, 45 before
    assert subjects["ENG"]["deviation"] == 0.0
    # Ann rose from 55 to 60, Ben from 55 to 70; a learner who drops is never listed as an improver
    assert [r["name"].split()[0] for r in an["top_improvers"]] == ["Ben", "Ann"]

    cells = {(c["stream"], c["code"]): c for c in an["matrix"]}
    assert cells[("East", "MAT")]["mean"] == 70 and cells[("East", "MAT")]["teacher"] == "Mary Wanjiku"
    assert cells[("East", "ENG")]["deviation"] == -10.0 and cells[("East", "ENG")]["teacher"] == "John Kamau"
    assert cells[("West", "ENG")]["teacher"] is None  # nobody is down to teach it

    teachers = {t["name"]: t for t in an["teachers"]}
    assert teachers["Mary Wanjiku"]["mean"] == 65 and teachers["Mary Wanjiku"]["deviation"] == 20.0
    assert teachers["Mary Wanjiku"]["classes"] == ["East MAT", "West MAT"]
    assert teachers["John Kamau"]["mean"] == 50 and an["teachers"][0]["name"] == "Mary Wanjiku"

    # a teacher sees the results but not colleagues ranked against each other
    seen = mary_h.get(f"/api/academics/exams/{second['id']}/analysis")
    assert seen["teachers"] == [] and all(c["teacher"] is None for c in seen["matrix"])
    assert {c["code"] for c in seen["matrix"]} == {"MAT", "ENG"}
