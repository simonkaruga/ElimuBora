"""M-Pesa Daraja: C2B paybill callbacks, STK push, and an offline simulator.

mpesa_env=simulate never touches Safaricom: STK requests are completed through the same callback
handler Safaricom would call, so the code path you test is the one that runs in production.
"""
import base64
import uuid
from datetime import datetime, timezone, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Learner, Payment, StkRequest, Tenant
from ..util import normalize_phone
from . import payments, wallet

EAT = timezone(timedelta(hours=3))


def _base() -> str:
    return "https://api.safaricom.co.ke" if get_settings().mpesa_env == "production" else "https://sandbox.safaricom.co.ke"


def _token(auth: tuple[str, str] | None = None) -> str:
    """An access token for the server's Daraja app, or for another app (a school's own payout keys)."""
    s = get_settings()
    r = httpx.get(f"{_base()}/oauth/v1/generate?grant_type=client_credentials",
                  auth=auth or (s.mpesa_consumer_key, s.mpesa_consumer_secret), timeout=15)
    r.raise_for_status()
    return r.json()["access_token"]


def callback_url(path: str) -> str:
    s = get_settings()
    return f"{s.public_base_url.rstrip('/')}/api/mpesa/{path}?token={s.mpesa_callback_token}"


def register_c2b_urls(shortcode: str) -> dict:
    r = httpx.post(f"{_base()}/mpesa/c2b/v2/registerurl", timeout=15,
                   headers={"Authorization": f"Bearer {_token()}"},
                   json={"ShortCode": shortcode, "ResponseType": "Completed",
                         "ConfirmationURL": callback_url("c2b/confirmation"),
                         "ValidationURL": callback_url("c2b/validation")})
    return r.json()


def parse_mpesa_time(value) -> datetime:
    try:
        return datetime.strptime(str(value), "%Y%m%d%H%M%S").replace(tzinfo=EAT)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)


def handle_c2b_confirmation(db: Session, body: dict) -> Payment | None:
    shortcode = str(body.get("BusinessShortCode", ""))
    if shortcode == get_settings().platform_paybill:  # a school paying ElimuBora, not a parent paying a school
        from . import billing
        billing.handle_c2b(db, body)
        return None
    tenant = db.scalar(select(Tenant).where(Tenant.mpesa_shortcode == shortcode))
    if tenant is None:
        return None
    name = " ".join(x for x in (body.get("FirstName"), body.get("MiddleName"), body.get("LastName")) if x)
    amount = round(float(body.get("TransAmount", 0)) * 100)
    if body.get("TransID"):
        wallet.one_at_a_time(db, tenant.id, body["TransID"])
    learner = wallet.learner_for_ref(db, tenant.id, body.get("BillRefNumber"))
    if learner and body.get("TransID") and amount > 0:
        wallet.from_mpesa(db, learner, amount, body["TransID"], note=f"Paybill {body.get('BillRefNumber')}")
        return None
    try:
        p, _ = payments.record(db, tenant.id, amount_cents=amount, method="mpesa", reference=body.get("TransID"),
                               bill_ref=body.get("BillRefNumber"), payer_name=name or None,
                               payer_phone=str(body.get("MSISDN", "")),
                               received_at=parse_mpesa_time(body.get("TransTime")), raw=body)
    except payments.PocketMoney:  # the top-up prompt's own result came first
        return None
    return p


def request_stk(shortcode: str | None, passkey: str, msisdn: str, amount: int, account_ref: str,
                description: str) -> tuple[str, str]:
    """Ask Safaricom to prompt a phone for its PIN. Returns (merchant_request_id, checkout_request_id)."""
    if get_settings().mpesa_env == "simulate":
        return f"SIM-{uuid.uuid4().hex[:10]}", f"ws_CO_SIM_{uuid.uuid4().hex[:16]}"
    if not shortcode:
        raise payments.PaymentError("This school has not set up its M-Pesa paybill yet")
    ts = datetime.now(EAT).strftime("%Y%m%d%H%M%S")
    password = base64.b64encode(f"{shortcode}{passkey}{ts}".encode()).decode()
    r = httpx.post(f"{_base()}/mpesa/stkpush/v1/processrequest", timeout=20,
                   headers={"Authorization": f"Bearer {_token()}"},
                   json={"BusinessShortCode": shortcode, "Password": password, "Timestamp": ts,
                         "TransactionType": "CustomerPayBillOnline", "Amount": amount, "PartyA": msisdn,
                         "PartyB": shortcode, "PhoneNumber": msisdn, "CallBackURL": callback_url("stk/callback"),
                         "AccountReference": account_ref[:12], "TransactionDesc": description})
    data = r.json()
    if r.status_code >= 400 or data.get("ResponseCode") != "0":
        raise payments.PaymentError(data.get("errorMessage") or data.get("ResponseDescription") or "STK push failed")
    return data["MerchantRequestID"], data["CheckoutRequestID"]


