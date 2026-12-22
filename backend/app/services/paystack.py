"""Paystack: parents pay school fees by Visa/Mastercard or Airtel Money, into the school's own Paystack account.

A payment is recorded only after Paystack's verify API, called with the school's secret key, says the
transaction succeeded in KES for exactly the amount we asked for. The webhook and the parent's return to the
app only trigger that check, so a forged webhook can at most make us ask Paystack about a real reference.

With mpesa_env=simulate (the single "pretend payments" switch) nothing is sent to Paystack: the checkout link
goes straight back to the app and the charge succeeds, or fails if a test says so.
"""
import logging
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import CardCharge, Learner, SchoolPaystackKeys, Tenant
from ..security import unseal
from ..util import now
from . import errors, payments

log = logging.getLogger("app.paystack")
API = "https://api.paystack.co"
CHANNELS = ["card", "mobile_money"]  # M-Pesa stays on the school's own paybill (Daraja)
METHOD = {"card": "card", "mobile_money": "airtel"}  # in Kenya, Paystack's mobile_money is Airtel Money
PENDING_FOR = timedelta(hours=2)  # after this an unpaid checkout is abandoned


def simulated() -> bool:
    return get_settings().mpesa_env == "simulate"


def secret_for(db: Session, tenant_id: int) -> str | None:
    row = db.get(SchoolPaystackKeys, tenant_id)
    return unseal(row.sealed_secret_key) if row else None


def available(db: Session, tenant_id: int) -> bool:
    """Whether parents of this school see "Pay by card or Airtel Money"."""
    row = db.get(SchoolPaystackKeys, tenant_id)
    return row is not None and (simulated() or unseal(row.sealed_secret_key) is not None)


def new_hook() -> str:
    return secrets.token_urlsafe(24)


def webhook_url(hook: str) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/api/paystack/webhook/{hook}"


def _email(tenant: Tenant, user) -> str:
    """Paystack needs an email; most parents sign in with a phone only."""
    if user is not None and user.email:
        return user.email
    host = urlsplit(get_settings().public_base_url).hostname or "elimubora.local"
    if "." not in host:
        host += ".local"
    return f"parent-{tenant.id}-{user.id if user else 0}@{host}"


def start(db: Session, tenant: Tenant, learner: Learner, amount_cents: int, user) -> CardCharge:
    if amount_cents < 100:
        raise payments.PaymentError("Minimum is KES 1")
    if not available(db, tenant.id):
        raise payments.PaymentError("This school does not take card or Airtel Money payments yet")
    reference = f"EB{tenant.id}-{learner.id}-{secrets.token_hex(6)}"
    back = f"{get_settings().public_base_url.rstrip('/')}/"
    if simulated():
        url = f"{back}?reference={reference}"
    else:
        r = httpx.post(f"{API}/transaction/initialize", timeout=20,
                       headers={"Authorization": f"Bearer {secret_for(db, tenant.id)}"},
                       json={"email": _email(tenant, user), "amount": amount_cents, "currency": "KES",
                             "reference": reference, "callback_url": back, "channels": CHANNELS,
                             "metadata": {"learner": learner.admission_no, "school": tenant.name,
                                          "custom_fields": [{"display_name": "Learner", "variable_name": "learner",
                                                             "value": f"{learner.full_name} ({learner.admission_no})"}]}})
        data = r.json() if r.content else {}
        if r.status_code >= 400 or not data.get("status"):
            raise payments.PaymentError(data.get("message") or "Paystack did not accept the payment")
        url = data["data"]["authorization_url"]
    charge = CardCharge(tenant_id=tenant.id, learner_id=learner.id, reference=reference, amount_cents=amount_cents,
                        authorization_url=url, requested_by=user.id if user else None)
    db.add(charge)
    db.flush()
    return charge


def _fetch(db: Session, charge: CardCharge) -> dict:
    """Paystack's own record of the transaction: status, amount, currency, channel, paid_at, customer."""
    if simulated():
        outcome = getattr(charge, "_simulate", None) or "success"
        return {"status": outcome, "amount": charge.amount_cents, "currency": "KES", "reference": charge.reference,
                "channel": getattr(charge, "_channel", None) or "card", "gateway_response": "Simulated",
                "customer": {}}
    secret = secret_for(db, charge.tenant_id)
    if secret is None:
        raise payments.PaymentError("The school's Paystack keys must be entered again")
    r = httpx.get(f"{API}/transaction/verify/{charge.reference}", timeout=20,
                  headers={"Authorization": f"Bearer {secret}"})
    body = r.json() if r.content else {}
    if r.status_code == 404 or (r.status_code == 400 and not body.get("data")):
        return {"status": "pending"}  # not paid for yet: the parent is still on the checkout page
    r.raise_for_status()
    return body.get("data") or {}


