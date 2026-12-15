"""Full data export: the school can take everything and leave at any time."""
import csv
import io
import zipfile
from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from ..deps import ADMIN, Ctx, require
from ..models import (AssessmentResult, AttendanceRecord, Guardian, Invoice, InvoiceLine, Learner, LearnerGuardian,
                      Mark, Payment, PaymentAllocation)
from ..util import audit

router = APIRouter(prefix="/api/export", tags=["export"])

TABLES = [("learners", Learner), ("guardians", Guardian), ("learner_guardians", LearnerGuardian),
          ("invoices", Invoice), ("invoice_lines", InvoiceLine), ("payments", Payment),
          ("payment_allocations", PaymentAllocation), ("attendance", AttendanceRecord), ("marks", Mark),
          ("assessment_results", AssessmentResult)]


@router.get("/all.zip")
def export_all(ctx: Ctx = Depends(require(*ADMIN))):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, model in TABLES:
            cols = [c.name for c in model.__table__.columns if c.name != "raw_payload"]
            out = io.StringIO()
            w = csv.writer(out)
            w.writerow(cols)
            for row in ctx.db.scalars(select(model).where(model.tenant_id == ctx.tenant_id)):
                w.writerow([getattr(row, model.__mapper__.get_property_by_column(model.__table__.c[c]).key)
                            for c in cols])
            z.writestr(f"{name}.csv", out.getvalue())
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "data.exported", "tenant", ctx.tenant_id)
    ctx.db.commit()
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename=elimubora-{ctx.tenant.slug}-{date.today()}.zip"})
