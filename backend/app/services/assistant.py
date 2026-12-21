"""The parent assistant on WhatsApp and SMS.

Answers from the school's own records, in English or Kiswahili (understanding common Sheng), without
needing an app or a login: the parent's phone number is the identity, exactly as for OTP login. Works
with no AI provider: intents are recognised from keywords in all three registers, and anything it does
not understand gets the menu. It never changes data except to start an M-Pesa prompt to the same phone
that asked, which the parent must still approve with their PIN.
"""
import re
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (AssistantLog, AssistantSession, AttendanceRecord, Guardian, Learner, LearnerGuardian, Payment,
                      ReportCard, Tenant, Term, WalletTxn)
from ..util import kes, normalize_phone, now
from . import ai, balances, billing, mpesa

SW_WORDS = {"habari", "salio", "deni", "karo", "lipa", "nilipe", "risiti", "matokeo", "mtoto", "watoto", "shule",
            "muhula", "lini", "ngapi", "nadaiwa", "naomba", "asante", "mahudhurio", "kazi", "ya", "nyumbani",
            "sasa", "mambo", "niaje", "vipi", "pesa", "doh", "mbao", "ripoti", "hapana", "ndio", "tafadhali",
            "inafunguliwa", "kufunga", "mfuko", "matumizi", "msaada", "menyu"}

INTENTS = [  # order matters: the first match wins
    ("pay", r"\b(pay|lipa|nilipe|kulipa|tuma|stk|prompt)\b"),
    ("balance", r"\b(balance|bal|salio|deni|karo|fees?|owe|nadaiwa|ngapi|arrears|madeni)\b"),
    ("receipt", r"\b(receipts?|risiti|last payment|paid|nimelipa|confirmation)\b"),
    ("results", r"\b(results?|report|ripoti|matokeo|marks|exam|grades?)\b"),
    ("attendance", r"\b(attendance|absent|present|mahudhurio|hakuja|alikuja|school today)\b"),
    ("homework", r"\b(homework|assignments?|kazi ya nyumbani|quiz|quizzes)\b"),
    ("pocket", r"\b(pocket|wallet|matumizi|mfuko|tuck)\b"),
    ("term", r"\b(term|muhula|opening|closing|open|close|inafunguliwa|kufunga|holiday|likizo|dates?)\b"),
    ("children", r"\b(children|child|kids|watoto|mtoto|switch|badilisha)\b"),
    ("thanks", r"\b(thanks?|thank you|asante|shukran|poa sana)\b"),
    ("help", r"\b(help|menu|msaada|menyu|hi|hello|hey|habari|mambo|niaje|vipi|sasa|start)\b"),
]

