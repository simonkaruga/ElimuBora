import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import models  # noqa: F401  (register tables)
from .config import get_settings
from .db import Base, engine
from .routers import (academics, attendance, auth, compliance, dashboard, export, finance, learners, messages, mpesa,
                      parent, setup)

logging.basicConfig(level=logging.INFO)
settings = get_settings()
if not settings.debug and settings.secret_key.startswith("dev-"):
    raise RuntimeError("Set ELIMU_SECRET_KEY to a long random value before running with ELIMU_DEBUG=false")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Tables are created on boot for a quick start; production schema changes should move to migrations.
    Base.metadata.create_all(engine)
    yield


app = FastAPI(title="ElimuBora API", version="0.1.0", lifespan=lifespan,
              description="School management for Kenyan schools: fees, M-Pesa, CBE, KEMIS, parents.")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

for r in (auth.router, setup.router, learners.router, finance.router, mpesa.router, parent.router, messages.router,
          messages.ussd_router, attendance.router, academics.router, compliance.router, dashboard.router,
          export.router):
    app.include_router(r)


@app.get("/api/health")
def health():
    return {"ok": True, "mpesa": settings.mpesa_env, "sms": settings.sms_provider}
