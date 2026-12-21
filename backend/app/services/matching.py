"""Payment-matching assistant.

For a payment that did not land on a learner automatically, rank likely learners using the clues a
bursar would use: a near-miss admission number, the payer's phone belonging to a guardian, the payer's
name matching a learner or guardian, earlier payments from the same phone, and an amount equal to the
balance. Every suggestion carries its reasons; the bursar confirms with one tap.
"""
import re
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Guardian, Learner, LearnerGuardian, Payment
from ..util import normalize_phone, normalize_ref
from . import balances


def _lev(a: str, b: str) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > 3:
        return 9
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _tokens(*names: str | None) -> set[str]:
    out = set()
    for n in names:
        for t in (n or "").upper().replace(",", " ").split():
            if len(t) >= 3:
                out.add(t)
    return out


def suggest(db: Session, payment: Payment, limit: int = 5) -> list[dict]:
    tenant_id = payment.tenant_id
    learners = db.scalars(select(Learner).where(Learner.tenant_id == tenant_id, Learner.status == "active")).all()
    if not learners:
        return []
    by_id = {l.id: l for l in learners}
    guardians: dict[int, list[Guardian]] = defaultdict(list)
    for lg, g in db.execute(select(LearnerGuardian, Guardian).join(Guardian, Guardian.id == LearnerGuardian.guardian_id)
                            .where(LearnerGuardian.tenant_id == tenant_id)):
        guardians[lg.learner_id].append(g)

    scores: dict[int, float] = defaultdict(float)
    reasons: dict[int, list[str]] = defaultdict(list)

    def add(lid: int, pts: float, why: str):
        if lid in by_id:
            scores[lid] += pts
            reasons[lid].append(why)

    ref = normalize_ref(payment.bill_ref)
    # Parents often type the letter O for zero and I/L for one.
    digitised = ref.translate(str.maketrans({"O": "0", "I": "1", "L": "1"})).lstrip("0") if ref else ""
    if ref:
        for l in learners:
            adm = normalize_ref(l.admission_no)
            if digitised != ref and digitised == adm:
                add(l.id, 70, f"Account '{payment.bill_ref}' is admission no. {l.admission_no} with a letter typed for a digit")
                continue
            d = _lev(ref, adm)
            if d == 1:
                add(l.id, 45, f"Account '{payment.bill_ref}' is one character off admission no. {l.admission_no}")
            elif d == 2 and len(ref) >= 4:
                add(l.id, 25, f"Account '{payment.bill_ref}' is close to admission no. {l.admission_no}")
        ref_tokens = _tokens(payment.bill_ref)
        if ref_tokens:
            for l in learners:
                if ref_tokens & _tokens(l.first_name, l.middle_name, l.last_name):
                    add(l.id, 30, f"Account field '{payment.bill_ref}' contains the learner's name")

    grade_hint = re.search(r"(?i)\b(grade|gr|class|form|pp)\s*(\d{1,2})\b", payment.bill_ref or "")
    if grade_hint:
        kind, num = grade_hint.group(1).lower(), grade_hint.group(2)
        want = (f"PP{num}" if kind == "pp" else f"Form {num}" if kind == "form" else f"Grade {num}").lower()
        for l in learners:
            if l.grade and l.grade.name.lower() == want:
                add(l.id, 10, f"Account mentions {l.grade.name}")

    phone = normalize_phone(payment.payer_phone)
    if phone:
        for lid, gs in guardians.items():
            if any(normalize_phone(g.phone) == phone or normalize_phone(g.alt_phone) == phone for g in gs):
                add(lid, 50, "Paid from a guardian's registered phone")
        history = db.execute(select(Payment.learner_id).where(
            Payment.tenant_id == tenant_id, Payment.payer_phone == phone, Payment.status == "matched",
            Payment.id != payment.id).distinct()).scalars().all()
        for lid in history:
            add(lid, 40, "This phone has paid for this learner before")

    payer = _tokens(payment.payer_name)
    if payer:
        for l in learners:
            lt = _tokens(l.first_name, l.middle_name, l.last_name)
            gt = set().union(*[_tokens(g.full_name) for g in guardians.get(l.id, [])]) if guardians.get(l.id) else set()
            common_g = payer & gt
            if common_g:
                add(l.id, min(35, 15 * len(common_g)), f"Payer name matches guardian ({', '.join(sorted(common_g)).title()})")
            elif payer & lt:
                add(l.id, 10, "Payer shares a name with the learner")

    if scores:
        bals = balances.balances_for(db, tenant_id, list(scores))
        for lid in list(scores):
            if bals.get(lid) == payment.amount_cents:
                add(lid, 15, "Amount equals the outstanding balance")

    ranked = sorted(scores.items(), key=lambda kv: -kv[1])[:limit]
    return [{
        "learner_id": lid, "admission_no": by_id[lid].admission_no, "name": by_id[lid].full_name,
        "grade": by_id[lid].grade.name if by_id[lid].grade else None,
        "confidence": min(99, round(score)), "reasons": reasons[lid],
    } for lid, score in ranked if score >= 10]
