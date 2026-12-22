from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from ..deps import ADMIN, FINANCE, STAFF, Ctx, private, require, sees_health
from ..models import (Discount, EtimsInvoice, Grade, Guardian, Invoice, Learner, LearnerGuardian, LearnerOptionalItem,
                      LearnerPhoto, Payment, Stream, Term, VoteHead)
from ..services import balances, files, importer
from ..util import audit, next_number, normalize_phone, now

router = APIRouter(prefix="/api/learners", tags=["learners"])


def learner_out(l: Learner, balance: int | None = None) -> dict:
    return {"id": l.id, "admission_no": l.admission_no, "first_name": l.first_name, "middle_name": l.middle_name,
            "last_name": l.last_name, "full_name": l.full_name, "gender": l.gender, "dob": l.dob,
            "grade_id": l.grade_id, "grade": l.grade.name if l.grade else None, "stream_id": l.stream_id,
            "stream": l.stream.name if l.stream else None, "pathway": l.pathway, "status": l.status,
            "upi": l.upi, "birth_cert_no": l.birth_cert_no, "assessment_no": l.assessment_no,
            "nationality": l.nationality, "is_boarder": l.is_boarder,
            "is_capitation_eligible": l.is_capitation_eligible, "medical_notes": l.medical_notes,
            "admitted_on": l.admitted_on, "balance_cents": balance}


@router.get("")
def list_learners(q: str | None = None, grade_id: int | None = None, stream_id: int | None = None,
                  status: str = "active", with_balance: bool = True, limit: int = 50, offset: int = 0,
                  ctx: Ctx = Depends(require(*STAFF))):
    stmt = select(Learner).where(Learner.tenant_id == ctx.tenant_id)
    if status != "all":
        stmt = stmt.where(Learner.status == status)
    if grade_id:
        stmt = stmt.where(Learner.grade_id == grade_id)
    if stream_id:
        stmt = stmt.where(Learner.stream_id == stream_id)
    if q:
        like = f"%{q.strip()}%"
        guardian_learners = select(LearnerGuardian.learner_id).join(Guardian).where(
            Guardian.tenant_id == ctx.tenant_id, or_(Guardian.phone.ilike(like), Guardian.full_name.ilike(like),
                                                     Guardian.phone == (normalize_phone(q) or "")))
        stmt = stmt.where(or_(Learner.admission_no.ilike(like), Learner.first_name.ilike(like),
                              Learner.last_name.ilike(like), Learner.middle_name.ilike(like), Learner.upi.ilike(like),
                              (Learner.first_name + " " + Learner.last_name).ilike(like),
                              Learner.id.in_(guardian_learners)))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = ctx.db.scalars(stmt.order_by(Learner.admission_no).limit(min(limit, 500)).offset(offset)).all()
    bals = balances.balances_for(ctx.db, ctx.tenant_id, [l.id for l in rows]) if with_balance else {}
    photos = set(ctx.db.scalars(select(LearnerPhoto.learner_id).where(LearnerPhoto.learner_id.in_([l.id for l in rows]))))
    return {"total": total, "items": [private(ctx, {**learner_out(l, bals.get(l.id, 0) if with_balance else None),
                                                    "has_photo": l.id in photos}) for l in rows]}


class GuardianIn(BaseModel):
    full_name: str
    phone: str
    alt_phone: str | None = None
    email: str | None = None
    relationship: str | None = None
    id_number: str | None = None
    is_primary: bool = True


class LearnerIn(BaseModel):
    admission_no: str = Field(min_length=1)
    first_name: str = Field(min_length=1)
    middle_name: str | None = None
    last_name: str = Field(min_length=1)
    gender: str | None = Field(None, pattern="^(M|F)$")
    dob: date | None = None
    grade_id: int | None = None
    stream_id: int | None = None
    pathway: str | None = None
    upi: str | None = None
    birth_cert_no: str | None = None
    assessment_no: str | None = None
    nationality: str | None = "Kenyan"
    is_boarder: bool = False
    is_capitation_eligible: bool = True
    medical_notes: str | None = None
    admitted_on: date | None = None
    guardians: list[GuardianIn] = []


