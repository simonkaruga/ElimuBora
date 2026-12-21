"""Claude in ask-the-data, comment drafts, question drafts and the parent assistant, against a fake client: what is
sent, how answers are checked, and that every feature falls back to its rules."""
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import AiUsage, StkRequest
from app.services import ai, assistant
from tests.conftest import School, unique_phone
from tests.test_phase4 import _exam, _fees


class Fake:
    """Answers parse() with the next queued answer: a pydantic object, an exception, or ("refusal", None)."""

    def __init__(self):
        self.answers, self.sent = [], []
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self.parse))

    def parse(self, **kw):
        self.sent.append(kw)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        stop, out = a if isinstance(a, tuple) else ("end_turn", a)
        return SimpleNamespace(stop_reason=stop, parsed_output=out,
                               usage=SimpleNamespace(input_tokens=120, output_tokens=30))

    def prompt(self, i=-1) -> str:
        kw = self.sent[i]
        return kw["system"] + "\n" + kw["messages"][0]["content"]


@pytest.fixture
def fake():
    f = Fake()
    ai.use_client(f)
    yield f
    ai.use_client(None)


def usage(s: School, feature: str) -> AiUsage | None:
    tid = s.get("/api/auth/me")["school"]["id"]
    with SessionLocal() as db:
        return db.scalar(select(AiUsage).where(AiUsage.tenant_id == tid, AiUsage.feature == feature))


def overloaded():
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return anthropic.InternalServerError("overloaded", response=httpx.Response(529, request=req), body=None)


# ------------------------------------------------------------------------------------------- ask the data

def test_ask_uses_claudes_filters_mapped_onto_the_schools_own_names(school, fake):
    school.fee_structure()
    a = school.learner("Q1", first="Achieng")
    b = school.learner("Q2", first="Bahati")
    _exam(school, [(a, {"MAT": 30, "ENG": 70}), (b, {"MAT": 85, "ENG": 90})], "Opener")
    fake.answers.append(ai.Filters(grade="grade 7", subject="Mathematics", score_below=40))
    r = school.post("/api/insights/ask", {"question": "nani wanafeli hesabu darasa la saba?"})
    assert r["by"] == "claude" and [x["id"] for x in r["learners"]] == [a["id"]]
    assert r["understood"] == ["Grade 7", "Mathematics score below 40%"]  # said from the filters themselves
    sent = fake.sent[0]
    assert sent["model"] == "claude-opus-5-5" and sent["fallbacks"] == "default"
    assert sent["output_config"] == {"effort": "low"} and "thinking" not in sent and "temperature" not in sent
    assert "Grade 7" in fake.prompt() and "Achieng" not in fake.prompt() and "Q1" not in fake.prompt()
    u = usage(school, "ask")
    assert u.calls == 1 and u.input_tokens == 120 and u.failed == 0


def test_ask_drops_names_claude_made_up_and_clamps_figures(school, fake):
    school.learner("Q3")
    fake.answers.append(ai.Filters(grade="Form 9", subject="Astrology", attendance_below=250))
    r = school.post("/api/insights/ask", {"question": "who skips school in form 9 astrology"})
    assert r["filters"] == {"attendance_below": 100.0}  # the unknown grade and subject are ignored


@pytest.mark.parametrize("answer", [overloaded(), ("refusal", None), ai.Filters(understood=False)])
def test_ask_falls_back_to_the_rules(school, fake, answer):
    school.learner("Q4")
    fake.answers.append(answer)
    r = school.post("/api/insights/ask", {"question": "Grade 7 attendance below 90%"})
    assert r["by"] == "rules" and r["understood"][0] == "Grade 7"
    assert usage(school, "ask").failed == (0 if isinstance(answer, ai.Filters) else 1)


def test_school_can_turn_claude_off_and_the_daily_limit_holds(school, fake, monkeypatch):
    school.learner("Q5")
    school.patch("/api/setup/school", {"settings": {"ai_off": True}})
    assert school.get("/api/setup/ai")["available"] is False
    assert school.post("/api/insights/ask", {"question": "Grade 7 attendance below 90%"})["by"] == "rules"
    assert fake.sent == []
    school.patch("/api/setup/school", {"settings": {"ai_off": False}})
    monkeypatch.setattr(get_settings(), "ai_daily_calls", 1)
    fake.answers.append(ai.Filters(attendance_below=90))
    assert school.post("/api/insights/ask", {"question": "absent a lot"})["by"] == "claude"
    st = school.get("/api/setup/ai")
    assert st["calls_today"] == 1 and st["available"] is False
    school.post("/api/insights/ask", {"question": "Grade 7 attendance below 90%"})
    assert len(fake.sent) == 1  # no second call past the limit