def stk_push(db: Session, tenant: Tenant, learner, phone: str, amount_cents: int, user_id: int | None,
             purpose: str = "fees") -> StkRequest:
    """purpose: "fees", or "wallet" for the learner's pocket money."""
    s = get_settings()
    msisdn = normalize_phone(phone)
    if not msisdn:
        raise payments.PaymentError("Enter a valid Safaricom number")
    if amount_cents < 100:
        raise payments.PaymentError("Minimum is KES 1")
    amount = amount_cents // 100
    merchant, checkout = request_stk(tenant.mpesa_shortcode, s.mpesa_passkey, msisdn, amount,
                                     wallet.account_ref(learner) if purpose == "wallet" else learner.admission_no,
                                     "Pocket money" if purpose == "wallet" else "School fees")
    req = StkRequest(tenant_id=tenant.id, learner_id=learner.id, phone=msisdn, amount_cents=amount * 100,
                     merchant_request_id=merchant, checkout_request_id=checkout, requested_by=user_id, purpose=purpose)
    db.add(req)
    db.flush()
    return req


def handle_stk_callback(db: Session, body: dict) -> StkRequest | None:
    cb = body.get("Body", {}).get("stkCallback", {})
    req = db.scalar(select(StkRequest).where(StkRequest.checkout_request_id == cb.get("CheckoutRequestID"))
                    .with_for_update())  # the same result sent twice at once is handled once
    if req is None:  # not a school-fees prompt: perhaps a school paying ElimuBora
        from . import billing
        billing.handle_stk_callback(db, body)
        return None
    if req.status != "pending":
        return req  # unknown or already processed: idempotent
    req.result_desc = cb.get("ResultDesc")
    if int(cb.get("ResultCode", 1)) != 0:
        req.status = "failed"
        db.flush()
        return req
    meta = {i.get("Name"): i.get("Value") for i in cb.get("CallbackMetadata", {}).get("Item", [])}
    amount, reference = round(float(meta.get("Amount", 0)) * 100), str(meta.get("MpesaReceiptNumber"))
    wallet.one_at_a_time(db, req.tenant_id, reference)
    if req.purpose == "wallet":
        t, _ = wallet.from_mpesa(db, db.get(Learner, req.learner_id), amount, reference, note="M-Pesa top-up",
                                 user_id=req.requested_by, certain=True)
        req.status, req.wallet_txn_id = "success", t.id
        db.flush()
        return req
    p, _ = payments.record(db, req.tenant_id, amount_cents=amount, method="mpesa", reference=reference,
                           learner_id=req.learner_id, payer_phone=str(meta.get("PhoneNumber", req.phone)),
                           received_at=parse_mpesa_time(meta.get("TransactionDate")), raw=body, match_source="auto")
    if p.status == "unmatched":  # it came in through the paybill first, with an account number we could not read
        payments.assign(db, p, req.learner_id, req.requested_by, "auto")
    req.status = "success"
    req.payment_id = p.id
    db.flush()
    return req


def simulated_stk_callback(req: StkRequest, success: bool = True) -> dict:
    items = [{"Name": "Amount", "Value": req.amount_cents / 100},
             {"Name": "MpesaReceiptNumber", "Value": "S" + uuid.uuid4().hex[:9].upper()},
             {"Name": "TransactionDate", "Value": int(datetime.now(EAT).strftime("%Y%m%d%H%M%S"))},
             {"Name": "PhoneNumber", "Value": int(req.phone)}]
    cb = {"MerchantRequestID": req.merchant_request_id, "CheckoutRequestID": req.checkout_request_id,
          "ResultCode": 0 if success else 1032,
          "ResultDesc": "The service request is processed successfully." if success else "Request cancelled by user"}
    if success:
        cb["CallbackMetadata"] = {"Item": items}
    return {"Body": {"stkCallback": cb}}
