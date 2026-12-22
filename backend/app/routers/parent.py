"""Everything a parent sees: all their children across one school, balances, paying, results, notices."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from ..deps import Ctx, require
from ..models import (AttendanceRecord, Guardian, Learner, LearnerGuardian, Notice, Payment, ReportCard,
                      WalletTxn)
from ..services import balances, payments, paystack, push, wallet
from . import bus
from .learners import build_statement
from .mpesa import StkIn, start_stk, stk_status_for

router = APIRouter(prefix="/api/parent", tags=["parent"])


def my_learner_ids(ctx: Ctx) -> set[int]:
    return set(ctx.db.scalars(select(LearnerGuardian.learner_id).join(Guardian).where(
        Guardian.tenant_id == ctx.tenant_id,
        or_(Guardian.user_id == ctx.user.id, Guardian.phone == (ctx.user.phone or "-")))))


def _mine(ctx: Ctx, learner_id: int) -> Learner:
    if learner_id not in my_learner_ids(ctx):
        raise HTTPException(404, "Learner not found")
    return ctx.get(Learner, learner_id)


@router.get("/children")
def children(ctx: Ctx = Depends(require("parent"))):
    ids = my_learner_ids(ctx)
    learners = ctx.db.scalars(select(Learner).where(Learner.id.in_(ids)).order_by(Learner.first_name)).all() if ids else []
    bals = balances.balances_for(ctx.db, ctx.tenant_id, list(ids)) if ids else {}
    return {"school": {"name": ctx.tenant.name, "paybill": ctx.tenant.mpesa_shortcode, "phone": ctx.tenant.phone,
                       "card": paystack.available(ctx.db, ctx.tenant_id)},
            "children": [{"id": l.id, "name": l.full_name, "first_name": l.first_name,
                          "admission_no": l.admission_no, "grade": l.grade.name if l.grade else None,
                          "stream": l.stream.name if l.stream else None, "status": l.status,
                          "balance_cents": bals.get(l.id, 0)} for l in learners]}


@router.get("/children/{learner_id}/statement")
def child_statement(learner_id: int, ctx: Ctx = Depends(require("parent"))):
    return build_statement(ctx, _mine(ctx, learner_id))


@router.get("/children/{learner_id}/attendance")
def child_attendance(learner_id: int, ctx: Ctx = Depends(require("parent"))):
    _mine(ctx, learner_id)
    rows = ctx.db.scalars(select(AttendanceRecord).where(AttendanceRecord.learner_id == learner_id)
                          .order_by(AttendanceRecord.day.desc()).limit(60)).all()
    return [{"day": r.day, "status": r.status, "note": r.note} for r in rows]


@router.get("/children/{learner_id}/report-cards")
def child_report_cards(learner_id: int, ctx: Ctx = Depends(require("parent"))):
    _mine(ctx, learner_id)
    rows = ctx.db.scalars(select(ReportCard).where(ReportCard.learner_id == learner_id, ReportCard.is_published)
                          .order_by(ReportCard.generated_at.desc())).all()
    return [{"id": r.id, "data": r.data, "teacher_comment": r.teacher_comment,
             "principal_comment": r.principal_comment, "generated_at": r.generated_at} for r in rows]


@router.get("/notices")
def notices(ctx: Ctx = Depends(require("parent"))):
    ids = my_learner_ids(ctx)
    grade_ids = set(ctx.db.scalars(select(Learner.grade_id).where(Learner.id.in_(ids)))) if ids else set()
    rows = ctx.db.scalars(select(Notice).where(Notice.tenant_id == ctx.tenant_id, or_(
        Notice.grade_id.is_(None), Notice.grade_id.in_(grade_ids))).order_by(Notice.created_at.desc()).limit(30))
    return [{"id": n.id, "title": n.title, "body": n.body, "created_at": n.created_at} for n in rows]


class PayIn(BaseModel):
    learner_id: int
    amount_cents: int = Field(ge=100)
    phone: str | None = None


@router.post("/pay")
def pay(body: PayIn, ctx: Ctx = Depends(require("parent"))):
    """STK push to the parent's phone (or another number they type). Instalments from KES 1 are allowed."""
    _mine(ctx, body.learner_id)
    return start_stk(ctx, StkIn(learner_id=body.learner_id, phone=body.phone or ctx.user.phone or "",
                                amount_cents=body.amount_cents))


class CardIn(BaseModel):
    learner_id: int
    amount_cents: int = Field(ge=100)