def _validate_placement(ctx: Ctx, grade_id, stream_id):
    if grade_id:
        ctx.get(Grade, grade_id)
    if stream_id:
        s = ctx.get(Stream, stream_id)
        if grade_id and s.grade_id != grade_id:
            raise HTTPException(422, "That stream is not in the chosen grade")


def _attach_guardian(ctx: Ctx, learner: Learner, g: GuardianIn) -> Guardian:
    phone = normalize_phone(g.phone)
    if not phone:
        raise HTTPException(422, f"Guardian phone '{g.phone}' is not a valid Kenyan number")
    guardian = ctx.db.scalar(select(Guardian).where(Guardian.tenant_id == ctx.tenant_id, Guardian.phone == phone))
    if guardian is None:
        guardian = Guardian(tenant_id=ctx.tenant_id, phone=phone, full_name=g.full_name)
        ctx.db.add(guardian)
    guardian.full_name = g.full_name
    guardian.alt_phone = normalize_phone(g.alt_phone) if g.alt_phone else None
    guardian.email, guardian.relationship_to_learner, guardian.id_number = g.email, g.relationship, g.id_number
    ctx.db.flush()
    link = ctx.db.scalar(select(LearnerGuardian).where(LearnerGuardian.learner_id == learner.id,
                                                       LearnerGuardian.guardian_id == guardian.id))
    if link is None:
        ctx.db.add(LearnerGuardian(tenant_id=ctx.tenant_id, learner_id=learner.id, guardian_id=guardian.id,
                                   is_primary=g.is_primary))
    else:
        link.is_primary = g.is_primary
    return guardian


@router.post("")
def create_learner(body: LearnerIn, ctx: Ctx = Depends(require(*ADMIN, "bursar", "deputy", "staff"))):
    _validate_placement(ctx, body.grade_id, body.stream_id)
    data = body.model_dump(exclude={"guardians"})
    data["upi"] = (data["upi"] or "").strip().upper() or None
    learner = Learner(tenant_id=ctx.tenant_id, **data)
    learner.admitted_on = learner.admitted_on or date.today()
    ctx.db.add(learner)
    try:
        ctx.db.flush()
    except IntegrityError:
        ctx.db.rollback()
        raise HTTPException(409, f"Admission number {body.admission_no} is already used")
    for g in body.guardians:
        _attach_guardian(ctx, learner, g)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "learner.admitted", "learner", learner.id,
          admission_no=learner.admission_no)
    ctx.db.commit()
    return private(ctx, learner_out(learner, 0))


@router.get("/id-cards")
def id_cards(grade_id: int | None = None, stream_id: int | None = None, ctx: Ctx = Depends(require(*STAFF))):
    """What goes on a class's ID cards: name, number, class, the main parent's phone for emergencies."""
    q = select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.status == "active")
    if grade_id:
        q = q.where(Learner.grade_id == grade_id)
    if stream_id:
        q = q.where(Learner.stream_id == stream_id)
    rows = ctx.db.scalars(q.order_by(Learner.grade_id, Learner.stream_id, Learner.first_name).limit(2000)).all()
    photos = set(ctx.db.scalars(select(LearnerPhoto.learner_id).where(
        LearnerPhoto.learner_id.in_([l.id for l in rows] or [0]))))
    out = []
    for l in rows:
        g = next((lg.guardian for lg in l.guardian_links if lg.is_primary), None) or (
            l.guardian_links[0].guardian if l.guardian_links else None)
        out.append({"id": l.id, "name": l.full_name, "admission_no": l.admission_no, "upi": l.upi,
                    "class": f"{l.grade.name if l.grade else ''} {l.stream.name if l.stream else ''}".strip(),
                    "boarder": l.is_boarder, "emergency": g.phone if g else None, "photo": l.id in photos})
    return {"school": ctx.tenant.name, "phone": ctx.tenant.phone, "year": date.today().year, "cards": out}


