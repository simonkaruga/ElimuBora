"""Learner import from Excel/CSV, including the export layouts of other school systems.

Headers are matched loosely through aliases, so a Zeraki, Mzizi, Jibu or EduPoa export, or a school's
own spreadsheet, can usually be imported without editing. Each row reports its own errors.
"""
import csv
import io
import re
from datetime import date, datetime

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Grade, Guardian, Learner, LearnerGuardian, Stream
from ..util import normalize_phone
from . import invoicing

ALIASES = {
    "admission_no": ["admission_no", "admno", "adm", "admission", "admissionnumber", "admission_number", "adm_no",
                     "regno", "studentno", "learnerno", "student_id", "admnumber", "regnumber", "admissionnumber_",
                     "studentnumber", "indexadmno"],
    "full_name": ["name", "fullname", "studentname", "learnername", "full_name", "names", "studentfullname",
                  "nameofstudent", "pupilname", "studentnames"],
    "first_name": ["first_name", "firstname", "fname", "givenname"],
    "middle_name": ["middle_name", "middlename", "othername", "othernames"],
    "last_name": ["last_name", "lastname", "surname", "lname", "familyname"],
    "gender": ["gender", "sex", "gendermf", "sexmf"],
    "dob": ["dob", "dateofbirth", "birthdate", "date_of_birth"],
    "grade": ["grade", "class", "form", "level", "gradename", "classname", "currentclass", "currentgrade",
              "classstream", "gradestream", "formstream", "classform"],
    "stream": ["stream", "streamname", "section"],
    "upi": ["upi", "nemisupi", "kemisupi", "nemis", "upi_no"],
    "birth_cert_no": ["birth_cert_no", "birthcert", "birthcertificate", "birthcertificateno", "bcn", "birthcertno"],
    "assessment_no": ["assessment_no", "assessmentno", "kneccode", "indexno", "assessmentnumber"],
    "guardian_name": ["guardian_name", "guardian", "parent", "parentname", "guardianname", "fathername", "mothername",
                      "parentguardian", "parentguardianname", "nameofparent"],
    "guardian_phone": ["guardian_phone", "phone", "parentphone", "guardianphone", "mobile", "contact", "telephone",
                       "phoneno", "parentcontact", "parentguardianphone", "guardianphoneno", "parentsphone",
                       "parentphoneno", "phonenumber", "guardiancontact", "contacts", "fatherphone", "motherphone",
                       "primarycontact", "parentmobile"],
    "opening_balance": ["opening_balance", "balance", "feebalance", "arrears", "balancebf", "bf", "amountdue",
                        "balancekes", "feebalancekes", "outstanding", "outstandingbalance", "closingbalance",
                        "arrearsbf", "feearrears", "balancecf"],
    "pathway": ["pathway", "track"],
    "boarder": ["boarder", "boarding", "isboarder", "residence"],
}
_LOOKUP = {a: k for k, al in ALIASES.items() for a in al}


def _key(header: str) -> str | None:
    h = re.sub(r"[^a-z0-9_]", "", str(header or "").strip().lower().replace(" ", "_"))
    return _LOOKUP.get(h) or _LOOKUP.get(h.replace("_", ""))


def read_rows(filename: str, content: bytes) -> list[dict]:
    if filename.lower().endswith((".xlsx", ".xlsm")):
        ws = load_workbook(io.BytesIO(content), read_only=True, data_only=True).active
        rows = list(ws.iter_rows(values_only=True))
    else:
        text = content.decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    # Exports from other systems often start with the school's name and a report title: the header is the first
    # of the top rows in which at least two columns are ones we know.
    start = next((i for i, r in enumerate(rows[:15]) if len({_key(h) for h in r} - {None}) >= 2), 0)
    header = [_key(h) for h in rows[start]]
    out = []
    for n, r in enumerate(rows[start + 1:], start=start + 2):
        if not any(c not in (None, "") for c in r):
            continue
        row = {"_row": n}
        for k, v in zip(header, r):
            if k and v not in (None, "") and k not in row:
                row[k] = v.strip() if isinstance(v, str) else v
        out.append(row)
    return out


