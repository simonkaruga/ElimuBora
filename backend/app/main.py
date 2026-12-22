import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from .config import get_settings, problems
from . import migrate, worker
from .db import SessionLocal, engine
from .routers import (academics, gate, marketing, plans, site, account, accounting, admissions, assistant, attendance, auth, bank, bus, compliance, cover, dashboard, errors as error_reports,
                      export, finance, hr, insights, jobs, learners, lms, messages, mpesa, ops, parent, paystack, platform, setup,
                      timetable, senior, welfare, assets, etims)
from .services import errors, system
from .services.ledger import PeriodClosed

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("app")
settings = get_settings()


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
    elif migrate.behind(settings.database_url):
        raise RuntimeError("The database is older than this version. Run: python -m app.migrate")
    app.state.rls = _rls_status()
    stop_for, warnings = problems(settings, app.state.rls)
    if stop_for and not settings.debug:
        raise RuntimeError("Not safe to run with ELIMU_DEBUG=false:\n- " + "\n- ".join(stop_for))
    for w in stop_for + ([] if settings.debug else warnings):
        log.warning(w)
    stop = worker.start_in_thread() if settings.embedded_worker else None
    yield
    if stop:
        stop.set()


app = FastAPI(title="ElimuBora API", version="0.1.0", lifespan=lifespan,
              # the API map is for developers: not served once the server is live
              docs_url="/docs" if settings.debug else None, redoc_url="/redoc" if settings.debug else None,
              openapi_url="/openapi.json" if settings.debug else None,
              description="School management for Kenyan schools: fees, M-Pesa, CBE, KEMIS, parents.")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

for r in (auth.router, setup.router, learners.router, finance.router, mpesa.router, paystack.router, parent.router, messages.router,
          messages.ussd_router, attendance.router, academics.router, compliance.router, dashboard.router,
          export.router, hr.router, accounting.router, ops.router, bus.router, plans.router, lms.router, lms.auth_router, bank.router,
          cover.router, timetable.router,  # cover first: its paths would otherwise match /timetable/{id}
          error_reports.router, assistant.router, insights.router, platform.router, platform.school_router, account.router, jobs.router,
          admissions.public, admissions.router, site.router, site.public, marketing.router, gate.router, gate.iclock, senior.router, welfare.router, assets.router, etims.router):
    app.include_router(r)


@app.exception_handler(PeriodClosed)
async def period_closed(_req: Request, exc: PeriodClosed):
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.exception_handler(Exception)
def unexpected(req: Request, exc: Exception):
    """Anything not handled: count it, and give the person a code to quote. Runs in a thread."""
    route = getattr(req.scope.get("route"), "path", None) or errors.mask_path(req.url.path)
    code = errors.record("api", exc, f"{req.method} {route}", getattr(req.state, "school_id", None))
    return JSONResponse({"detail": "Something went wrong on our side and we have been told."
                                   + (f" If it keeps happening, quote code {code}." if code else ""), "code": code},
                        status_code=500)


@app.get("/api/health")
def health():
    """Is the API up and can it reach its database? 503 when not."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse({"ok": False, "detail": "The database cannot be reached"}, status_code=503)
    return {"ok": True, "mpesa": settings.mpesa_env, "sms": settings.sms_provider,
            "row_level_security": getattr(app.state, "rls", "unknown"), "release": settings.release or None}


@app.get("/api/health/all")
def health_all():
    """For an outside uptime monitor: 503 also when the worker has stopped or backups are late."""
    with SessionLocal() as db:
        out = {"worker": system.worker(db)["state"], "backups": system.backups(db)["state"],
               "archiving": system.archiving(db)["state"]}
    ok = out["worker"] == "ok" and out["backups"] in ("ok", "off") and out["archiving"] != "failing"
    return JSONResponse({"ok": ok, **out}, status_code=200 if ok else 503)