def check(db: Session, charge_id: int, *, simulate: str | None = None, channel: str | None = None) -> CardCharge:
    """Ask Paystack how a checkout ended and, the first time it shows paid, record the payment. Safe to call
    from the webhook, the parent's return and the worker at once: the charge row is locked."""
    charge = db.scalar(select(CardCharge).where(CardCharge.id == charge_id).with_for_update())
    if charge is None or charge.status != "pending":
        return charge
    if simulate:
        charge._simulate, charge._channel = simulate, channel
    data = _fetch(db, charge)
    charge.checked_at = now()
    status = data.get("status")
    if status == "success":
        if data.get("amount") != charge.amount_cents or (data.get("currency") or "KES") != "KES":
            charge.status, charge.result_desc = "failed", "Paystack's amount does not match: check it on Paystack"
            errors.notify(f"ElimuBora: Paystack payment {charge.reference} for school {charge.tenant_id} came back "
                          f"as {data.get('currency')} {data.get('amount')} but {charge.amount_cents} was asked")
            return charge
        method = METHOD.get(data.get("channel") or "", "card")
        customer = data.get("customer") or {}
        name = " ".join(x for x in (customer.get("first_name"), customer.get("last_name")) if x) or None
        p, _ = payments.record(db, charge.tenant_id, amount_cents=charge.amount_cents, method=method,
                               learner_id=charge.learner_id, reference=charge.reference,
                               payer_name=name, payer_phone=customer.get("phone"), raw=data,
                               user_id=charge.requested_by, match_source="auto",
                               notes="Airtel Money via Paystack" if method == "airtel" else "Card via Paystack")
        charge.status, charge.channel, charge.payment_id = "success", data.get("channel"), p.id
        charge.result_desc = data.get("gateway_response")
    elif status in ("failed", "reversed"):
        charge.status, charge.result_desc = "failed", data.get("gateway_response") or "Declined"
    elif status == "abandoned" and charge.created_at < now() - PENDING_FOR:
        charge.status, charge.result_desc = "abandoned", "Not completed"
    elif status in (None, "pending", "ongoing", "processing", "queued", "abandoned") \
            and charge.created_at < now() - timedelta(days=2):
        charge.status, charge.result_desc = "abandoned", "Not completed"
    return charge


def check_pending(db: Session) -> int:
    """Worker: settle checkouts whose webhook never came (the parent closed the browser, Paystack retried late).
    Simulated checkouts are left for the demo buttons, or they would all "succeed" by themselves."""
    if simulated():
        return 0
    ids = db.scalars(select(CardCharge.id).where(CardCharge.status == "pending",
                                                 CardCharge.created_at < now() - timedelta(minutes=5))
                     .order_by(CardCharge.id).limit(200)).all()
    done = 0
    for cid in ids:
        try:
            c = check(db, cid)
            db.commit()
            done += c is not None and c.status == "success"
        except Exception as exc:
            db.rollback()
            errors.record("worker", exc, "paystack check")
            log.warning("paystack check %s: %s", cid, type(exc).__name__)
    return done


def charge_by_reference(db: Session, reference: str, tenant_id: int | None = None) -> CardCharge | None:
    q = select(CardCharge).where(CardCharge.reference == reference)
    if tenant_id is not None:
        q = q.where(CardCharge.tenant_id == tenant_id)
    return db.scalar(q)


def handle_webhook(db: Session, hook: str, body: dict) -> CardCharge | None:
    keys = db.scalar(select(SchoolPaystackKeys).where(SchoolPaystackKeys.hook == hook))
    if keys is None or body.get("event") not in ("charge.success", "charge.failed"):
        return None
    ref = str((body.get("data") or {}).get("reference") or "")
    charge = charge_by_reference(db, ref, keys.tenant_id) if ref else None
    return check(db, charge.id) if charge else None


def out(charge: CardCharge, db: Session) -> dict:
    o = {"reference": charge.reference, "status": charge.status, "amount_cents": charge.amount_cents,
         "result_desc": charge.result_desc, "method": METHOD.get(charge.channel or "", None),
         "authorization_url": charge.authorization_url if charge.status == "pending" else None,
         "simulated": simulated()}
    if charge.payment_id:
        from ..models import Payment
        o["receipt_no"] = db.get(Payment, charge.payment_id).receipt_no
    return o
