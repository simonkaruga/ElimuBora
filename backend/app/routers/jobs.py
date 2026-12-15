"""Progress of background work started by this school."""
from fastapi import APIRouter, Depends
from sqlalchemy import select

from ..deps import STAFF, Ctx, require
from ..models import Job
from ..services.jobs import job_out

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("")
def list_jobs(ctx: Ctx = Depends(require(*STAFF))):
    rows = ctx.db.scalars(select(Job).where(Job.tenant_id == ctx.tenant_id).order_by(Job.id.desc()).limit(30))
    return [job_out(j) for j in rows]


@router.get("/{job_id}")
def get_job(job_id: int, ctx: Ctx = Depends(require(*STAFF))):
    return job_out(ctx.get(Job, job_id))
