"""Fixed-asset register: tag, place and custodian of everything the school owns, its cost in the books, depreciation
run month by month, and disposal with the gain or loss. Every step posts a balanced journal entry.

Straight line spreads (cost - salvage) evenly over the useful life by whole months. Reducing balance takes a yearly
rate of the remaining book value, by whole months too. Land has no life and is never depreciated.
"""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..deps import ADMIN, FINANCE, STAFF, Ctx, require
from ..models import FixedAsset
from ..services import ledger
from ..util import audit

router = APIRouter(prefix="/api/accounting/assets", tags=["fixed assets"])
CATEGORIES = ("land", "buildings", "furniture", "computers", "vehicles", "equipment", "books", "other")
# Where the money for an asset came from, as the account credited when it is recorded.
PAID_FROM = {"bank": "1020", "cash": "1000", "mpesa": "1010", "payable": "2200", "donation": "3100",
             "government": "3100", "opening": "3000"}


def months_between(a: date, b: date) -> int:
    """Whole months from a to b (0 if b is before a). An asset bought on any day of a month counts that month."""
    return max(0, (b.year - a.year) * 12 + b.month - a.month + 1) if b >= a else 0


def due_to(a: FixedAsset, upto: date) -> int:
    """Total depreciation that should have been charged on the asset by the end of `upto`'s month."""
    if not a.life_years and not (a.method == "reducing" and a.rate_percent):
        return 0
    end = min(upto, a.disposed_on) if a.disposed_on else upto
    months = months_between(a.acquired_on, end)
    base = a.cost_cents - a.salvage_cents
    if base <= 0 or months <= 0:
        return 0
    if a.method == "reducing" and a.rate_percent:
        monthly = (1 - a.rate_percent / 100) ** (1 / 12)
        return min(base, round(a.cost_cents * (1 - monthly ** months)))
    return min(base, round(base * months / (a.life_years * 12)))


def asset_out(a: FixedAsset) -> dict:
    return {"id": a.id, "tag": a.tag, "name": a.name, "category": a.category, "location": a.location,
            "custodian": a.custodian, "serial_no": a.serial_no, "acquired_on": a.acquired_on, "cost_cents": a.cost_cents,
            "salvage_cents": a.salvage_cents, "life_years": a.life_years, "method": a.method,
            "rate_percent": a.rate_percent, "funding": a.funding, "depreciated_cents": a.depreciated_cents,
            "book_value_cents": a.cost_cents - a.depreciated_cents, "depreciated_to": a.depreciated_to,
            "status": a.status, "disposed_on": a.disposed_on, "proceeds_cents": a.proceeds_cents, "note": a.note}


class AssetIn(BaseModel):
    tag: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=2, max_length=200)
    category: str = Field(pattern=f"^({'|'.join(CATEGORIES)})$")
    location: str | None = Field(None, max_length=120)
    custodian: str | None = Field(None, max_length=120)
    serial_no: str | None = Field(None, max_length=80)
    acquired_on: date
    cost_cents: int = Field(gt=0)
    salvage_cents: int = Field(0, ge=0)
    life_years: float | None = Field(None, gt=0, le=100)
    method: str = Field("straight", pattern="^(straight|reducing)$")
    rate_percent: float | None = Field(None, gt=0, le=100)
    paid_from: str = Field("bank", pattern=f"^({'|'.join(PAID_FROM)})$")
    note: str | None = Field(None, max_length=2000)


@router.get("")
def register(status: str = "active", ctx: Ctx = Depends(require(*STAFF))):
    q = select(FixedAsset).where(FixedAsset.tenant_id == ctx.tenant_id)
    if status != "all":
        q = q.where(FixedAsset.status == status)
    rows = ctx.db.scalars(q.order_by(FixedAsset.category, FixedAsset.tag)).all()
    by: dict[str, dict] = {}
    for a in rows:
        c = by.setdefault(a.category, {"category": a.category, "count": 0, "cost_cents": 0, "book_value_cents": 0})
        c["count"] += 1
        c["cost_cents"] += a.cost_cents if a.status == "active" else 0
        c["book_value_cents"] += a.cost_cents - a.depreciated_cents if a.status == "active" else 0
    return {"assets": [asset_out(a) for a in rows], "categories": list(by.values()),
            "cost_cents": sum(c["cost_cents"] for c in by.values()),
            "book_value_cents": sum(c["book_value_cents"] for c in by.values())}


@router.post("")
def add_asset(body: AssetIn, ctx: Ctx = Depends(require(*FINANCE))):
    if body.salvage_cents >= body.cost_cents:
        raise HTTPException(422, "The value at the end of its life must be less than the cost")
    if body.method == "reducing" and not body.rate_percent:
        raise HTTPException(422, "Give the yearly rate for reducing balance")
    if body.category == "land":
        body.life_years, body.rate_percent, body.method = None, None, "straight"
    if ctx.db.scalar(select(FixedAsset.id).where(FixedAsset.tenant_id == ctx.tenant_id, FixedAsset.tag == body.tag.strip())):
        raise HTTPException(409, f"Tag {body.tag} is already used")
    data = body.model_dump(exclude={"paid_from"})
    a = FixedAsset(tenant_id=ctx.tenant_id, **data, funding={"donation": "donation", "government": "government",
                                                             "opening": "opening"}.get(body.paid_from, "purchase"))
    a.tag = a.tag.strip()
    ctx.db.add(a)
    ctx.db.flush()
    src = PAID_FROM[body.paid_from]
    try:
        ledger.ensure_cash(ctx.db, ctx.tenant_id, src, body.cost_cents)
        ledger.post(ctx.db, ctx.tenant_id, body.acquired_on, f"Asset {a.tag}: {a.name}", "asset", a.id,
                    [(ledger.account(ctx.db, ctx.tenant_id, "1500"), body.cost_cents, 0),
                     (ledger.account(ctx.db, ctx.tenant_id, src), 0, body.cost_cents)])
    except ValueError as e:  # a closed period, or not enough cash in the box
        raise HTTPException(409, str(e))
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "asset.added", "asset", a.id, tag=a.tag, cost_cents=a.cost_cents)
    ctx.db.commit()
    return asset_out(a)


