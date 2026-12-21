"""KRA eTIMS: the school's settings, and the invoices waiting for or signed by KRA."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..config import get_settings
from ..deps import ADMIN, FINANCE, Ctx, require
from ..models import EtimsInvoice
from ..services import etims
from ..util import audit

router = APIRouter(prefix="/api/etims", tags=["etims"])


def _settings_out(ctx: Ctx) -> dict:
    c = etims.conf(ctx.tenant)
    return {"env": get_settings().etims_env, "on": bool(c.get("on")), "tin": c.get("tin"), "bhf_id": c["bhf_id"],
            "device_serial": c.get("device_serial"), "tax_code": c["tax_code"],
            "item_class_code": c.get("item_class_code"), "cu_id": c.get("cu_id"),
            "registered": bool(c.get("cmc_key")), **etims.summary(ctx.db, ctx.tenant_id)}


@router.get("/settings")
def get_conf(ctx: Ctx = Depends(require(*FINANCE))):
    return _settings_out(ctx)


class EtimsIn(BaseModel):
    on: bool
    tin: str = Field(pattern=r"^[AP]\d{9}[A-Z]$")
    bhf_id: str = Field("00", pattern=r"^\d{2}$")
    device_serial: str | None = Field(None, max_length=60)
    tax_code: str = Field("A", pattern="^[A-E]$")
    item_class_code: str | None = Field(None, max_length=20)


@router.put("/settings")
def put_conf(body: EtimsIn, ctx: Ctx = Depends(require(*ADMIN))):
    old = etims.conf(ctx.tenant)
    new = {**old, **body.model_dump(), "tin": body.tin.upper()}
    if (old.get("tin"), old.get("bhf_id"), old.get("device_serial")) != (new["tin"], new["bhf_id"],
                                                                         new.get("device_serial")):
        new.pop("cmc_key", None)  # a different device: register again
        new.pop("cu_id", None)
    if body.on and not new.get("cmc_key"):
        ctx.tenant.settings = {**(ctx.tenant.settings or {}), "etims": new}
        try:
            new.update(etims.initialize(ctx.tenant))
        except etims.EtimsError as exc:
            ctx.db.rollback()
            raise HTTPException(502, f"KRA did not register this device: {exc}")
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "etims": new}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "etims.settings", "tenant", ctx.tenant_id, on=body.on, tin=new["tin"],
          bhf_id=new["bhf_id"], tax_code=new["tax_code"])
    ctx.db.commit()
    return _settings_out(ctx)


@router.get("/invoices")
def list_rows(status: str | None = None, limit: int = 100, ctx: Ctx = Depends(require(*FINANCE))):
    q = select(EtimsInvoice).where(EtimsInvoice.tenant_id == ctx.tenant_id)
    if status:
        q = q.where(EtimsInvoice.status == status)
    rows = ctx.db.scalars(q.order_by(EtimsInvoice.invc_no.desc()).limit(min(limit, 500)))
    return [etims.row_out(ctx.tenant, r) for r in rows]


@router.get("/invoices/{invoice_id}")
def for_invoice(invoice_id: int, ctx: Ctx = Depends(require(*FINANCE))):
    return etims.for_invoice(ctx.db, ctx.tenant, invoice_id)


@router.post("/send")
def send_now(ctx: Ctx = Depends(require(*FINANCE))):
    """Try the waiting invoices now instead of at the next retry."""
    ctx.db.commit()
    out = etims.send_tenant(ctx.db, ctx.tenant_id, force=True)
    return {**out, **etims.summary(ctx.db, ctx.tenant_id)}