T = {
    "unknown_phone": {
        "en": "Hello. This number is not registered with any school on ElimuBora. Please ask the school office to "
              "add it to your child's record.",
        "sw": "Habari. Nambari hii haijasajiliwa na shule yoyote kwenye ElimuBora. Tafadhali omba ofisi ya shule "
              "iiongeze kwenye rekodi ya mtoto wako."},
    "menu": {
        "en": "Hello {name}. I can help with {child}:\n1 Fee balance\n2 Pay fees (M-Pesa)\n3 Last receipt\n"
              "4 Report card\n5 Attendance\n6 Homework and quizzes\n7 Term dates\n8 Pocket money{switch}\n"
              "Reply with a number or a word, e.g. \"balance\" or \"pay 2000\".",
        "sw": "Habari {name}. Naweza kusaidia kuhusu {child}:\n1 Salio la karo\n2 Lipa karo (M-Pesa)\n"
              "3 Risiti ya mwisho\n4 Ripoti\n5 Mahudhurio\n6 Kazi ya nyumbani\n7 Tarehe za muhula\n"
              "8 Pesa za matumizi{switch}\nJibu kwa nambari au neno, k.m. \"salio\" au \"lipa 2000\"."},
    "switch": {"en": "\n9 Choose another child", "sw": "\n9 Chagua mtoto mwingine"},
    "pick_child": {"en": "Which child? Reply with the number:\n{list}",
                   "sw": "Mtoto yupi? Jibu kwa nambari:\n{list}"},
    "picked": {"en": "OK, now talking about {child}.", "sw": "Sawa, sasa tunazungumza kuhusu {child}."},
    "balance": {"en": "{child} ({adm}) fee balance at {school}: {bal}.{plan}\nTo pay, reply \"pay\" or use paybill "
                      "{paybill}, account {adm}.",
                "sw": "Salio la karo la {child} ({adm}) katika {school}: {bal}.{plan}\nKulipa, jibu \"lipa\" au tumia "
                      "paybill {paybill}, akaunti {adm}."},
    "credit": {"en": "{child} has a credit of {amt} at {school}. Nothing to pay.",
               "sw": "{child} ana ziada ya {amt} katika {school}. Hakuna cha kulipa."},
    "cleared": {"en": "{child}'s fees at {school} are fully paid. Thank you!",
                "sw": "Karo ya {child} katika {school} imelipwa yote. Asante!"},
    "pay_how_much": {"en": "{child} owes {bal}. How much would you like to pay? Reply e.g. \"pay {sample}\".",
                     "sw": "{child} anadaiwa {bal}. Ungependa kulipa kiasi gani? Jibu k.m. \"lipa {sample}\"."},
    "pay_sent": {"en": "An M-Pesa prompt for {amt} has been sent to this phone. Enter your M-Pesa PIN to pay "
                       "{school} for {child}. You will get a receipt by SMS.",
                 "sw": "Ombi la M-Pesa la {amt} limetumwa kwenye simu hii. Weka PIN yako ya M-Pesa kulipa {school} "
                       "kwa {child}. Utapokea risiti kwa SMS."},
    "pay_failed": {"en": "Sorry, the M-Pesa prompt could not be sent ({err}). You can pay with paybill {paybill}, "
                         "account {adm}.",
                   "sw": "Samahani, ombi la M-Pesa halikutumwa ({err}). Unaweza kulipa kwa paybill {paybill}, "
                         "akaunti {adm}."},
    "pay_min": {"en": "The smallest payment is KES 10.", "sw": "Kiasi cha chini ni KES 10."},
    "receipt": {"en": "Last payment for {child}: {amt} on {when} ({method}), receipt {no}. Balance now {bal}.",
                "sw": "Malipo ya mwisho ya {child}: {amt} tarehe {when} ({method}), risiti {no}. Salio sasa {bal}."},
    "no_receipt": {"en": "No payments recorded for {child} yet.", "sw": "Hakuna malipo yaliyorekodiwa ya {child}."},
    "results": {"en": "{child}'s latest report card ({term}{exam}): {summary}{comment}",
                "sw": "Ripoti ya hivi karibuni ya {child} ({term}{exam}): {summary}{comment}"},
    "no_results": {"en": "No report card has been published for {child} yet.",
                   "sw": "Bado hakuna ripoti iliyochapishwa ya {child}."},
    "attendance": {"en": "{child} this term: present {present} of {days} school days{today}.",
                   "sw": "{child} muhula huu: alihudhuria siku {present} kati ya {days}{today}."},
    "homework": {"en": "{child}'s homework and quizzes:\n{list}", "sw": "Kazi za {child}:\n{list}"},
    "no_homework": {"en": "No homework or quizzes are due for {child}.",
                    "sw": "Hakuna kazi au majaribio yanayosubiriwa kwa {child}."},
    "term": {"en": "{school}: {term} runs {start} to {end}.{next}", "sw": "{school}: {term} ni {start} hadi {end}.{next}"},
    "next_term": {"en": " {term} opens {start}.", "sw": " {term} itafunguliwa {start}."},
    "pocket": {"en": "{child}'s pocket money balance: {bal}.", "sw": "Pesa za matumizi za {child}: {bal}."},
    "thanks": {"en": "You're welcome. Reply \"menu\" any time.", "sw": "Karibu. Jibu \"menyu\" wakati wowote."},
}


def detect_lang(text: str, previous: str = "en") -> str:
    words = set(re.findall(r"[a-z]+", text.lower()))
    if words & SW_WORDS:
        return "sw"
    if words & {"hi", "hello", "balance", "pay", "results", "receipt", "please", "thanks", "fees", "menu"}:
        return "en"
    return previous