def split_class(value) -> tuple[str, str | None]:
    """"Grade 7 Blue", "Form 2 East", "7B", "F2-North" -> (grade, stream). Other values stay whole."""
    s = str(value).strip()
    m = re.fullmatch(r"(?i)(grade|gr|g|form|f)?\s*(\d{1,2})\s*[-/ ]?\s*([a-z][a-z ]{0,30})", s)
    if not m or m.group(3).strip().lower() in ("", "grade", "form"):
        return s, None
    level = "Form" if (m.group(1) or "").lower() in ("form", "f") else "Grade"
    return f"{level} {m.group(2)}", m.group(3).strip()


def read_table(filename: str, content: bytes) -> list[dict]:
    """Rows keyed by the lower-cased header as written (no alias mapping). For bank statements and stock lists."""
    if filename.lower().endswith((".xlsx", ".xlsm")):
        ws = load_workbook(io.BytesIO(content), read_only=True, data_only=True).active
        rows = list(ws.iter_rows(values_only=True))
    else:
        rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig", errors="replace"))))
    # bank exports often have a few lines of letterhead before the real header row
    start = next((i for i, r in enumerate(rows[:15]) if sum(1 for c in r if c not in (None, "")) >= 3), 0)
    if not rows:
        return []
    header = [str(h).strip().lower() if h is not None else None for h in rows[start]]
    out = []
    for r in rows[start + 1:]:
        if any(c not in (None, "") for c in r):
            out.append({k: (v.strip() if isinstance(v, str) else v) for k, v in zip(header, r) if k})
    return out


