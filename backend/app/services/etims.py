"""KRA eTIMS: every fee invoice signed by KRA's Online Sales Control Unit (OSCU), and a credit note when one is voided.

Invoices are written to an outbox (EtimsInvoice) in the same transaction as the invoice, with the school's own
gapless number, and the worker sends them strictly in number order: an invoice is never lost when KRA is down, and
never numbered twice. Tax codes follow KRA's TIS specification v2.0: A exempt, B 16%, C zero-rated, D non-VAT,
E 8%. School fees are exempt (A) unless the school says otherwise.

etims_env=simulate signs locally and sends nothing. The OSCU field and endpoint names below are from KRA's OSCU API
guide as published by integrators, not from KRA's own document: check them against the specification KRA issues
with sandbox access before turning on production.
"""
import logging
import secrets
import string
from datetime import datetime, timedelta
from urllib.parse import quote

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import EtimsInvoice, Invoice, Learner, Tenant
from ..util import next_number, now
from .mpesa import EAT

log = logging.getLogger("app.etims")
RATES = {"A": 0, "B": 16, "C": 0, "D": 0, "E": 8}
CODES = "ABCDE"
BACKOFF = [timedelta(minutes=m) for m in (1, 5, 15, 60)]  # then hourly
VERIFY = "https://etims.kra.go.ke/common/link/etims/receipt/indexEtimsReceiptData?Data="


def conf(t: Tenant) -> dict:
    c = dict((t.settings or {}).get("etims") or {})
    c.setdefault("tin", (t.settings or {}).get("kra_pin"))
    c.setdefault("bhf_id", "00")
    c.setdefault("tax_code", "A")
    return c


def enabled(t: Tenant) -> bool:
    c = conf(t)
    return bool(c.get("on") and c.get("tin"))


def _base() -> str:
    return "https://etims-api.kra.go.ke/etims-api" if get_settings().etims_env == "production" \
        else "https://etims-api-sbx.kra.go.ke/etims-api"


def _money(cents: int) -> float:
    return round(cents / 100, 2)


def _tax(cents: int, code: str) -> int:
    """VAT inside a tax-inclusive amount."""
    rate = RATES[code]
    return round(cents * rate / (100 + rate)) if rate else 0