@router.get("/import-template.xlsx")
def import_template(ctx: Ctx = Depends(require(*ADMIN, "bursar", "deputy"))):
    from fastapi.responses import Response
    return Response(importer.template_xlsx(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="elimubora-learners.xlsx"'})


@router.get("/{learner_id}")
def get_learner(learner_id: int, ctx: Ctx = Depends(require(*STAFF))):
    l = ctx.get(Learner, learner_id)
    pos = balances.position(ctx.db, l.id)
    out = private(ctx, learner_out(l, pos.balance))
    out["guardians"] = [{"id": lg.guardian.id, "full_name": lg.guardian.full_name, "phone": lg.guardian.phone,
                         "alt_phone": lg.guardian.alt_phone, "email": lg.guardian.email,
                         "relationship": lg.guardian.relationship_to_learner, "is_primary": lg.is_primary,
                         "has_app_login": lg.guardian.user_id is not None} for lg in l.guardian_links]
    siblings = ctx.db.scalars(select(Learner).join(LearnerGuardian).where(
        LearnerGuardian.guardian_id.in_([lg.guardian_id for lg in l.guardian_links]),
        Learner.id != l.id).distinct()).all() if l.guardian_links else []
    out["has_photo"] = ctx.db.scalar(select(LearnerPhoto.id).where(LearnerPhoto.learner_id == l.id)) is not None
    out["siblings"] = [{"id": s.id, "name": s.full_name, "admission_no": s.admission_no,
                        "grade": s.grade.name if s.grade else None} for s in siblings]
    out["optional_vote_heads"] = list(ctx.db.scalars(select(LearnerOptionalItem.vote_head_id).where(
        LearnerOptionalItem.learner_id == l.id)))
    out["discounts"] = [{"id": d.id, "name": d.name, "amount_cents": d.amount_cents, "percent": d.percent,
                         "term_id": d.term_id, "vote_head_id": d.vote_head_id, "is_active": d.is_active}
                        for d in ctx.db.scalars(select(Discount).where(Discount.learner_id == l.id))]
    return out


@router.patch("/{learner_id}")
def update_learner(learner_id: int, body: LearnerIn, ctx: Ctx = Depends(require(*ADMIN, "bursar", "deputy", "staff"))):
    l = ctx.get(Learner, learner_id)
    _validate_placement(ctx, body.grade_id, body.stream_id)
    # someone who cannot see the medical notes cannot overwrite them by saving the form either
    data = body.model_dump(exclude={"guardians"} if sees_health(ctx) else {"guardians", "medical_notes"})
    data["upi"] = (data["upi"] or "").strip().upper() or None
    changes = {k: v for k, v in data.items() if getattr(l, k) != v}
    for k, v in data.items():
        setattr(l, k, v)
    for g in body.guardians:
        _attach_guardian(ctx, l, g)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "learner.updated", "learner", l.id, **changes)
    try:
        ctx.db.commit()
    except IntegrityError:
        ctx.db.rollback()
        raise HTTPException(409, f"Admission number {body.admission_no} is already used")
    return private(ctx, learner_out(l))


# ================================================================== photo

PHOTO_ROLES = (*ADMIN, "bursar", "deputy", "staff")


@router.get("/{learner_id}/photo")
def get_photo(learner_id: int, ctx: Ctx = Depends(require(*STAFF))):
    l = ctx.get(Learner, learner_id)
    p = ctx.db.scalar(select(LearnerPhoto).where(LearnerPhoto.learner_id == l.id))
    if p is None:
        raise HTTPException(404, "No photo yet")
    return files.as_image(p.content_type, files.contents(p))


@router.put("/{learner_id}/photo")
def put_photo(learner_id: int, file: UploadFile = File(...), ctx: Ctx = Depends(require(*PHOTO_ROLES))):
    l = ctx.get(Learner, learner_id)
    ctype, data = files.read_photo(file)
    p = ctx.db.scalar(select(LearnerPhoto).where(LearnerPhoto.learner_id == l.id).with_for_update())
    files.make_room(ctx.db, ctx.tenant_id, len(data) - (p.size if p else 0))
    if p is None:
        p = LearnerPhoto(tenant_id=ctx.tenant_id, learner_id=l.id)
        ctx.db.add(p)
    p.content_type, p.size, p.uploaded_by, p.updated_at = ctype, len(data), ctx.user.id, now()
    files.keep(p, ctx.tenant_id, data)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "learner.photo", "learner", l.id, size=len(data))
    try:
        ctx.db.commit()
    except IntegrityError:  # two uploads for the same learner at once: the other one won
        ctx.db.rollback()
        raise HTTPException(409, "Someone else just changed this photo. Try again.")
    return {"ok": True, "size": len(data)}


