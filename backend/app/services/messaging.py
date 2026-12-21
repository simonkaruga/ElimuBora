"""SMS and WhatsApp. Every message is logged with its cost so the school sees what it spends."""
import logging
import math

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Guardian, LearnerGuardian, Message, Tenant
from ..util import normalize_phone
from . import billing, push

log = logging.getLogger("elimubora.messaging")


def sms_cost(body: str) -> int:
    return max(1, math.ceil(len(body) / 160)) * get_settings().sms_cost_cents


def _send_africastalking(to: str, body: str, sender: str | None) -> tuple[str, str | None, str | None]:
    s = get_settings()
    base = "https://api.sandbox.africastalking.com" if s.at_username == "sandbox" else "https://api.africastalking.com"
    data = {"username": s.at_username, "to": "+" + to, "message": body}
    if sender:
        data["from"] = sender
    r = httpx.post(f"{base}/version1/messaging", data=data, timeout=15,
                   headers={"apiKey": s.at_api_key, "Accept": "application/json"})
    r.raise_for_status()
    recipients = r.json().get("SMSMessageData", {}).get("Recipients", [])
    if recipients and recipients[0].get("status") in ("Success", "Sent"):
        return "sent", recipients[0].get("messageId"), None
    return "failed", None, (recipients[0].get("status") if recipients else "No recipients")


def whatsapp_payload(to: str, body: str, template: str | None = None, code: str | None = None) -> dict:
    """Free text, or an approved template: the OTP one takes the code in its body and copy-code button, the notice
    one takes the whole message as its one variable."""
    s = get_settings()
    if not template:
        return {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": body}}
    if code is not None:
        components = [{"type": "body", "parameters": [{"type": "text", "text": code}]},
                      {"type": "button", "sub_type": "url", "index": "0",
                       "parameters": [{"type": "text", "text": code}]}]
    else:  # template variables cannot hold new lines or long runs of spaces
        components = [{"type": "body", "parameters": [{"type": "text", "text": " ".join(body.split())[:1000]}]}]
    return {"messaging_product": "whatsapp", "to": to, "type": "template",
            "template": {"name": template, "language": {"code": s.whatsapp_template_lang}, "components": components}}


def in_window(db: Session, phone: str) -> bool:
    """Has this parent written to the school's WhatsApp number in the last 24 hours?"""
    from datetime import timedelta
    from ..models import AssistantSession
    from ..util import now
    at = db.scalar(select(AssistantSession.last_inbound_at).where(AssistantSession.phone == phone))
    return at is not None and at > now() - timedelta(hours=24)


def whatsapp_route(db: Session, to: str, kind: str) -> str | None:
    """How a WhatsApp message can reach this phone: "text", "template", or None (skip it; the SMS still goes)."""
    s = get_settings()
    if kind == "otp":
        return "template" if s.whatsapp_otp_template else None  # a code by free text often arrives late or not at all
    if in_window(db, to):
        return "text"
    return "template" if s.whatsapp_notice_template else None


def _send_whatsapp(to: str, body: str, template: str | None = None,
                   code: str | None = None) -> tuple[str, str | None, str | None]:
    s = get_settings()
    r = httpx.post(f"https://graph.facebook.com/v20.0/{s.whatsapp_phone_number_id}/messages",
                   headers={"Authorization": f"Bearer {s.whatsapp_token}"}, timeout=15,
                   json=whatsapp_payload(to, body, template, code))
    if r.status_code >= 400:
        return "failed", None, r.text[:300]
    return "sent", r.json().get("messages", [{}])[0].get("id"), None


def send(db: Session, tenant_id: int | None, phone: str, body: str, kind: str = "general",
         learner_id: int | None = None, channel: str = "sms", code: str | None = None,
         reply: bool = False) -> Message | None:
    """reply: an answer to a message the parent just sent, so free text always reaches them.
    code: for kind="otp", the code itself, for the WhatsApp authentication template."""
    to = normalize_phone(phone)
    if not to:
        return None
    s = get_settings()
    route = None
    if channel == "whatsapp":
        if not (s.whatsapp_token and s.whatsapp_phone_number_id):
            return None
        route = "text" if reply else whatsapp_route(db, to, kind)
        if route is None:
            return None
    if tenant_id and channel != "whatsapp" and kind in push.KINDS:
        tenant = db.get(Tenant, tenant_id)
        text = body[len(tenant.name) + 2:] if body.startswith(f"{tenant.name}: ") else body
        push.to_phone(db, to, tenant.name, text, kind, {"learner_id": learner_id} if learner_id else None)
    if tenant_id and kind not in billing.ALWAYS_SENT and not billing.allows(db.get(Tenant, tenant_id), "messaging"):
        return None  # SMS and WhatsApp are not in the school's plan
    msg = Message(tenant_id=tenant_id, channel=channel, to_phone=to, body=body, kind=kind,
                  learner_id=learner_id, cost_cents=sms_cost(body) if channel == "sms" else 0)
    db.add(msg)
    try:
        if channel == "whatsapp":
            template = None if route == "text" else (s.whatsapp_otp_template if kind == "otp"
                                                     else s.whatsapp_notice_template)
            msg.status, msg.provider_ref, msg.error = _send_whatsapp(to, body, template,
                                                                     code if kind == "otp" else None)
        elif s.sms_provider == "africastalking" and s.at_api_key:
            sender = db.get(Tenant, tenant_id).sms_sender_id if tenant_id else None
            msg.status, msg.provider_ref, msg.error = _send_africastalking(to, body, sender or s.at_sender_id or None)
        else:
            log.info("SMS to %s: %s", to, body)
            msg.status = "sent"
    except Exception as exc:  # a failed SMS must never break a payment or a login
        msg.status, msg.error = "failed", str(exc)[:300]
    db.flush()
    return msg


def whatsapp_enabled() -> bool:
    s = get_settings()
    return bool(s.whatsapp_token and s.whatsapp_phone_number_id)


def guardian_phones(db: Session, learner_id: int, primary_only: bool = False) -> list[str]:
    q = (select(Guardian.phone, LearnerGuardian.is_primary)
         .join(LearnerGuardian, LearnerGuardian.guardian_id == Guardian.id)
         .where(LearnerGuardian.learner_id == learner_id))
    rows = db.execute(q).all()
    if primary_only:
        prim = [p for p, is_p in rows if is_p]
        rows = [(p, True) for p in (prim or [r[0] for r in rows[:1]])]
    seen, out = set(), []
    for p, _ in rows:
        n = normalize_phone(p)
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def render(template: str, **values) -> str:
    out = template
    for k, v in values.items():
        out = out.replace("{" + k + "}", str(v))
    return out