def detect_intent(text: str) -> str:
    t = text.lower().strip()
    numbered = {"1": "balance", "2": "pay", "3": "receipt", "4": "results", "5": "attendance", "6": "homework",
                "7": "term", "8": "pocket", "9": "children", "0": "help"}
    if t in numbered:
        return numbered[t]
    for name, pattern in INTENTS:
        if re.search(pattern, t):
            return name
    return "help"


def parse_amount(text: str) -> int | None:
    """'pay 2,000', 'lipa 1500', 'pay 5k', 'lipa elfu mbili' (2,000). Returns cents."""
    t = text.lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(k|elfu)?\b", t)
    if m:
        v = float(m.group(1)) * (1000 if m.group(2) else 1)
        return int(round(v * 100))
    words = {"moja": 1, "mbili": 2, "tatu": 3, "nne": 4, "tano": 5, "sita": 6, "saba": 7, "nane": 8, "tisa": 9,
             "kumi": 10}
    m = re.search(r"elfu\s+(\w+)", t)
    if m and m.group(1) in words:
        return words[m.group(1)] * 1000 * 100
    return None


def _children(db: Session, phone: str) -> list[tuple[Learner, Tenant]]:
    rows = db.execute(select(Learner, Tenant).join(LearnerGuardian, LearnerGuardian.learner_id == Learner.id)
                      .join(Guardian, Guardian.id == LearnerGuardian.guardian_id)
                      .join(Tenant, Tenant.id == Learner.tenant_id)
                      .where(Guardian.phone == phone, Learner.status == "active")
                      .order_by(Tenant.name, Learner.first_name)).all()
    seen, out = set(), []
    for l, t in rows:
        if l.id not in seen and billing.allows(t, "assistant"):
            seen.add(l.id)
            out.append((l, t))
    return out


def _fmt_date(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b %Y}"


