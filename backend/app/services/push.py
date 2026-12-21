"""Push notifications to the parent app (Expo).

Events add rows to the outbox (push_outbox) inside their own transaction; the worker sends them in batches.
Expo hands them on to Google (FCM) and Apple (APNs), so the server needs no Google or Apple keys itself:
those are uploaded to the Expo project once (see mobile/README.md).
"""
import logging
import re
from datetime import timedelta

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Guardian, LearnerGuardian, PushDevice, PushMessage, User
from ..util import normalize_phone, now

log = logging.getLogger(__name__)
TOKEN = re.compile(r"^Expo(nent)?PushToken\[[A-Za-z0-9_\-]{10,120}\]$")
MAX_ATTEMPTS = 3
BATCH = 100  # Expo takes up to 100 messages a request
# What a parent is told about by push. Codes, bills to schools and the assistant's chat stay SMS/WhatsApp only.
KINDS = {"receipt", "absence", "bus", "transport", "wallet", "homework", "quiz", "notice", "cbe", "library",
         "refund", "reminder", "deposit", "adjust", "file", "general"}


def valid_token(token: str) -> bool:
    return bool(TOKEN.match(token or ""))


def register(db: Session, user_id: int, token: str, platform: str) -> None:
    """One row per phone. A phone handed to another parent moves to them."""
    d = db.scalar(select(PushDevice).where(PushDevice.token == token))
    if d is None:
        db.add(PushDevice(user_id=user_id, token=token, platform=platform))
    else:
        d.user_id, d.platform, d.last_seen_at = user_id, platform, now()
    db.flush()


def unregister(db: Session, user_id: int, token: str) -> None:
    db.execute(delete(PushDevice).where(PushDevice.user_id == user_id, PushDevice.token == token))


def to_users(db: Session, user_ids, title: str, body: str, kind: str, data: dict | None = None) -> int:
    """Queue one push per phone of these people. The same text to the same phone within ten minutes is queued
    once, so an event that also sends an SMS (which pushes too) is not doubled."""
    ids = {u for u in user_ids if u}
    if not ids:
        return 0
    devices = db.scalars(select(PushDevice).where(PushDevice.user_id.in_(ids))).all()
    if not devices:
        return 0
    title, body = title[:120], body[:1000]
    recent = set(db.scalars(select(PushMessage.token).where(
        PushMessage.token.in_([d.token for d in devices]), PushMessage.body == body,
        PushMessage.created_at > now() - timedelta(minutes=10))).all())
    n = 0
    for d in devices:
        if d.token in recent:
            continue
        db.add(PushMessage(user_id=d.user_id, token=d.token, title=title, body=body, kind=kind, data=data or {}))
        n += 1
    db.flush()
    return n


def to_phone(db: Session, phone: str, title: str, body: str, kind: str, data: dict | None = None) -> int:
    to = normalize_phone(phone)
    if kind not in KINDS or not to:
        return 0
    uid = db.scalar(select(User.id).where(User.phone == to))
    return to_users(db, [uid], title, body, kind, data) if uid else 0


def to_guardians(db: Session, learner_ids, title: str, body: str, kind: str, data: dict | None = None) -> int:
    """Every parent of these learners who has the app, whatever the school's SMS settings (push costs nothing)."""
    ids = list(learner_ids)
    if not ids:
        return 0
    users = db.scalars(select(Guardian.user_id).join(LearnerGuardian, LearnerGuardian.guardian_id == Guardian.id)
                       .where(LearnerGuardian.learner_id.in_(ids), Guardian.user_id.is_not(None))).all()
    return to_users(db, users, title, body, kind, data)


def send_pending(db: Session) -> int:
    """Send what is queued. Called by the worker every few seconds. Returns how many went out."""
    s = get_settings()
    rows = db.scalars(select(PushMessage).where(PushMessage.status == "pending").order_by(PushMessage.id)
                      .limit(BATCH).with_for_update(skip_locked=True)).all()
    if not rows:
        return 0

    sent = 0
    if s.push_provider != "expo":
        for m in rows:
            log.info("push to user %s: %s: %s", m.user_id, m.title, m.body)
            m.status, m.sent_at = "sent", now()
            sent += 1
        db.commit()
        return sent

    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if s.expo_access_token:
        headers["Authorization"] = f"Bearer {s.expo_access_token}"
    payload = [{"to": m.token, "title": m.title, "body": m.body, "data": {**(m.data or {}), "kind": m.kind},
                "sound": "default", "priority": "high", "channelId": "default"} for m in rows]
    try:
        r = httpx.post(s.expo_push_url, json=payload, headers=headers, timeout=15)
        r.raise_for_status()
        tickets = r.json().get("data") or []
    except Exception as exc:  # the push service is down: try again on the next round, up to MAX_ATTEMPTS
        for m in rows:
            m.attempts += 1
            m.error = f"{type(exc).__name__}: {exc}"[:300]
            if m.attempts >= MAX_ATTEMPTS:
                m.status = "failed"
        db.commit()
        log.warning("push: %s", type(exc).__name__)
        return sent
    gone = set()
    for m, t in zip(rows, tickets + [None] * (len(rows) - len(tickets))):
        if t and t.get("status") == "ok":
            m.status, m.sent_at = "sent", now()
            sent += 1
            continue
        m.status = "failed"
        m.error = ((t or {}).get("message") or "No answer for this message")[:300]
        if ((t or {}).get("details") or {}).get("error") == "DeviceNotRegistered":
            gone.add(m.token)  # the app was removed or signed out: stop sending to that phone
    if gone:
        db.execute(delete(PushDevice).where(PushDevice.token.in_(gone)))
    db.commit()
    return sent
