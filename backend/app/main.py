import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from . import models  # noqa: F401  (register tables)
from .config import get_settings
from . import migrate, worker
from .db import engine
from .routers import (academics, account, accounting, assistant, attendance, auth, bank, bus, compliance, cover, dashboard,
                      export, finance, hr, insights, jobs, learners, lms, messages, mpesa, ops, parent, platform, setup,
                      timetable)
from .services.ledger import PeriodClosed

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("app")
settings = get_settings()
if not settings.debug and settings.secret_key.startswith("dev-"):
    raise RuntimeError("Set ELIMU_SECRET_KEY to a long random value before running with ELIMU_DEBUG=false")


def _rls_status() -> str:
    """Row-level security is skipped for superusers and roles with BYPASSRLS: say so loudly."""
    with engine.connect() as conn:
        bypass = conn.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"))\
            .scalar()
    return "bypassed" if bypass else "enforced"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.auto_migrate:
        migrate.upgrade()
    app.state.rls = _rls_status()
    if app.state.rls == "bypassed":
        log.warning("The database role is a superuser or has BYPASSRLS: row-level security is NOT enforced. "
                    "Connect the API as a plain role (see README, Going to production).")
    stop = worker.start_in_thread() if settings.embedded_worker else None
    yield
    if stop:
        stop.set()


app = FastAPI(title="ElimuBora API", version="0.1.0", lifespan=lifespan,
              description="School management for Kenyan schools: fees, M-Pesa, CBE, KEMIS, parents.")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

for r in (auth.router, setup.router, learners.router, finance.router, mpesa.router, parent.router, messages.router,
          messages.ussd_router, attendance.router, academics.router, compliance.router, dashboard.router,
          export.router, hr.router, accounting.router, ops.router, bus.router, lms.router, lms.auth_router, bank.router,
          cover.router, timetable.router,  # cover first: its paths would otherwise match /timetable/{id}
          assistant.router, insights.router, platform.router, platform.school_router, account.router, jobs.router):
    app.include_router(r)


@app.exception_handler(PeriodClosed)
async def period_closed(_req: Request, exc: PeriodClosed):
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.get("/api/health")
def health():
    return {"ok": True, "mpesa": settings.mpesa_env, "sms": settings.sms_provider,
            "row_level_security": getattr(app.state, "rls", "unknown")}
