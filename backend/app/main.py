from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.middleware.logging import RequestLoggingMiddleware
from app.middleware.error_handler import register_exception_handlers

# Ensure all models are registered on Base.metadata before anything queries the DB.
import app.models  # noqa: F401

from app.routers import (
    auth, outlets, sales, inventory, ai_insights,
    staff, marketing, audit, alerts, recommendations, reports, data_validation,
    users, search, permissions, agents, audit_trail, workflows, approvals, actions,
    integrations, intelligence, operations, predictive, orchestration, collaboration, learning, risk_autonomy, governance_eval, benchmarking, optimization, strategic_planning, revenue_intelligence, decision_intelligence, enterprise_governance,
)
from app.services.realtime import broker
from app.services.scheduler import get_scheduler_status, start_scheduler, stop_scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    broker.configure(
        mode=settings.REALTIME_BROKER_MODE,
        redis_url=settings.REDIS_URL,
        channel=settings.REDIS_CHANNEL,
    )
    if settings.ENV != "test":
        broker.start()
        start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()
        broker.stop()


app = FastAPI(
    title=settings.APP_NAME,
    description="AI-powered Franchise Operations Management System — REST API",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# --- Middleware -------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.FRONTEND_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-Total-Count", "X-Page", "X-Page-Size"],
)
app.add_middleware(RequestLoggingMiddleware)
register_exception_handlers(app)

# --- Routers ------------------------------------------------------------
app.include_router(auth.router)
app.include_router(outlets.router)
app.include_router(sales.router)
app.include_router(inventory.router)
app.include_router(ai_insights.router)
app.include_router(staff.router)
app.include_router(marketing.router)
app.include_router(audit.router)
app.include_router(alerts.router)
app.include_router(recommendations.router)
app.include_router(reports.router)
app.include_router(data_validation.router)
app.include_router(users.router)
app.include_router(search.router)
app.include_router(permissions.router)
app.include_router(agents.router)
app.include_router(audit_trail.router)
app.include_router(workflows.router)
app.include_router(approvals.router)
app.include_router(actions.router)
app.include_router(integrations.router)
app.include_router(intelligence.router)
app.include_router(operations.router)
app.include_router(predictive.router)
app.include_router(orchestration.router)
app.include_router(collaboration.router)
app.include_router(learning.router)
app.include_router(risk_autonomy.router)
app.include_router(governance_eval.router)
app.include_router(benchmarking.router)
app.include_router(optimization.router)
app.include_router(strategic_planning.router)
app.include_router(revenue_intelligence.router)
app.include_router(decision_intelligence.router)
app.include_router(enterprise_governance.router)


@app.get("/", tags=["Health"])
def root():
    return {"status": "ok", "service": settings.APP_NAME}


@app.get("/health", tags=["Health"])
def health_check():
    return {"status": "healthy"}


@app.get("/ready", tags=["Health"])
def readiness_check(db: Session = Depends(get_db)):
    """
    Production readiness probe: verifies real DB connectivity (`SELECT 1`),
    scheduler telemetry, and realtime broker health without exposing secrets.
    """
    db_ok = False
    db_err = None
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception as exc:
        db_err = type(exc).__name__

    payload = {
        "status": "ready" if db_ok else "not_ready",
        "database": {"connected": db_ok, **({"error": db_err} if db_err else {})},
        "scheduler": get_scheduler_status(),
        "realtime": broker.status() if hasattr(broker, "status") else {"active_connections": broker.active_count()},
    }
    return JSONResponse(status_code=200 if db_ok else 503, content=payload)
