"""Flows router – network flow queries and packet-journey reconstruction."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from src.storage.adx.client import ADXQueryClient

router = APIRouter()


def get_adx(request: Request) -> ADXQueryClient:
    return request.app.state.adx  # type: ignore[no-any-return]


@router.get("/")
async def query_flows(
    src: Optional[str] = Query(None, description="Source IP address"),
    dst: Optional[str] = Query(None, description="Destination IP address"),
    window: int = Query(default=5, description="Time window in minutes", ge=1, le=1440),
    limit: int = Query(default=1000, le=10000),
    adx: ADXQueryClient = Depends(get_adx),
) -> dict:  # type: ignore[type-arg]
    """Query network flows by source/destination IP within a time window."""
    rows = await adx.query_flows(src_ip=src, dst_ip=dst, window_minutes=window, limit=limit)
    return {"flows": rows, "count": len(rows), "window_minutes": window}


@router.get("/packet-journey/{flow_id}")
async def get_packet_journey(
    flow_id: str,
    adx: ADXQueryClient = Depends(get_adx),
) -> dict:  # type: ignore[type-arg]
    """Reconstruct the hop-by-hop packet journey for a specific flow."""
    rows = await adx.query_packet_journey(flow_id)
    if not rows:
        raise HTTPException(status_code=404, detail=f"Flow {flow_id} not found")
    return {
        "flow_id": flow_id,
        "hops": rows,
        "hop_count": len(rows),
        "has_loss": any(r.get("PacketsDropped", 0) > 0 for r in rows),
    }
