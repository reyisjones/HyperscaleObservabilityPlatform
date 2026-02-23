"""Traces router – single trace and span lookup."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from src.storage.adx.client import ADXQueryClient

router = APIRouter()


def get_adx(request: Request) -> ADXQueryClient:
    return request.app.state.adx  # type: ignore[no-any-return]


class TraceResponse(BaseModel):
    trace_id: str
    spans: list[dict]  # type: ignore[type-arg]
    span_count: int


@router.get("/{trace_id}", response_model=TraceResponse)
async def get_trace(
    trace_id: str,
    adx: ADXQueryClient = Depends(get_adx),
) -> TraceResponse:
    """Retrieve all spans for a specific trace ID."""
    rows = await adx.query_traces(trace_id=trace_id, limit=500)
    if not rows:
        raise HTTPException(status_code=404, detail=f"Trace {trace_id} not found")
    return TraceResponse(trace_id=trace_id, spans=rows, span_count=len(rows))


@router.get("/")
async def query_traces(
    start_time: Optional[str] = Query(None, description="ISO-8601 start time"),
    end_time: Optional[str] = Query(None, description="ISO-8601 end time"),
    limit: int = Query(default=100, le=5000),
    adx: ADXQueryClient = Depends(get_adx),
) -> dict:  # type: ignore[type-arg]
    """Query traces by time range."""
    rows = await adx.query_traces(start_time=start_time, end_time=end_time, limit=limit)
    return {"traces": rows, "count": len(rows)}
