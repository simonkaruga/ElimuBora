"""Parent assistant on WhatsApp and SMS: webhooks, a staff simulator and usage stats."""
import hashlib
import hmac
import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..security import secret_matches
from ..db import get_db
from ..deps import ADMIN, STAFF, Ctx, require
from ..models import AssistantLog
from ..services import assistant, messaging
from ..util import normalize_phone

log = logging.getLogger(__name__)
router = APIRouter(tags=["assistant"])


def _answer(db: Session, phone: str, text: str, channel: str) -> dict:
    out = assistant.reply(db, phone, text, channel)
    messaging.send(db, out["tenant_id"], phone, out["reply"], kind="assistant", channel=channel, reply=True)
    db.commit()
    return out


@router.get("/api/whatsapp/webhook", response_class=PlainTextResponse)
def whatsapp_verify(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"),
                    challenge: str = Query("", alias="hub.challenge")):
    """Meta calls this once when the webhook is registered."""
    if mode == "subscribe" and secret_matches(token, get_settings().whatsapp_verify_token):
        return challenge
    raise HTTPException(403, "Verification failed")


@router.post("/api/whatsapp/webhook")
async def whatsapp_inbound(request: Request, db: Session = Depends(get_db)):
    raw = await request.body()
    secret = get_settings().whatsapp_app_secret
    if not secret and not get_settings().debug:  # unsigned messages could pretend to come from any parent
        raise HTTPException(403, "Set ELIMU_WHATSAPP_APP_SECRET to receive WhatsApp messages")
    if secret:
        sig = request.headers.get("x-hub-signature-256", "")
        good = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, good):
            raise HTTPException(403, "Bad signature")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "Expected JSON")
    handled = 0
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            for m in (change.get("value") or {}).get("messages") or []:
                phone = m.get("from")
                if m.get("type") == "text":
                    text = (m.get("text") or {}).get("body", "")
                elif m.get("type") == "interactive":
                    i = m.get("interactive") or {}
                    text = (i.get("button_reply") or i.get("list_reply") or {}).get("id", "")
                else:
                    text = "menu"  # voice notes, images: answer with the menu
                if phone:
                    _answer(db, phone, text, "whatsapp")
                    handled += 1
    return {"ok": True, "handled": handled}  # Meta only needs a 200


@router.post("/api/sms/inbound", response_class=PlainTextResponse)
def sms_inbound(token: str = Query(""), from_: str = Form(..., alias="from"), text: str = Form(""),
                db: Session = Depends(get_db)):
    """Africa's Talking incoming-SMS callback (shortcode or long number)."""
    if not secret_matches(token, get_settings().inbound_sms_token):
        raise HTTPException(403, "Bad token")
    _answer(db, from_, text, "sms")
    return "OK"


class TryIn(BaseModel):
    phone: str = Field(min_length=9)
    text: str = Field(min_length=1, max_length=500)


@router.post("/api/assistant/try")
def try_assistant(body: TryIn, ctx: Ctx = Depends(require(*STAFF))):
    """Simulator for staff: see exactly what a parent of this school would get. Nothing is sent and no
    M-Pesa prompt goes out."""
    phone = normalize_phone(body.phone)
    if not phone or not any(t.id == ctx.tenant_id for _, t in assistant._children(ctx.db, phone)):
        raise HTTPException(404, "That phone is not a parent at this school")
    out = assistant.reply(ctx.db, phone, body.text, "simulator", simulate=True)
    if out["tenant_id"] not in (None, ctx.tenant_id):
        ctx.db.rollback()  # the parent picked a child at another school: show nothing from there
        raise HTTPException(404, "That child is at another school")
    ctx.db.commit()
    return out


@router.get("/api/assistant/stats")
def assistant_stats(days: int = 30, ctx: Ctx = Depends(require(*STAFF))):
    out = assistant.stats(ctx.db, ctx.tenant_id, days)
    out["whatsapp_live"] = messaging.whatsapp_enabled()
    return out


@router.get("/api/assistant/log")
def assistant_log(limit: int = 50, ctx: Ctx = Depends(require(*ADMIN, "bursar"))):
    rows = ctx.db.scalars(select(AssistantLog).where(AssistantLog.tenant_id == ctx.tenant_id)
                          .order_by(AssistantLog.id.desc()).limit(min(limit, 200))).all()
    return [{"id": r.id, "phone": r.phone, "channel": r.channel, "text_in": r.text_in, "intent": r.intent,
             "text_out": r.text_out, "at": r.created_at} for r in rows]
