"""Loss attribution router."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request

from src.storage.adx.client import ADXQueryClient

router = APIRouter()


def get_adx(request: Request) -> ADXQueryClient:
    return request.app.state.adx  # type: ignore[no-any-return]


@router.get("/")
async def query_loss_attributions(
    resource: Optional[str] = Query(None, description="Azure Resource ID"),
    fault_domain: Optional[str] = Query(None, description="Fault domain identifier"),
    window: int = Query(default=60, description="Window in minutes", ge=1, le=10080),
    min_confidence: float = Query(default=0.5, ge=0.0, le=1.0),
    adx: ADXQueryClient = Depends(get_adx),
) -> dict:  # type: ignore[type-arg]
    """Query packet-loss attribution events."""
    rows = await adx.query_loss_attributions(
        resource_id=resource,
        fault_domain=fault_domain,
        window_minutes=window,
        min_confidence=min_confidence,
    )
    return {
        "attributions": rows,
        "count": len(rows),
        "window_minutes": window,
        "min_confidence": min_confidence,
    }


@router.get("/blast-radius")
async def get_blast_radius(
    fault_domain: str = Query(..., description="Fault domain to inspect"),
    window: int = Query(default=15, ge=1, le=1440),
    adx: ADXQueryClient = Depends(get_adx),
) -> dict:  # type: ignore[type-arg]
    """Return all flows affected by a given fault domain (blast radius)."""
    kql = f"""
LossAttributions
| where Timestamp >= ago({window}m)
| where FaultDomain == '{fault_domain}'
| mv-expand BlastRadius
| summarize
    TotalFlows = dcount(tostring(BlastRadius)),
    TotalAttributions = count(),
    AvgLossRate = avg(LossRate),
    MaxLossRate = max(LossRate)
  by FaultDomain, AttributedHop, DropReason
"""
    rows = await adx.query(kql)
    return {
        "fault_domain": fault_domain,
        "window_minutes": window,
        "summary": rows,
    }