@router.delete("/{learner_id}/photo")
def delete_photo(learner_id: int, ctx: Ctx = Depends(require(*PHOTO_ROLES))):
    l = ctx.get(Learner, learner_id)
    p = ctx.db.scalar(select(LearnerPhoto).where(LearnerPhoto.learner_id == l.id))
    if p:
        ctx.db.delete(p)
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "learner.photo_removed", "learner", l.id)
        ctx.db.commit()
    return {"ok": True}


@router.post("/{learner_id}/guardians")
def add_guardian(learner_id: int, body: GuardianIn, ctx: Ctx = Depends(require(*STAFF))):
    l = ctx.get(Learner, learner_id)
    g = _attach_guardian(ctx, l, body)
    ctx.db.commit()
    return {"id": g.id}


@router.delete("/{learner_id}/guardians/{guardian_id}")
def remove_guardian(learner_id: int, guardian_id: int, ctx: Ctx = Depends(require(*ADMIN, "bursar", "staff"))):
    ctx.get(Learner, learner_id)
    link = ctx.db.scalar(select(LearnerGuardian).where(LearnerGuardian.learner_id == learner_id,
                                                       LearnerGuardian.guardian_id == guardian_id))
    if link:
        ctx.db.delete(link)
        ctx.db.commit()
    return {"ok": True}


class StatusIn(BaseModel):
    status: str = Field(pattern="^(active|transferred|left|alumni)$")
    note: str | None = None


@router.post("/{learner_id}/status")
def set_status(learner_id: int, body: StatusIn, ctx: Ctx = Depends(require(*ADMIN, "deputy"))):
    l = ctx.get(Learner, learner_id)
    l.status = body.status
    l.left_on = None if body.status == "active" else date.today()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "learner.status", "learner", l.id, status=body.status, note=body.note)
    ctx.db.commit()
    return private(ctx, learner_out(l))


class LeavingIn(BaseModel):
    reason: str = Field("Completed", max_length=200)
    conduct: str = Field("Good", max_length=300)
    remarks: str | None = Field(None, max_length=1000)


@router.post("/{learner_id}/leaving-certificate")
def leaving_certificate(learner_id: int, body: LeavingIn, ctx: Ctx = Depends(require(*ADMIN, "deputy"))):
    """A numbered leaving certificate for a learner who has left. Fees owed are not shown: schools may not hold back
    a learner's certificate over fees, and the balance is followed up separately."""
    l = ctx.get(Learner, learner_id, lock=True)
    if l.status == "active":
        raise HTTPException(409, "Mark the learner as transferred, left or alumni first")
    serial = f"LC-{next_number(ctx.db, ctx.tenant_id, 'leaving'):05d}"
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "learner.leaving_certificate", "learner", l.id, serial=serial,
          reason=body.reason)
    ctx.db.commit()
    return {"serial": serial, "issued_on": date.today(), "school": {"name": ctx.tenant.name, "address": ctx.tenant.address,
            "phone": ctx.tenant.phone, "uic": ctx.tenant.uic, "county": ctx.tenant.county},
            "learner": {"name": l.full_name, "admission_no": l.admission_no, "upi": l.upi, "assessment_no": l.assessment_no,
                        "dob": l.dob, "gender": l.gender, "admitted_on": l.admitted_on, "left_on": l.left_on,
                        "grade": l.grade.name if l.grade else None, "status": l.status},
            "reason": body.reason, "conduct": body.conduct, "remarks": body.remarks, "signed_by": ctx.user.full_name}