def test_without_a_key_nothing_is_called(school, monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_api_key", "")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert school.get("/api/setup/ai")["configured"] is False
    school.learner("Q6")
    assert school.post("/api/insights/ask", {"question": "Grade 7 attendance below 90%"})["by"] == "rules"


# ------------------------------------------------------------------------------------ report-card comments

def _card(school):
    a = school.learner("C1", first="Wairimu", last="Kamau")
    exam = _exam(school, [(a, {"MAT": 82, "ENG": 45})], "Endterm")
    g, term = school.grade(), school.term()
    school.post("/api/academics/report-cards/generate", {"term_id": term["id"], "grade_id": g["id"],
                                                         "exam_id": exam["id"]})
    return school.get("/api/academics/report-cards", params={"term_id": term["id"], "grade_id": g["id"]})[0]


def test_comment_draft_from_results_only_with_the_name_put_in_here(school, fake):
    rc = _card(school)
    fake.answers.append(ai.Comment(comment="{name} hufanya vizuri sana katika Hisabati. Aongeze bidii Kiingereza."))
    r = school.post(f"/api/academics/report-cards/{rc['id']}/draft-comment", {"lang": "sw"})
    assert r["by"] == "claude" and r["draft"].startswith("Wairimu hufanya")
    p = fake.prompt()
    assert "Kiswahili" in p and "82" in p and "Wairimu" not in p and "Kamau" not in p and "C1" not in p
    # a draft without the placeholder may carry a made-up name: the rules answer instead
    fake.answers.append(ai.Comment(comment="John did well."))
    r = school.post(f"/api/academics/report-cards/{rc['id']}/draft-comment", {"lang": "en"})
    assert r["by"] == "rules" and r["draft"].startswith("Wairimu")


# ------------------------------------------------------------------------------------------ quiz questions

def test_question_drafts_are_checked_and_never_saved(school, fake):
    maths = next(s for s in school.get("/api/setup/subjects") if s["code"] == "MAT")
    D = ai.DraftQuestion
    fake.answers.append(ai.DraftSet(questions=[
        D(kind="single", prompt="Wanjiku has KES 50 and buys a pencil for KES 15. How much is left?",
          options=["25", "35", "45", "65"], correct_options=[1], explanation="50 - 15 = 35"),
        D(kind="truefalse", prompt="0.5 is the same as one half.", correct_options=[0]),
        D(kind="short", prompt="What is 7 x 8?", accepted_answers=["56"]),
        D(kind="single", prompt="Broken: the answer is not an option", options=["1", "2"], correct_options=[5]),
        D(kind="single", prompt="Broken: no answer", options=["1", "2"]),
    ]))
    r = school.post("/api/lms/bank/generate", {"subject_id": maths["id"], "grade_id": school.grade()["id"],
                                              "topic": "Money", "count": 5})
    assert r["dropped"] == 2 and [q["kind"] for q in r["questions"]] == ["single", "truefalse", "short"]
    assert r["questions"][0]["answer"] == [1] and r["questions"][1]["options"] == ["True", "False"]
    assert "Grade 7" in fake.prompt() and fake.sent[0]["output_config"] == {"effort": "medium"}
    assert school.get("/api/lms/bank")["total"] == 0
    school.post("/api/lms/bank", r["questions"][0])  # the teacher keeps one
    assert school.get("/api/lms/bank")["total"] == 1


def test_question_drafts_say_why_when_claude_is_not_there(school, fake, monkeypatch):
    maths = next(s for s in school.get("/api/setup/subjects") if s["code"] == "MAT")
    body = {"subject_id": maths["id"], "topic": "Fractions"}
    fake.answers.append(overloaded())
    assert "could not draft" in school.post("/api/lms/bank/generate", body, expect=502)["detail"]
    school.patch("/api/setup/school", {"settings": {"ai_off": True}})
    assert "turned Claude off" in school.post("/api/lms/bank/generate", body, expect=409)["detail"]
    teacher_free = School(school.c)
    other = next(s for s in teacher_free.get("/api/setup/subjects") if s["code"] == "MAT")
    school.post("/api/lms/bank/generate", {**body, "subject_id": other["id"]}, expect=404)  # another school's


# --------------------------------------------------------------------------------------- parent assistant

def test_assistant_asks_claude_only_when_the_keywords_find_nothing(school, fake):
    phone = unique_phone()
    _fees(school, phone)
    with SessionLocal() as db:
        assert assistant.reply(db, phone, "balance")["intent"] == "balance"
        assert fake.sent == []  # the keywords were enough
        fake.answers.append(ai.Intent(intent="balance"))
        out = assistant.reply(db, phone, "how much remains for me to clear")
        assert out["intent"] == "balance" and "12,000" in out["reply"]
        assert fake.prompt().endswith("Message: how much remains for me to clear") and phone not in fake.prompt()
        # a guessed "pay" asks how much; only the parent's own "pay 2000" sends an M-Pesa prompt
        fake.answers.append(ai.Intent(intent="pay"))
        out = assistant.reply(db, phone, "nisaidie na mpesa ya 3000 tafadhali")
        assert out["intent"] == "pay" and db.scalar(select(StkRequest).where(
            StkRequest.phone.like("%" + phone[1:]))) is None
        fake.answers.append(overloaded())
        assert assistant.reply(db, phone, "something unclear here")["intent"] == "help"
        db.commit()