def _date(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    text = str(v).strip()
    if len(text) > 10 and text[10] in " T":  # "2026-03-04 10:22:01", M-Pesa statement style
        text = text[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%d.%m.%Y", "%d %b %Y", "%d-%b-%Y", "%d-%b-%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"Unrecognised date '{v}'")


def _money(v) -> int:
    if v in (None, ""):
        return 0
    return round(float(str(v).replace(",", "").replace("KES", "").replace("Ksh", "").strip()) * 100)


def _gender(v) -> str | None:
    s = str(v or "").strip().upper()
    return {"M": "M", "MALE": "M", "BOY": "M", "F": "F", "FEMALE": "F", "GIRL": "F"}.get(s)


def _grade_name(v) -> str:
    s = str(v).strip()
    if re.fullmatch(r"\d+", s):
        return f"Grade {s}"
    m = re.fullmatch(r"(?i)(grade|gr|g)\s*(\d+)", s)
    if m:
        return f"Grade {m.group(2)}"
    m = re.fullmatch(r"(?i)(form|f)\s*(\d+)", s)
    if m:
        return f"Form {m.group(2)}"
    return s.upper() if s.upper() in ("PP1", "PP2") else s


def import_learners(db: Session, tenant_id: int, rows: list[dict], dry_run: bool = False) -> dict:
    grades = {g.name.lower(): g for g in db.scalars(select(Grade).where(Grade.tenant_id == tenant_id))}
    existing = {l.admission_no.upper(): l for l in db.scalars(select(Learner).where(Learner.tenant_id == tenant_id))}
    created = updated = 0
    errors = []
    for i, row in ((r.get("_row", n), r) for n, r in enumerate(rows, start=2)):
        try:
            with db.begin_nested():
                adm = str(row.get("admission_no") or "").strip()
                if not adm:
                    raise ValueError("Missing admission number")
                first, middle, last = row.get("first_name"), row.get("middle_name"), row.get("last_name")
                if not (first and last) and row.get("full_name"):
                    parts = str(row["full_name"]).split()
                    first, last = parts[0], parts[-1] if len(parts) > 1 else ""
                    middle = " ".join(parts[1:-1]) or None
                if not first:
                    raise ValueError("Missing learner name")
                grade = None
                if row.get("grade"):
                    gname = _grade_name(row["grade"])
                    if gname.lower() not in grades and not row.get("stream"):  # "Grade 7 Blue" in one column
                        whole, stream_part = split_class(row["grade"])
                        if stream_part and whole.lower() in grades:
                            gname, row["stream"] = whole, stream_part
                    grade = grades.get(gname.lower())
                    if grade is None:
                        raise ValueError(f"Unknown grade '{row['grade']}' (add it under School setup first)")
                stream = None
                if grade and row.get("stream"):
                    sname = str(row["stream"]).strip().title()
                    stream = db.scalar(select(Stream).where(Stream.grade_id == grade.id, Stream.name == sname))
                    if stream is None:
                        stream = Stream(tenant_id=tenant_id, grade_id=grade.id, name=sname)
                        db.add(stream)
                        db.flush()
                learner = existing.get(adm.upper())
                is_new = learner is None
                if is_new:
                    learner = Learner(tenant_id=tenant_id, admission_no=adm, first_name="", last_name="",
                                      admitted_on=date.today())
                    db.add(learner)
                learner.first_name, learner.middle_name, learner.last_name = str(first), middle, str(last or "")
                if grade:
                    learner.grade_id = grade.id
                if stream:
                    learner.stream_id = stream.id
                for f in ("upi", "birth_cert_no", "assessment_no", "pathway"):
                    if row.get(f):
                        setattr(learner, f, str(row[f]).strip())
                if row.get("gender"):
                    learner.gender = _gender(row["gender"])
                if row.get("dob"):
                    learner.dob = _date(row["dob"])
                if row.get("boarder") is not None:
                    learner.is_boarder = str(row["boarder"]).strip().lower() in ("yes", "y", "true", "1", "boarder")
                db.flush()
                phone = normalize_phone(row.get("guardian_phone"))
                if row.get("guardian_phone") and not phone:
                    raise ValueError(f"Guardian phone '{row['guardian_phone']}' is not a valid Kenyan number")
                if phone:
                    g = db.scalar(select(Guardian).where(Guardian.tenant_id == tenant_id, Guardian.phone == phone))
                    if g is None:
                        g = Guardian(tenant_id=tenant_id, phone=phone,
                                     full_name=str(row.get("guardian_name") or f"Parent of {first}"))
                        db.add(g)
                        db.flush()
                    if db.scalar(select(LearnerGuardian).where(LearnerGuardian.learner_id == learner.id,
                                                               LearnerGuardian.guardian_id == g.id)) is None:
                        db.add(LearnerGuardian(tenant_id=tenant_id, learner_id=learner.id, guardian_id=g.id,
                                               is_primary=True))
                bal = _money(row.get("opening_balance"))
                if bal and is_new:
                    invoicing.create_invoice(db, tenant_id, learner.id, [(None, "Balance brought forward", bal)],
                                             "opening_balance", memo="Imported opening balance")
                existing[adm.upper()] = learner
                created += is_new
                updated += not is_new
        except Exception as exc:
            errors.append({"row": i, "admission_no": row.get("admission_no"), "error": str(exc)})
    if dry_run:
        db.rollback()
    return {"rows": len(rows), "created": created, "updated": updated, "errors": errors, "dry_run": dry_run}


TEMPLATE = [("Admission no", "1024"), ("First name", "Amani"), ("Middle name", "Wanjiku"), ("Last name", "Otieno"),
            ("Gender", "F"), ("Date of birth", "2014-03-21"), ("Grade", "Grade 7"), ("Stream", "Blue"),
            ("UPI", ""), ("Birth certificate no", ""), ("Assessment no", ""), ("Parent name", "Jane Otieno"),
            ("Parent phone", "0712345678"), ("Fee balance", "4500"), ("Boarder", "No")]


def template_xlsx() -> bytes:
    """A blank learner list with the columns we read, one example row and short notes."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Learners"
    ws.append([h for h, _ in TEMPLATE])
    ws.append([v for _, v in TEMPLATE])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for i, (h, _) in enumerate(TEMPLATE, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = max(12, len(h) + 4)
    ws.freeze_panes = "A2"
    notes = wb.create_sheet("How to fill")
    for line in ("Replace the example row with your learners, one per row. Only admission no and a name are required.",
                 "Grade must match a grade under School setup (Grade 7, Form 2, PP1). Grade and stream may also be in "
                 "one column, e.g. Grade 7 Blue or 7B.",
                 "Dates: 2014-03-21 or 21/03/2014. Phones: 0712345678 or +254712345678.",
                 "Fee balance is what the learner owes today. It is added once, for new learners only.",
                 "An export from Zeraki, Mzizi or another system usually imports as it is: try Check file first."):
        notes.append([line])
    notes.column_dimensions["A"].width = 110
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