class OptionalIn(BaseModel):
    vote_head_ids: list[int]


@router.put("/{learner_id}/optional-items")
def set_optional_items(learner_id: int, body: OptionalIn, ctx: Ctx = Depends(require(*FINANCE))):
    l = ctx.get(Learner, learner_id)
    for row in ctx.db.scalars(select(LearnerOptionalItem).where(LearnerOptionalItem.learner_id == l.id)):
        ctx.db.delete(row)
    ctx.db.flush()
    for vh in body.vote_head_ids:
        if ctx.get(VoteHead, vh).is_optional:
            ctx.db.add(LearnerOptionalItem(tenant_id=ctx.tenant_id, learner_id=l.id, vote_head_id=vh))
    ctx.db.commit()
    return {"ok": True}


class DiscountIn(BaseModel):
    name: str
    amount_cents: int | None = Field(None, gt=0)
    percent: float | None = Field(None, gt=0, le=100)
    term_id: int | None = None
    vote_head_id: int | None = None


@router.post("/{learner_id}/discounts")
def add_discount(learner_id: int, body: DiscountIn, ctx: Ctx = Depends(require(*FINANCE))):
    l = ctx.get(Learner, learner_id)
    if not (body.amount_cents or body.percent):
        raise HTTPException(422, "Give an amount or a percentage")
    d = Discount(tenant_id=ctx.tenant_id, learner_id=l.id, **body.model_dump())
    ctx.db.add(d)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "discount.added", "learner", l.id, **body.model_dump())
    ctx.db.commit()
    return {"id": d.id, "note": "Applies to invoices generated from now on"}


@router.delete("/{learner_id}/discounts/{discount_id}")
def remove_discount(learner_id: int, discount_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    d = ctx.get(Discount, discount_id)
    d.is_active = False
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "discount.removed", "learner", learner_id, discount_id=d.id)
    ctx.db.commit()
    return {"ok": True}


@router.get("/{learner_id}/statement")
def statement(learner_id: int, ctx: Ctx = Depends(require(*STAFF))):
    l = ctx.get(Learner, learner_id)
    return build_statement(ctx, l)


def build_statement(ctx: Ctx, l: Learner) -> dict:
    """Chronological statement: invoices (debits) and receipts (credits) with a running balance."""
    entries = []
    invoices = ctx.db.scalars(select(Invoice).where(Invoice.learner_id == l.id)).all()
    kra = {r.invoice_id: r.cu_invoice_no for r in ctx.db.scalars(select(EtimsInvoice).where(
        EtimsInvoice.invoice_id.in_([i.id for i in invoices] or [0]), EtimsInvoice.label == "NS",
        EtimsInvoice.status == "signed"))}
    for inv in invoices:
        entries.append({"date": inv.issued_on, "type": "invoice", "id": inv.id, "ref": inv.number,
                        "etims_no": kra.get(inv.id),
                        "description": inv.memo or inv.kind.replace("_", " ").title(), "status": inv.status,
                        "debit_cents": inv.total_cents if inv.status == "open" else 0, "credit_cents": 0,
                        "lines": [{"description": ln.description, "amount_cents": ln.amount_cents}
                                  for ln in inv.lines]})
    for p in ctx.db.scalars(select(Payment).where(Payment.learner_id == l.id)):
        counted = p.status == "matched"
        entries.append({"date": p.received_at.date(), "type": p.kind, "id": p.id, "ref": p.receipt_no,
                        "description": f"{p.method.replace('_', ' ').upper()} {p.reference or ''}".strip()
                        + (f" — {p.in_kind_description}" if p.in_kind_description else ""),
                        "status": p.status, "void_reason": p.void_reason,
                        "debit_cents": -p.amount_cents if counted and p.amount_cents < 0 else 0,
                        "credit_cents": p.amount_cents if counted and p.amount_cents > 0 else 0})
    entries.sort(key=lambda e: (e["date"], 0 if e["type"] == "invoice" else 1, e["id"]))
    running = 0
    for e in entries:
        running += e["debit_cents"] - e["credit_cents"]
        e["balance_cents"] = running
    pos = balances.position(ctx.db, l.id)
    by_vh = {}
    vh_names = {v.id: v.name for v in ctx.db.scalars(select(VoteHead).where(VoteHead.tenant_id == ctx.tenant_id))}
    for b in pos.buckets:
        k = vh_names.get(b.vote_head_id, "Balance brought forward / other")
        row = by_vh.setdefault(k, {"vote_head": k, "billed_cents": 0, "paid_cents": 0})
        row["billed_cents"] += b.amount
        row["paid_cents"] += b.paid
    return {"learner": private(ctx, learner_out(l, pos.balance)), "school": ctx.tenant.name, "entries": entries,
            "by_vote_head": list(by_vh.values()), "balance_cents": pos.balance,
            "invoiced_cents": pos.invoiced, "paid_cents": pos.paid}