def build(t: Tenant, inv: Invoice, learner: Learner, label: str, invc_no: int, org_no: int | None) -> dict:
    """The sale as eTIMS wants it. Discounts (negative lines) are shared over the fee lines they reduce."""
    c = conf(t)
    code = c["tax_code"] if c["tax_code"] in RATES else "A"
    fees = [l for l in inv.lines if l.amount_cents > 0]
    gross, discount = sum(l.amount_cents for l in fees), -sum(l.amount_cents for l in inv.lines if l.amount_cents < 0)
    discount = min(discount, gross)
    items, left = [], discount
    for i, l in enumerate(fees, 1):
        share = left if i == len(fees) else (discount * l.amount_cents // gross if gross else 0)
        left -= share
        net = l.amount_cents - share
        items.append({"itemSeq": i, "itemCd": f"EB{l.vote_head_id or 0:06d}", "itemClsCd": c.get("item_class_code") or "",
                      "itemNm": l.description[:200], "bcd": None, "pkgUnitCd": "NT", "pkg": 1, "qtyUnitCd": "U",
                      "qty": 1, "prc": _money(l.amount_cents), "splyAmt": _money(l.amount_cents),
                      "dcRt": round(100 * share / l.amount_cents, 2) if share else 0, "dcAmt": _money(share),
                      "taxTyCd": code, "taxblAmt": _money(net), "taxAmt": _money(_tax(net, code)),
                      "totAmt": _money(net)})
    total = gross - discount
    when = datetime.now(EAT)
    body = {"invcNo": invc_no, "orgInvcNo": org_no or 0, "custTin": None,
            "custNm": f"{learner.full_name} ({learner.admission_no})"[:60], "salesTyCd": "N",
            "rcptTyCd": "S" if label == "NS" else "R", "pmtTyCd": "01", "salesSttsCd": "02",
            "cfmDt": f"{when:%Y%m%d%H%M%S}", "salesDt": f"{inv.issued_on:%Y%m%d}", "cnclReqDt": None, "cnclDt": None,
            "rfdDt": f"{when:%Y%m%d%H%M%S}" if label == "NC" else None, "rfdRsnCd": "06" if label == "NC" else None,
            "totItemCnt": len(items), "totTaxblAmt": _money(total), "totTaxAmt": _money(_tax(total, code)),
            "totAmt": _money(total), "prchrAcptcYn": "N", "remark": inv.number,
            "regrId": "elimubora", "regrNm": "ElimuBora", "modrId": "elimubora", "modrNm": "ElimuBora",
            "receipt": {"custTin": None, "rcptPbctDt": f"{when:%Y%m%d%H%M%S}", "trdeNm": t.name[:60],
                        "adrs": (t.address or "")[:200], "topMsg": t.name[:60], "btmMsg": "Thank you",
                        "prchrAcptcYn": "N"},
            "itemList": items}
    for k in CODES:
        amt = total if k == code else 0
        body[f"taxblAmt{k}"], body[f"taxRt{k}"], body[f"taxAmt{k}"] = _money(amt), RATES[k], _money(_tax(amt, k))
    return body


def queue_invoice(db: Session, inv: Invoice) -> EtimsInvoice | None:
    """Called in the transaction that creates the invoice. Opening balances are not sales and are left out."""
    t = db.get(Tenant, inv.tenant_id)
    if not enabled(t) or inv.kind == "opening_balance" or inv.total_cents <= 0:
        return None
    no = next_number(db, t.id, "etims")
    row = EtimsInvoice(tenant_id=t.id, invoice_id=inv.id, label="NS", invc_no=no,
                       payload=build(t, inv, db.get(Learner, inv.learner_id), "NS", no, None))
    db.add(row)
    db.flush()
    return row


def queue_credit(db: Session, inv: Invoice) -> EtimsInvoice | None:
    """A voided invoice that KRA has (or will have) is cancelled with a credit note, never deleted."""
    sale = db.scalar(select(EtimsInvoice).where(EtimsInvoice.invoice_id == inv.id, EtimsInvoice.label == "NS"))
    if sale is None or db.scalar(select(EtimsInvoice.id).where(EtimsInvoice.invoice_id == inv.id,
                                                               EtimsInvoice.label == "NC")):
        return None
    t = db.get(Tenant, inv.tenant_id)
    no = next_number(db, t.id, "etims")
    row = EtimsInvoice(tenant_id=t.id, invoice_id=inv.id, label="NC", invc_no=no, org_invc_no=sale.invc_no,
                       payload=build(t, inv, db.get(Learner, inv.learner_id), "NC", no, sale.invc_no))
    db.add(row)
    db.flush()
    return row


class EtimsError(Exception):
    pass


def _post(path: str, c: dict, body: dict, key: bool = True) -> dict:
    headers = {"tin": c["tin"], "bhfId": c["bhf_id"]}
    if key:
        headers["cmcKey"] = c.get("cmc_key") or ""
    try:
        r = httpx.post(f"{_base()}/{path}", json=body, headers=headers, timeout=20)
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise EtimsError(f"KRA could not be reached ({type(exc).__name__})")
    if str(data.get("resultCd")) != "000":
        raise EtimsError(f"KRA said {data.get('resultCd')}: {data.get('resultMsg') or 'no reason given'}"[:300])
    return data.get("data") or {}


def initialize(t: Tenant) -> dict:
    """Register the device with KRA once, and keep the key it gives back. Simulated: a local pretend device."""
    c = conf(t)
    if get_settings().etims_env == "simulate":
        return {"cmc_key": "SIM-" + secrets.token_hex(8), "cu_id": f"KRACU0SIM{t.id:06d}"}
    if not c.get("device_serial"):
        raise EtimsError("Enter the device serial number KRA gave the school")
    info = (_post("selectInitOsdcInfo", c, {"tin": c["tin"], "bhfId": c["bhf_id"], "dvcSrlNo": c["device_serial"]},
                  key=False).get("info") or {})
    if not info.get("cmcKey"):
        raise EtimsError("KRA did not return a device key")
    return {"cmc_key": info["cmcKey"], "cu_id": info.get("sdcId")}


def _sign(t: Tenant, row: EtimsInvoice) -> dict:
    c = conf(t)
    if get_settings().etims_env == "simulate":
        abc = string.ascii_uppercase + "234567"
        return {"curRcptNo": row.invc_no, "totRcptNo": row.invc_no,
                "intrlData": "".join(secrets.choice(abc) for _ in range(26)),
                "rcptSign": "".join(secrets.choice(abc) for _ in range(16)),
                "sdcDateTime": f"{datetime.now(EAT):%Y%m%d%H%M%S}"}
    return _post("saveTrnsSalesOsdc", c, row.payload)


def _due(row: EtimsInvoice) -> bool:
    if row.tried_at is None:
        return True
    return now() - row.tried_at >= BACKOFF[min(row.attempts - 1, len(BACKOFF) - 1)]


def send_tenant(db: Session, tenant_id: int, force: bool = False) -> dict:
    """Send this school's waiting invoices in number order; stop at the first that KRA does not sign."""
    t = db.get(Tenant, tenant_id)
    signed = 0
    while True:
        # one sender per school at a time, so the numbers reach KRA in order
        if not db.scalar(text("SELECT pg_try_advisory_xact_lock(60093, :t)"), {"t": tenant_id}):
            db.rollback()
            break
        row = db.scalar(select(EtimsInvoice).where(EtimsInvoice.tenant_id == tenant_id,
                                                   EtimsInvoice.status == "queued")
                        .order_by(EtimsInvoice.invc_no).limit(1).with_for_update())
        if row is None or not (force or _due(row)):
            db.rollback()
            break
        row.attempts, row.tried_at = row.attempts + 1, now()
        try:
            data = _sign(t, row)
        except EtimsError as exc:
            row.last_error = str(exc)[:300]
            db.commit()
            break
        cu = conf(t).get("cu_id") or "KRACU"
        row.status, row.last_error, row.signed_at = "signed", None, now()
        row.receipt_no = int(data.get("curRcptNo") or 0) or None
        row.internal_data, row.signature = data.get("intrlData"), data.get("rcptSign")
        row.cu_invoice_no = f"{cu}/{data.get('totRcptNo') or row.invc_no}"
        db.commit()
        signed += 1
        force = False  # a forced retry only skips the wait for the first one
    return {"signed": signed}


def send_pending(db: Session) -> int:
    """Worker chore: every school with something waiting."""
    total = 0
    for tid in db.scalars(select(EtimsInvoice.tenant_id).where(EtimsInvoice.status == "queued").distinct()).all():
        try:
            total += send_tenant(db, tid)["signed"]
        except Exception:  # one school's trouble does not hold up the rest
            db.rollback()
            log.exception("eTIMS send failed for school %s", tid)
    return total


def verify_url(t: Tenant, row: EtimsInvoice) -> str | None:
    if not row.signature:
        return None
    c = conf(t)
    return VERIFY + quote(f"{c['tin']}{c['bhf_id']}{row.signature}")


def row_out(t: Tenant, row: EtimsInvoice) -> dict:
    return {"id": row.id, "invoice_id": row.invoice_id, "label": row.label, "invc_no": row.invc_no,
            "org_invc_no": row.org_invc_no, "status": row.status, "attempts": row.attempts, "error": row.last_error,
            "cu_invoice_no": row.cu_invoice_no, "signature": row.signature, "internal_data": row.internal_data,
            "signed_at": row.signed_at, "created_at": row.created_at, "verify_url": verify_url(t, row),
            "total_cents": round(float(row.payload.get("totAmt", 0)) * 100)}


def for_invoice(db: Session, t: Tenant, invoice_id: int) -> list[dict]:
    return [row_out(t, r) for r in db.scalars(select(EtimsInvoice).where(EtimsInvoice.invoice_id == invoice_id)
                                              .order_by(EtimsInvoice.invc_no))]


def summary(db: Session, tenant_id: int) -> dict:
    counts = dict(db.execute(select(EtimsInvoice.status, func.count()).where(EtimsInvoice.tenant_id == tenant_id)
                             .group_by(EtimsInvoice.status)).all())
    first = db.scalar(select(EtimsInvoice).where(EtimsInvoice.tenant_id == tenant_id, EtimsInvoice.status == "queued")
                      .order_by(EtimsInvoice.invc_no).limit(1))
    return {"signed": counts.get("signed", 0), "queued": counts.get("queued", 0),
            "oldest_waiting": first.created_at if first else None, "error": first.last_error if first else None}