class EditIn(BaseModel):
    location: str | None = Field(None, max_length=120)
    custodian: str | None = Field(None, max_length=120)
    note: str | None = Field(None, max_length=2000)


@router.patch("/{asset_id}")
def move_asset(asset_id: int, body: EditIn, ctx: Ctx = Depends(require(*FINANCE, "deputy"))):
    """Moving an asset or handing it to someone else: not a money change, so it is just recorded."""
    a = ctx.get(FixedAsset, asset_id, lock=True)
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if getattr(a, k) != v}
    for k, v in changes.items():
        setattr(a, k, v)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "asset.moved", "asset", a.id, **changes)
    ctx.db.commit()
    return asset_out(a)


class RunIn(BaseModel):
    upto: date  # the last day of the month to charge to


@router.post("/depreciate")
def depreciate(body: RunIn, ctx: Ctx = Depends(require(*FINANCE))):
    """Charge depreciation for every active asset up to a month end. Running it twice charges nothing twice."""
    if body.upto > date.today():
        raise HTTPException(422, "Depreciation cannot be charged for a month that has not ended")
    rows = ctx.db.scalars(select(FixedAsset).where(FixedAsset.tenant_id == ctx.tenant_id,
                                                   FixedAsset.status == "active").with_for_update()).all()
    total, charged = 0, 0
    for a in rows:
        amt = due_to(a, body.upto) - a.depreciated_cents
        if amt > 0:
            a.depreciated_cents += amt
            total += amt
            charged += 1
        a.depreciated_to = max(a.depreciated_to or body.upto, body.upto)
    if total:
        try:
            ledger.post(ctx.db, ctx.tenant_id, body.upto, f"Depreciation to {body.upto:%b %Y}", "depreciation", None,
                        [(ledger.account(ctx.db, ctx.tenant_id, "5200"), total, 0),
                         (ledger.account(ctx.db, ctx.tenant_id, "1590"), 0, total)])
        except ValueError as e:
            raise HTTPException(409, str(e))
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "asset.depreciated", "tenant", ctx.tenant_id, upto=str(body.upto),
          total_cents=total)
    ctx.db.commit()
    return {"assets": charged, "total_cents": total}


class DisposeIn(BaseModel):
    disposed_on: date
    proceeds_cents: int = Field(0, ge=0)
    received_into: str = Field("bank", pattern="^(bank|cash|mpesa)$")
    note: str | None = Field(None, max_length=2000)


@router.post("/{asset_id}/dispose")
def dispose(asset_id: int, body: DisposeIn, ctx: Ctx = Depends(require(*ADMIN, "bursar"))):
    """Sold, written off or stolen. Depreciation is brought up to the day; the difference between what it fetched and
    its book value is a gain or a loss."""
    a = ctx.get(FixedAsset, asset_id, lock=True)
    if a.status != "active":
        raise HTTPException(409, "This asset is already disposed of")
    if body.disposed_on < a.acquired_on or body.disposed_on > date.today():
        raise HTTPException(422, "Check the disposal date")
    catch_up = due_to(a, body.disposed_on) - a.depreciated_cents
    a.depreciated_cents += max(catch_up, 0)
    book = a.cost_cents - a.depreciated_cents
    gain = body.proceeds_cents - book
    L = lambda code: ledger.account(ctx.db, ctx.tenant_id, code)  # noqa: E731
    lines = [(L("1590"), a.depreciated_cents, 0), (L("1500"), 0, a.cost_cents)]
    if catch_up > 0:
        lines += [(L("5200"), catch_up, 0), (L("1590"), 0, catch_up)]
    if body.proceeds_cents:
        lines.append((L(PAID_FROM[body.received_into]), body.proceeds_cents, 0))
    lines.append((L("4R03"), 0, gain) if gain > 0 else (L("4R03"), -gain, 0))
    try:
        ledger.post(ctx.db, ctx.tenant_id, body.disposed_on, f"Disposal of asset {a.tag}: {a.name}", "asset_disposal",
                    a.id, lines)
    except ValueError as e:
        raise HTTPException(409, str(e))
    a.status, a.disposed_on, a.proceeds_cents = "disposed", body.disposed_on, body.proceeds_cents
    if body.note:
        a.note = ((a.note or "") + "\n" + body.note).strip()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "asset.disposed", "asset", a.id, proceeds_cents=body.proceeds_cents,
          gain_cents=gain)
    ctx.db.commit()
    return {**asset_out(a), "gain_cents": gain}
