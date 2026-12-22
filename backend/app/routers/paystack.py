"""Paystack webhook (one URL per school) and the offline simulator."""
import logging

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import FINANCE, Ctx, require
from ..services import errors, paystack

router = APIRouter(prefix="/api/paystack", tags=["paystack"])
log = logging.getLogger("elimubora.paystack")


@router.post("/webhook/{hook}")
def webhook(hook: str, body: dict = Body(...), db: Session = Depends(get_db)):
    """Paystack posts charge events here. Nothing in the body is trusted: the charge is checked with Paystack."""
    try:
        paystack.handle_webhook(db, hook, body)
        db.commit()
    except Exception as exc:  # answer 200 anyway: the worker checks pending charges again
        db.rollback()
        errors.record("api", exc, "paystack webhook")
        log.exception("Paystack webhook failed")
    return {"ok": True}


@router.post("/simulate/{reference}")
def simulate(reference: str, success: bool = True, channel: str = "card",
             ctx: Ctx = Depends(require(*FINANCE, "parent"))):
    """mpesa_env=simulate only: finish a checkout as if the parent paid (or was declined) on Paystack."""
    if not paystack.simulated():
        raise HTTPException(404, "Not available")
    charge = paystack.charge_by_reference(ctx.db, reference, ctx.tenant_id)
    if charge is None:
        raise HTTPException(404, "Unknown payment")
    charge = paystack.check(ctx.db, charge.id, simulate="success" if success else "failed",
                            channel="mobile_money" if channel == "airtel" else "card")
    ctx.db.commit()
    return paystack.out(charge, ctx.db)