@router.post("/import")
def import_learners(file: UploadFile = File(...), dry_run: bool = Form(True),
                          ctx: Ctx = Depends(require(*ADMIN, "bursar", "deputy"))):
    """Upload Excel/CSV. Run with dry_run=true first to see row errors, then again with false to save."""
    content = file.file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(413, "File too large (10 MB max)")
    try:
        rows = importer.read_rows(file.filename or "upload.csv", content)
    except Exception as exc:
        raise HTTPException(422, f"Could not read the file: {exc}")
    if not rows:
        raise HTTPException(422, "The file has no data rows")
    result = importer.import_learners(ctx.db, ctx.tenant_id, rows, dry_run=dry_run)
    if not dry_run:
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "learners.imported", "tenant", ctx.tenant_id,
              created=result["created"], updated=result["updated"], errors=len(result["errors"]))
        ctx.db.commit()
    return result


class PromoteIn(BaseModel):
    from_grade_id: int
    to_grade_id: int | None = None  # None = graduate (alumni)


@router.post("/promote")
def promote(body: PromoteIn, ctx: Ctx = Depends(require(*ADMIN))):
    """Move a whole grade up at year end, keeping stream names where the next grade has them."""
    src = ctx.get(Grade, body.from_grade_id)
    dst = ctx.get(Grade, body.to_grade_id) if body.to_grade_id else None
    dst_streams = {s.name: s.id for s in dst.streams} if dst else {}
    moved = 0
    for l in ctx.db.scalars(select(Learner).where(Learner.tenant_id == ctx.tenant_id, Learner.grade_id == src.id,
                                                  Learner.status == "active")):
        if dst is None:
            l.status, l.left_on = "alumni", date.today()
        else:
            sname = l.stream.name if l.stream else None
            l.grade_id = dst.id
            l.stream_id = dst_streams.get(sname)
        moved += 1
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "learners.promoted", "grade", src.id,
          to_grade=dst.id if dst else None, count=moved)
    ctx.db.commit()
    return {"moved": moved}


@router.get("/{learner_id}/enrollments")
def enrollments(learner_id: int, ctx: Ctx = Depends(require(*STAFF))):
    from ..models import Enrollment
    ctx.get(Learner, learner_id)
    rows = ctx.db.execute(select(Enrollment, Term, Grade, Stream).join(Term, Term.id == Enrollment.term_id)
                          .outerjoin(Grade, Grade.id == Enrollment.grade_id)
                          .outerjoin(Stream, Stream.id == Enrollment.stream_id)
                          .where(Enrollment.learner_id == learner_id).order_by(Term.start_date)).all()
    return [{"term": f"{t.name} {t.academic_year.year}", "grade": g.name if g else None,
             "stream": s.name if s else None} for _, t, g, s in rows]
