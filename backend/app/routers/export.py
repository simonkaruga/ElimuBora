"""Full data export: the school can take everything and leave at any time."""
import csv
import io
import re
import tempfile
import zipfile
from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from ..deps import ADMIN, Ctx, require
from ..models import (AssessmentResult, Assignment, AttendanceRecord, BankQuestion, BlockChoice, BusCheck, BusTrip,
                      Guardian, Invoice, InvoiceLine, Learner, LearnerGuardian, LessonBlock, LessonBlockClass,
                      LessonBlockOption, LessonCover, LmsFile, Mark, Payment, PaymentAllocation, Room, Stream, Subject,
                      Submission, TeacherAbsence, TeachingLoad, TimetableLesson, WalletTxn)
from ..services import files
from ..util import audit

router = APIRouter(prefix="/api/export", tags=["export"])

TABLES = [("learners", Learner), ("guardians", Guardian), ("learner_guardians", LearnerGuardian),
          ("invoices", Invoice), ("invoice_lines", InvoiceLine), ("payments", Payment),
          ("payment_allocations", PaymentAllocation), ("attendance", AttendanceRecord), ("marks", Mark),
          ("assessment_results", AssessmentResult), ("streams", Stream), ("subjects", Subject),
          ("homework", Assignment), ("homework_submissions", Submission), ("question_bank", BankQuestion),
          ("homework_files", LmsFile), ("rooms", Room), ("teaching_loads", TeachingLoad),
          ("timetable_lessons", TimetableLesson), ("lesson_blocks", LessonBlock),
          ("lesson_block_classes", LessonBlockClass), ("lesson_block_options", LessonBlockOption),
          ("block_choices", BlockChoice), ("teacher_absences", TeacherAbsence), ("lesson_covers", LessonCover),
          ("pocket_money", WalletTxn), ("bus_trips", BusTrip), ("bus_checks", BusCheck)]


@router.get("/all.zip")
def export_all(ctx: Ctx = Depends(require(*ADMIN))):
    buf = tempfile.SpooledTemporaryFile(max_size=20 * 1024 * 1024)  # on disk when big: homework files add up
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, model in TABLES:
            cols = [c.name for c in model.__table__.columns if c.name not in ("raw_payload", "data", "storage_key")]
            out = io.StringIO()
            w = csv.writer(out)
            w.writerow(cols)
            for row in ctx.db.scalars(select(model).where(model.tenant_id == ctx.tenant_id)):
                w.writerow([getattr(row, model.__mapper__.get_property_by_column(model.__table__.c[c]).key)
                            for c in cols])
            z.writestr(f"{name}.csv", out.getvalue())
        for fid, name in ctx.db.execute(select(LmsFile.id, LmsFile.filename)
                                        .where(LmsFile.tenant_id == ctx.tenant_id).order_by(LmsFile.id)).all():
            row = ctx.db.get(LmsFile, fid)
            data = files.contents(row)  # one at a time, let go of before the next
            ctx.db.expunge(row)
            z.writestr(f"homework_files/{fid}-{re.sub(r'[^A-Za-z0-9._ -]', '_', name)}", data, zipfile.ZIP_STORED)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "data.exported", "tenant", ctx.tenant_id)
    ctx.db.commit()
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename=elimubora-{ctx.tenant.slug}-{date.today()}.zip"})