@router.post("/card")
def pay_by_card(body: CardIn, ctx: Ctx = Depends(require("parent"))):
    """Visa/Mastercard or Airtel Money through the school's Paystack checkout. Returns the page to open."""
    learner = _mine(ctx, body.learner_id)
    try:
        charge = paystack.start(ctx.db, ctx.tenant, learner, body.amount_cents, ctx.user)
    except payments.PaymentError as exc:
        raise HTTPException(422, str(exc))
    except Exception:
        raise HTTPException(502, "Paystack could not be reached. Try again, or pay with M-Pesa.")
    ctx.db.commit()
    return paystack.out(charge, ctx.db)


@router.get("/card/{reference}")
def card_status(reference: str, ctx: Ctx = Depends(require("parent"))):
    """After the checkout page sends the parent back: ask Paystack, record the payment if it went through."""
    charge = paystack.charge_by_reference(ctx.db, reference, ctx.tenant_id)
    if charge is None or charge.learner_id not in my_learner_ids(ctx):
        raise HTTPException(404, "Unknown payment")
    if charge.status == "pending" and not paystack.simulated():
        try:
            charge = paystack.check(ctx.db, charge.id)
            ctx.db.commit()
        except Exception:
            ctx.db.rollback()
    return paystack.out(charge, ctx.db)


@router.get("/pay/{checkout_id}")
def pay_status(checkout_id: str, ctx: Ctx = Depends(require("parent"))):
    return stk_status_for(ctx, checkout_id)


@router.get("/receipts")
def receipts(ctx: Ctx = Depends(require("parent"))):
    ids = my_learner_ids(ctx)
    rows = ctx.db.scalars(select(Payment).where(Payment.learner_id.in_(ids), Payment.status == "matched")
                          .order_by(Payment.received_at.desc()).limit(50)).all() if ids else []
    return [{"id": p.id, "receipt_no": p.receipt_no, "learner": p.learner.full_name, "amount_cents": p.amount_cents,
             "method": p.method, "reference": p.reference, "received_at": p.received_at} for p in rows]


@router.get("/children/{learner_id}/wallet")
def child_wallet(learner_id: int, ctx: Ctx = Depends(require("parent"))):
    l = _mine(ctx, learner_id)
    txns = ctx.db.scalars(select(WalletTxn).where(WalletTxn.learner_id == l.id).order_by(WalletTxn.id.desc())
                          .limit(30)).all()
    return {"balance_cents": wallet.balance(ctx.db, l.id), "account": wallet.account_ref(l),
            "txns": [{"kind": t.kind, "amount_cents": t.amount_cents, "txn_date": t.txn_date, "note": t.note}
                     for t in txns]}


class TopUpIn(BaseModel):
    amount_cents: int = Field(ge=100)
    phone: str | None = None


@router.post("/children/{learner_id}/wallet/topup")
def top_up_wallet(learner_id: int, body: TopUpIn, ctx: Ctx = Depends(require("parent"))):
    """Pocket money by M-Pesa. Follow it with GET /pay/{checkout_id}, like a fee payment."""
    if _mine(ctx, learner_id).status != "active":
        raise HTTPException(422, "This learner is no longer at the school")
    return start_stk(ctx, StkIn(learner_id=learner_id, phone=body.phone or ctx.user.phone or "",
                                amount_cents=body.amount_cents), purpose="wallet")


@router.get("/children/{learner_id}/bus")
def child_bus(learner_id: int, ctx: Ctx = Depends(require("parent"))):
    return bus.for_parent(ctx, _mine(ctx, learner_id))


class PushIn(BaseModel):
    token: str = Field(max_length=200)
    platform: str = Field(pattern="^(android|ios)$")


@router.post("/push")
def register_push(body: PushIn, ctx: Ctx = Depends(require("parent"))):
    """The parent app's push address on this phone. Called after sign-in and whenever the app opens."""
    if not push.valid_token(body.token):
        raise HTTPException(422, "Not a push token")
    push.register(ctx.db, ctx.user.id, body.token, body.platform)
    ctx.db.commit()
    return {"ok": True}


@router.post("/push/remove")
def remove_push(body: PushIn, ctx: Ctx = Depends(require("parent"))):
    """On sign-out, so the phone stops getting this parent's news."""
    push.unregister(ctx.db, ctx.user.id, body.token)
    ctx.db.commit()
    return {"ok": True}
