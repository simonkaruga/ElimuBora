import logging

import hmac

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import FINANCE, Ctx, require
from ..models import Learner, StkRequest
from ..services import errors, mpesa, payments, payouts, wallet

router = APIRouter(prefix="/api/mpesa", tags=["mpesa"])
log = logging.getLogger("elimubora.mpesa")


def _check_token(token: str | None):
    if not hmac.compare_digest((token or "").encode(), get_settings().mpesa_callback_token.encode()):
        raise HTTPException(403, "Bad callback token")


@router.post("/c2b/validation")
def c2b_validation(token: str | None = None):
    """Accept every payment: a wrong account number goes to the exceptions queue instead of bouncing
    the parent's money."""
    _check_token(token)
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@router.post("/c2b/confirmation")
def c2b_confirmation(body: dict = Body(...), token: str | None = None, db: Session = Depends(get_db)):
    _check_token(token)
    try:
        p = mpesa.handle_c2b_confirmation(db, body)
        db.commit()
        log.info("C2B %s -> %s", body.get("TransID"), p.receipt_no if p else "unknown shortcode")
    except Exception as exc:  # never make Safaricom retry forever; the daily statement import is the safety net
        db.rollback()
        errors.record("api", exc, "mpesa c2b confirmation")  # someone must hear of it: the money is not receipted
        log.exception("C2B confirmation failed: %s", body.get("TransID"))
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@router.post("/stk/callback")
def stk_callback(body: dict = Body(...), token: str | None = None, db: Session = Depends(get_db)):
    _check_token(token)
    try:
        mpesa.handle_stk_callback(db, body)
        db.commit()
    except Exception as exc:
        db.rollback()
        errors.record("api", exc, "mpesa stk callback")
        log.exception("STK callback failed")
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@router.post("/b2c/result")
def b2c_result(body: dict = Body(...), token: str | None = None, db: Session = Depends(get_db)):
    """Safaricom's answer to a salary sent to a phone."""
    _check_token(token)
    try:
        payouts.handle_result(db, body)
        db.commit()
    except Exception as exc:
        db.rollback()
        errors.record("api", exc, "mpesa b2c result")
        log.exception("B2C result failed")
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


@router.post("/b2c/timeout")
def b2c_timeout(body: dict = Body(...), token: str | None = None, db: Session = Depends(get_db)):
    _check_token(token)
    try:
        payouts.handle_timeout(db, body)
        db.commit()
    except Exception as exc:
        db.rollback()
        errors.record("api", exc, "mpesa b2c timeout")
        log.exception("B2C timeout failed")
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


class StkIn(BaseModel):
    learner_id: int
    phone: str
    amount_cents: int = Field(ge=100)


def start_stk(ctx: Ctx, body: StkIn, purpose: str = "fees") -> dict:
    learner = ctx.get(Learner, body.learner_id)
    try:
        req = mpesa.stk_push(ctx.db, ctx.tenant, learner, body.phone, body.amount_cents, ctx.user.id, purpose)
    except payments.PaymentError as exc:
        raise HTTPException(422, str(exc))
    ctx.db.commit()
    return {"checkout_request_id": req.checkout_request_id, "status": req.status,
            "simulated": get_settings().mpesa_env == "simulate",
            "message": "Check your phone and enter your M-Pesa PIN"}


@router.post("/stk")
def stk_from_office(body: StkIn, ctx: Ctx = Depends(require(*FINANCE))):
    """Bursar sends a payment prompt to a parent's phone."""
    return start_stk(ctx, body)


def stk_status_for(ctx: Ctx, checkout_id: str) -> dict:
    req = ctx.db.scalar(select(StkRequest).where(StkRequest.checkout_request_id == checkout_id,
                                                 StkRequest.tenant_id == ctx.tenant_id))
    if req is None:
        raise HTTPException(404, "Unknown request")
    out = {"status": req.status, "result_desc": req.result_desc, "payment_id": req.payment_id,
           "purpose": req.purpose}
    if req.wallet_txn_id:
        out["wallet_balance_cents"] = wallet.balance(ctx.db, req.learner_id)
    if req.payment_id:
        from ..models import Payment
        out["receipt_no"] = ctx.db.get(Payment, req.payment_id).receipt_no
    return out


@router.get("/stk/{checkout_id}")
def stk_status(checkout_id: str, ctx: Ctx = Depends(require(*FINANCE, "parent"))):
    return stk_status_for(ctx, checkout_id)


# ---------------------------------------------------------------- simulator (mpesa_env=simulate only)

def _simulate_only():
    if get_settings().mpesa_env != "simulate":
        raise HTTPException(404, "Not available")


@router.post("/simulate/stk/{checkout_id}")
def simulate_stk(checkout_id: str, success: bool = True, ctx: Ctx = Depends(require(*FINANCE, "parent"))):
    """Stand-in for the parent entering their PIN. Runs the real callback handler."""
    _simulate_only()
    req = ctx.db.scalar(select(StkRequest).where(StkRequest.checkout_request_id == checkout_id,
                                                 StkRequest.tenant_id == ctx.tenant_id))
    if req is None:
        raise HTTPException(404, "Unknown request")
    mpesa.handle_stk_callback(ctx.db, mpesa.simulated_stk_callback(req, success))
    ctx.db.commit()
    return stk_status_for(ctx, checkout_id)


class C2BSimIn(BaseModel):
    amount_cents: int = Field(ge=100)
    bill_ref: str
    phone: str = "254712345678"
    first_name: str = "JOHN"
    last_name: str = "DOE"
    trans_id: str | None = None


@router.post("/simulate/c2b")
def simulate_c2b(body: C2BSimIn, ctx: Ctx = Depends(require(*FINANCE))):
    """Pretend a parent paid to the paybill. Runs the real confirmation handler."""
    _simulate_only()
    import uuid
    from datetime import datetime
    shortcode = ctx.tenant.mpesa_shortcode
    if not shortcode:
        raise HTTPException(422, "Set the school's paybill number under School setup first")
    payload = {"TransactionType": "Pay Bill", "TransID": body.trans_id or "S" + uuid.uuid4().hex[:9].upper(),
               "TransTime": datetime.now(mpesa.EAT).strftime("%Y%m%d%H%M%S"),
               "TransAmount": f"{body.amount_cents / 100:.2f}", "BusinessShortCode": shortcode,
               "BillRefNumber": body.bill_ref, "MSISDN": body.phone, "FirstName": body.first_name,
               "MiddleName": "", "LastName": body.last_name}
    p = mpesa.handle_c2b_confirmation(ctx.db, payload)
    ctx.db.commit()
    if p is None:
        t = wallet.find_mpesa(ctx.db, ctx.tenant_id, payload["TransID"])
        return {"receipt_no": None, "status": "pocket_money", "learner_id": t.learner_id, "trans_id": t.reference}
    return {"receipt_no": p.receipt_no, "status": p.status, "learner_id": p.learner_id, "trans_id": p.reference}


@router.post("/register-urls")
def register_urls(ctx: Ctx = Depends(require("director", "principal", "bursar"))):
    if get_settings().mpesa_env == "simulate":
        return {"simulated": True, "confirmation_url": mpesa.callback_url("c2b/confirmation")}
    if not ctx.tenant.mpesa_shortcode:
        raise HTTPException(422, "Set the paybill number first")
    return mpesa.register_c2b_urls(ctx.tenant.mpesa_shortcode)
