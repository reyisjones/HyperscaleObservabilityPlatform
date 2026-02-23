"""FastAPI query service – main entry point.

Exposes REST and GraphQL endpoints for:
- Trace lookup
- Flow queries
- Loss attribution
- Packet journey reconstruction
- Blast-radius detection
- SLO views

Authentication: Azure Entra ID (Bearer token, validated via MSAL)
Authorization: RBAC claims in the JWT scope
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import structlog
import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from src.query.api.routers import flows, loss, slo, traces
from src.shared.config.loader import load_config
from src.shared.telemetry.otel import configure_telemetry, shutdown_telemetry
from src.storage.adx.client import ADXQueryClient

log = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan: startup and shutdown."""
    cfg = load_config()

    configure_telemetry(
        service_name="obs-query-api",
        environment=cfg.environment,
        region=cfg.region,
        otlp_endpoint=cfg.observability.trace_exporter_endpoint,
    )

    adx_client = ADXQueryClient(cfg.adx)
    adx_client.connect()
    app.state.adx = adx_client
    app.state.config = cfg

    log.info("query_api_started", region=cfg.region, environment=cfg.environment)

    yield

    adx_client.close()
    shutdown_telemetry()
    log.info("query_api_stopped")


app = FastAPI(
    title="Hyperscale Observability Platform – Query API",
    description="Near real-time network observability for Azure backend networks.",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS – restrict in production via config
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # TODO: scope to internal portals in prod
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# OTEL auto-instrumentation
FastAPIInstrumentor.instrument_app(app)

# Routers
app.include_router(traces.router, prefix="/v1/traces", tags=["Traces"])
app.include_router(flows.router, prefix="/v1/flows", tags=["Flows"])
app.include_router(loss.router, prefix="/v1/loss-attribution", tags=["Loss Attribution"])
app.include_router(slo.router, prefix="/v1/slo", tags=["SLO"])


@app.get("/healthz", include_in_schema=False)
async def healthz() -> dict[str, str]:
    return {"status": "healthy"}


@app.get("/readyz", include_in_schema=False)
async def readyz(request: Request) -> dict[str, str]:
    # Check ADX connectivity
    try:
        adx: ADXQueryClient = request.app.state.adx
        await adx.query("print 'ok'")
        return {"status": "ready"}
    except Exception as exc:
        log.error("readyz_failed", error=str(exc))
        return JSONResponse(status_code=503, content={"status": "unavailable"})  # type: ignore[return-value]


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled_exception", path=request.url.path, error=str(exc), exc_info=True)
    return JSONResponse(status_code=500, content={"error": "Internal server error"})


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run("src.query.api.main:app", host="0.0.0.0", port=port, reload=False, workers=4)