def reply(db: Session, phone_raw: str, text: str, channel: str = "whatsapp", simulate: bool = False) -> dict:
    """Handle one inbound message. Returns {"reply", "intent", "tenant_id"}; the caller sends it."""
    phone = normalize_phone(phone_raw) or phone_raw
    text = (text or "").strip()[:500]
    sess = db.scalar(select(AssistantSession).where(AssistantSession.phone == phone))
    if sess is None:
        sess = AssistantSession(phone=phone, lang="en", state={})
        db.add(sess)
    if channel == "whatsapp" and not simulate:
        sess.last_inbound_at = now()  # opens WhatsApp's 24-hour window for free-text messages
    lang = detect_lang(text, sess.lang)
    sess.lang = lang
    say = lambda key, **kw: T[key][lang].format(**kw)  # noqa: E731

    kids = _children(db, phone)
    if not kids:
        out = {"reply": say("unknown_phone"), "intent": "unknown_phone", "tenant_id": None}
        return _log(db, sess, phone, channel, text, out)

    state = dict(sess.state or {})
    intent, guessed = detect_intent(text), False
    if intent == "help" and len(text) > 3 and not re.fullmatch(r"[\d\s]+|(?i:help|menu|msaada|hi|hello|habari)", text):
        # the keywords found nothing: ask Claude which of the fixed answers fits (it never writes the reply)
        school = next((t for l, t in kids if l.id == sess.learner_id), kids[0][1])
        if billing.allows(school, "assistant") and (got := ai.parent_intent(db, school, text)):
            intent, guessed = got, got != "help"
    # waiting for a child choice
    if state.get("awaiting") == "child" and re.fullmatch(r"\d{1,2}", text) and 1 <= int(text) <= len(kids):
        l, t = kids[int(text) - 1]
        sess.learner_id, sess.tenant_id = l.id, t.id
        state.pop("awaiting", None)
        pending = state.pop("pending_intent", None)
        pending_text = state.pop("pending_text", None)
        sess.state, sess.updated_at = dict(state), now()
        if pending:  # carry on with what they asked before we asked which child ("pay 2000" keeps its amount)
            intent, text = pending, pending_text or text
        else:
            return _log(db, sess, phone, channel, text,
                        {"reply": say("picked", child=l.first_name), "intent": "pick_child", "tenant_id": t.id})
    # a child's name in the message picks that child
    for l, t in kids:
        if re.search(rf"\b{re.escape(l.first_name.lower())}\b", text.lower()):
            sess.learner_id, sess.tenant_id = l.id, t.id
    current = next(((l, t) for l, t in kids if l.id == sess.learner_id), None)
    if intent == "children" or (current is None and len(kids) > 1 and intent not in ("help", "thanks", "term")):
        state["awaiting"] = "child"
        if intent != "children":
            state["pending_intent"], state["pending_text"] = intent, text
        sess.state = dict(state)
        lst = "\n".join(f"{i + 1} {l.full_name} ({t.name})" for i, (l, t) in enumerate(kids))
        return _log(db, sess, phone, channel, text, {"reply": say("pick_child", list=lst), "intent": "pick_child",
                                                     "tenant_id": None})
    if current is None:
        current = kids[0]
        sess.learner_id, sess.tenant_id = current[0].id, current[1].id
    l, t = current
    sess.state, sess.updated_at = {k: v for k, v in state.items() if k != "awaiting"}, now()
    bal = balances.balance(db, l.id)
    common = {"child": l.first_name, "adm": l.admission_no, "school": t.name, "paybill": t.mpesa_shortcode or "-"}

    if intent == "help":
        g = db.scalar(select(Guardian).where(Guardian.phone == phone))
        msg = say("menu", name=(g.full_name.split()[0] if g else ""), child=l.first_name,
                  switch=say("switch") if len(kids) > 1 else "")
    elif intent == "thanks":
        msg = say("thanks")
    elif intent == "balance":
        if bal > 0:
            from ..models import PaymentPlan
            plan = db.scalar(select(PaymentPlan).where(PaymentPlan.learner_id == l.id, PaymentPlan.status == "active"))
            note = ""
            if plan:
                due = next((i for i in plan.instalments if i.due_on >= date.today()), None)
                if due:
                    note = (f" Your payment plan: next instalment {kes(due.amount_cents)} due {_fmt_date(due.due_on)}."
                            if lang == "en" else
                            f" Mpango wako: awamu ijayo {kes(due.amount_cents)} tarehe {_fmt_date(due.due_on)}.")
            msg = say("balance", bal=kes(bal), plan=note, **common)
        elif bal < 0:
            msg = say("credit", amt=kes(-bal), **common)
        else:
            msg = say("cleared", **common)
    elif intent == "pay":
        amount = None if guessed else parse_amount(text)  # a guessed "pay" asks how much; it never sends a prompt
        if amount is None:
            if bal <= 0:
                msg = say("cleared", **common) if bal == 0 else say("credit", amt=kes(-bal), **common)
            else:
                msg = say("pay_how_much", bal=kes(bal), sample=f"{min(bal // 100, 5000):,}", **common)
        elif amount < 1000:
            msg = say("pay_min")
        else:
            try:
                if not simulate:  # the staff simulator never sends a real payment prompt
                    mpesa.stk_push(db, t, l, phone, amount, None)
                msg = say("pay_sent", amt=kes(amount), **common)
                if simulate:
                    msg += "\n[Simulator: no M-Pesa prompt was sent.]"
            except Exception as exc:  # never crash the conversation (PaymentError included)
                msg = say("pay_failed", err=str(exc)[:80], **common)
    elif intent == "receipt":
        p = db.scalar(select(Payment).where(Payment.learner_id == l.id, Payment.status == "matched",
                                            Payment.kind == "receipt").order_by(Payment.received_at.desc()))
        msg = say("receipt", amt=kes(p.amount_cents), when=_fmt_date(p.received_at.date()), method=p.method,
                  no=p.receipt_no or p.reference, bal=kes(max(bal, 0)), **common) if p else say("no_receipt", **common)
    elif intent == "results":
        rc = db.scalar(select(ReportCard).where(ReportCard.learner_id == l.id, ReportCard.is_published)
                       .order_by(ReportCard.generated_at.desc()))
        if rc is None:
            msg = say("no_results", **common)
        else:
            d = rc.data or {}
            exam = d.get("exam") or {}
            parts = []
            if exam.get("mean") is not None:
                parts.append(f"mean {exam['mean']}" + (f" ({exam['mean_grade']})" if exam.get("mean_grade") else ""))
            if exam.get("rank"):
                parts.append(f"position {exam['rank']} of {exam.get('out_of', '?')}")
            subs = exam.get("subjects") or []
            if subs:
                parts.append(", ".join(f"{x.get('code')} {x.get('score')}" for x in subs[:8]))
            comment = f"\n{rc.teacher_comment}" if rc.teacher_comment else ""
            tm = d.get("term") or {}
            term_name = f"{tm.get('name', '')} {tm.get('year', '')}".strip()
            msg = say("results", term=term_name, exam=f", {exam.get('name')}" if exam.get("name") else "",
                      summary="; ".join(parts) or "see the parent app", comment=comment, **common)
    elif intent == "attendance":
        term = db.scalar(select(Term).where(Term.tenant_id == t.id, Term.is_current))
        q = select(AttendanceRecord.status, func.count()).where(AttendanceRecord.learner_id == l.id)
        if term and term.start_date <= date.today():
            q = q.where(AttendanceRecord.day >= term.start_date)
        else:  # between terms: the last 90 days
            q = q.where(AttendanceRecord.day >= date.today() - timedelta(days=90))
        counts = dict(db.execute(q.group_by(AttendanceRecord.status)).all())
        days = sum(counts.values())
        today_rec = db.scalar(select(AttendanceRecord.status).where(AttendanceRecord.learner_id == l.id,
                                                                    AttendanceRecord.day == date.today()))
        today_txt = ""
        if today_rec:
            today_txt = (f"; today: {today_rec}" if lang == "en" else
                         f"; leo: {'yupo' if today_rec in ('present', 'late') else 'hayupo'}")
        msg = say("attendance", present=counts.get("present", 0) + counts.get("late", 0), days=days,
                  today=today_txt, **common)
    elif intent == "homework":
        from ..routers.lms import learning_for
        data = learning_for(db, l)
        items = [f"- {h['title']} (due {h['due_on']:%d %b}): {h['status']}" for h in data["homework"]
                 if h["status"] in ("pending", "overdue")][:5]
        items += [f"- Quiz: {q['title']}" + (f", best {q['best_percent']}%" if q["best_percent"] is not None
                                            else " (not taken)") for q in data["quizzes"]][:3]
        msg = say("homework", list="\n".join(items), **common) if items else say("no_homework", **common)
    elif intent == "pocket":
        wb = int(db.scalar(select(func.coalesce(func.sum(WalletTxn.amount_cents), 0)).where(
            WalletTxn.learner_id == l.id)) or 0)
        msg = say("pocket", bal=kes(wb), **common)
    elif intent == "term":
        term = db.scalar(select(Term).where(Term.tenant_id == t.id, Term.is_current))
        if term is None:
            msg = say("cleared", **common)
        else:
            nxt = db.scalar(select(Term).where(Term.tenant_id == t.id, Term.start_date > term.end_date)
                            .order_by(Term.start_date))
            msg = say("term", term=term.name, start=_fmt_date(term.start_date), end=_fmt_date(term.end_date),
                      next=say("next_term", term=nxt.name, start=_fmt_date(nxt.start_date)) if nxt else "",
                      school=t.name)
    else:
        msg = say("thanks")
    return _log(db, sess, phone, channel, text, {"reply": msg, "intent": intent, "tenant_id": t.id})


def _log(db: Session, sess: AssistantSession, phone: str, channel: str, text: str, out: dict) -> dict:
    sess.updated_at = now()
    db.add(AssistantLog(tenant_id=out["tenant_id"], phone=phone, channel=channel, text_in=text,
                        intent=out["intent"], text_out=out["reply"]))
    db.flush()
    return out


def stats(db: Session, tenant_id: int, days: int = 30) -> dict:
    since = now() - timedelta(days=days)
    rows = db.execute(select(AssistantLog.intent, func.count()).where(
        AssistantLog.tenant_id == tenant_id, AssistantLog.created_at >= since).group_by(AssistantLog.intent)).all()
    parents = db.scalar(select(func.count(func.distinct(AssistantLog.phone))).where(
        AssistantLog.tenant_id == tenant_id, AssistantLog.created_at >= since)) or 0
    return {"days": days, "by_intent": {i: int(n) for i, n in rows}, "parents": int(parents),
            "messages": sum(int(n) for _, n in rows)}
