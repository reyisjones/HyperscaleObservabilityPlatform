"""SLO router – service level objective impact views."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from src.storage.adx.client import ADXQueryClient

router = APIRouter()


def get_adx(request: Request) -> ADXQueryClient:
    return request.app.state.adx  # type: ignore[no-any-return]


@router.get("/")
async def get_slo_status(
    service: str = Query(..., description="Service ID"),
    window: int = Query(default=24, description="Window in hours", ge=1, le=720),
    adx: ADXQueryClient = Depends(get_adx),
) -> dict:  # type: ignore[type-arg]
    """Return SLO availability and latency percentiles for a service."""
    rows = await adx.query_slo(service_id=service, window_hours=window)

    # Compute aggregate over the window
    total_requests = sum(r.get("RequestCount", 0) for r in rows)
    total_errors = sum(r.get("ErrorCount", 0) for r in rows)
    availability = (
        (total_requests - total_errors) / total_requests if total_requests > 0 else 1.0
    )
    avg_p99 = (
        sum(r.get("P99LatencyMs", 0) for r in rows) / len(rows) if rows else 0.0
    )
    error_budget_target = 0.9999
    error_budget_consumed = max(0.0, error_budget_target - availability)
    error_budget_remaining = max(0.0, 1.0 - (error_budget_consumed / (1 - error_budget_target + 1e-9)))

    return {
        "service_id": service,
        "window_hours": window,
        "availability": round(availability, 6),
        "p99_latency_ms": round(avg_p99, 2),
        "error_budget_remaining": round(error_budget_remaining, 4),
        "slo_target": error_budget_target,
        "slo_met": availability >= error_budget_target,
        "breach_risk": (
            "LOW" if error_budget_remaining > 0.5
            else "MEDIUM" if error_budget_remaining > 0.1
            else "HIGH"
        ),
        "timeseries": rows,
    }
