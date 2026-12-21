"""KEMIS-ready learner register checks.

There is no public KEMIS API, so the job is: keep identifiers clean on entry, show a mismatch report
before each upload, and export a file in the column order the upload template uses. Formats here are
configurable per school (settings.kemis) because the Ministry's rules change.
"""
import csv
import io
import re
from collections import Counter
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Learner, Tenant

DEFAULT_RULES = {"upi_pattern": r"^[A-Z0-9]{6,8}$", "birth_cert_pattern": r"^\d{5,12}$", "age_tolerance": 3}

EXPORT_COLUMNS = ["UIC", "UPI", "Assessment No", "Admission No", "First Name", "Middle Name", "Last Name",
                  "Gender", "Date of Birth", "Birth Certificate No", "Nationality", "Grade", "Stream", "Pathway",
                  "Boarder"]


def expected_age(grade_name: str | None) -> int | None:
    if not grade_name:
        return None
    g = grade_name.upper().replace(" ", "")
    if g == "PP1":
        return 4
    if g == "PP2":
        return 5
    m = re.match(r"GRADE(\d+)", g)
    if m:
        return int(m.group(1)) + 5
    m = re.match(r"FORM(\d+)", g)
    if m:
        return int(m.group(1)) + 13
    return None


def rules_for(tenant: Tenant) -> dict:
    return {**DEFAULT_RULES, **(tenant.settings or {}).get("kemis", {})}


def issues_for(learner: Learner, rules: dict, dup_upi: set, dup_bc: set, today: date | None = None) -> list[dict]:
    today = today or date.today()
    out = []

    def issue(field, problem, severity="error"):
        out.append({"field": field, "problem": problem, "severity": severity})

    upi = (learner.upi or "").strip().upper()
    if not upi:
        issue("upi", "Missing UPI")
    elif not re.match(rules["upi_pattern"], upi):
        issue("upi", f"UPI '{learner.upi}' is not in the expected format")
    elif upi in dup_upi:
        issue("upi", f"UPI {upi} is used by more than one learner")
    bc = (learner.birth_cert_no or "").strip()
    if not bc:
        issue("birth_cert_no", "Missing birth certificate number")
    elif not re.match(rules["birth_cert_pattern"], bc):
        issue("birth_cert_no", f"Birth certificate '{bc}' should be digits only")
    elif bc in dup_bc:
        issue("birth_cert_no", f"Birth certificate {bc} is used by more than one learner")
    if not learner.gender:
        issue("gender", "Missing gender")
    if not learner.dob:
        issue("dob", "Missing date of birth")
    else:
        exp = expected_age(learner.grade.name if learner.grade else None)
        age = today.year - learner.dob.year - ((today.month, today.day) < (learner.dob.month, learner.dob.day))
        if exp is not None and abs(age - exp) > rules["age_tolerance"]:
            issue("dob", f"Age {age} is unusual for {learner.grade.name} (expected about {exp})", "warning")
    level = learner.grade.level if learner.grade else None
    if level in ("junior", "senior") and not learner.assessment_no:
        issue("assessment_no", "Junior and senior learners need a KNEC assessment number", "warning")
    if level == "senior" and not learner.pathway:
        issue("pathway", "Senior-school learner has no pathway")
    if not learner.grade_id:
        issue("grade", "No grade assigned")
    return out


def report(db: Session, tenant: Tenant) -> dict:
    learners = db.scalars(select(Learner).where(Learner.tenant_id == tenant.id, Learner.status == "active")
                          .order_by(Learner.admission_no)).all()
    rules = rules_for(tenant)
    upis = Counter((l.upi or "").strip().upper() for l in learners if l.upi)
    bcs = Counter((l.birth_cert_no or "").strip() for l in learners if l.birth_cert_no)
    dup_upi = {k for k, v in upis.items() if v > 1}
    dup_bc = {k for k, v in bcs.items() if v > 1}
    rows, ready = [], 0
    for l in learners:
        iss = issues_for(l, rules, dup_upi, dup_bc)
        errors = [i for i in iss if i["severity"] == "error"]
        if not errors:
            ready += 1
        if iss:
            rows.append({"learner_id": l.id, "admission_no": l.admission_no, "name": l.full_name,
                         "grade": l.grade.name if l.grade else None, "issues": iss})
    return {"total": len(learners), "ready": ready, "with_errors": len(learners) - ready,
            "uic_set": bool(tenant.uic), "learners": rows}


def export_csv(db: Session, tenant: Tenant, only_ready: bool = True) -> str:
    rep = report(db, tenant)
    blocked = {r["learner_id"] for r in rep["learners"] if any(i["severity"] == "error" for i in r["issues"])}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(EXPORT_COLUMNS)
    for l in db.scalars(select(Learner).where(Learner.tenant_id == tenant.id, Learner.status == "active")
                        .order_by(Learner.admission_no)):
        if only_ready and l.id in blocked:
            continue
        w.writerow([tenant.uic or "", (l.upi or "").upper(), l.assessment_no or "", l.admission_no, l.first_name,
                    l.middle_name or "", l.last_name, l.gender or "", l.dob.isoformat() if l.dob else "",
                    l.birth_cert_no or "", l.nationality or "", l.grade.name if l.grade else "",
                    l.stream.name if l.stream else "", l.pathway or "", "Yes" if l.is_boarder else "No"])
    return buf.getvalue()
