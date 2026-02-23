"""Historical incident replay tool.

Replays a time window of telemetry as if it were happening live,
enabling post-incident analysis, debugging, and runbook validation.

Features:
- Query telemetry for a past time window from ADX
- Re-publish events to a dedicated replay Event Hub topic
- Time-dilation support (e.g., replay 1 hour of data in 5 minutes)
- Progress tracking and cancellation support
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

import structlog

from src.shared.utils.helpers import utc_now
from src.storage.adx.client import ADXQueryClient

log = structlog.get_logger(__name__)


@dataclass
class ReplayConfig:
    """Configuration for a replay session."""

    replay_id: str
    start_time: datetime
    end_time: datetime
    time_dilation_factor: float = 1.0  # 0.1 = 10x faster
    replay_hub_name: str = "replay-events"
    filter_resource_id: Optional[str] = None
    filter_region: Optional[str] = None
    include_flows: bool = True
    include_traces: bool = True
    include_logs: bool = False


@dataclass
class ReplayProgress:
    """Track replay session progress."""

    replay_id: str
    status: str = "pending"  # pending | running | completed | cancelled | failed
    total_events: int = 0
    replayed_events: int = 0
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None

    @property
    def progress_pct(self) -> float:
        if self.total_events == 0:
            return 0.0
        return round(self.replayed_events / self.total_events * 100, 1)


class IncidentReplayTool:
    """Replays historical telemetry windows for post-incident analysis."""

    _sessions: dict[str, ReplayProgress] = {}

    def __init__(
        self,
        adx_client: ADXQueryClient,
        publish_callback: Optional[Any] = None,
    ) -> None:
        self._adx = adx_client
        self._publish_callback = publish_callback
        self._cancel_flags: dict[str, bool] = {}

    async def start_replay(self, config: ReplayConfig) -> ReplayProgress:
        """Start a replay session asynchronously."""
        if config.replay_id in self._sessions:
            return self._sessions[config.replay_id]

        progress = ReplayProgress(
            replay_id=config.replay_id,
            status="running",
            started_at=utc_now(),
        )
        self._sessions[config.replay_id] = progress
        self._cancel_flags[config.replay_id] = False

        # Run replay in background task
        asyncio.create_task(self._run_replay(config, progress))
        log.info(
            "replay_started",
            replay_id=config.replay_id,
            start=config.start_time.isoformat(),
            end=config.end_time.isoformat(),
            dilation=config.time_dilation_factor,
        )
        return progress

    def cancel_replay(self, replay_id: str) -> None:
        """Cancel an in-progress replay session."""
        if replay_id in self._cancel_flags:
            self._cancel_flags[replay_id] = True
            log.info("replay_cancellation_requested", replay_id=replay_id)

    def get_progress(self, replay_id: str) -> Optional[ReplayProgress]:
        return self._sessions.get(replay_id)

    async def _run_replay(self, config: ReplayConfig, progress: ReplayProgress) -> None:
        """Execute the replay: load events in time-order, re-publish with dilation."""
        try:
            events = await self._load_events(config)
            progress.total_events = len(events)

            if not events:
                progress.status = "completed"
                progress.completed_at = utc_now()
                log.warning("replay_no_events", replay_id=config.replay_id)
                return

            # Sort by timestamp
            events.sort(key=lambda e: e.get("Timestamp") or "")
            prev_ts: Optional[datetime] = None

            for event in events:
                if self._cancel_flags.get(config.replay_id):
                    progress.status = "cancelled"
                    break

                # Apply time dilation between events
                ts_str = event.get("Timestamp")
                if ts_str and prev_ts:
                    event_ts = datetime.fromisoformat(str(ts_str))
                    real_delta = (event_ts - prev_ts).total_seconds()
                    sleep_time = real_delta * config.time_dilation_factor
                    if sleep_time > 0:
                        await asyncio.sleep(min(sleep_time, 5.0))  # cap at 5s

                if self._publish_callback:
                    await self._publish_callback(event, config.replay_hub_name)

                progress.replayed_events += 1
                if ts_str:
                    prev_ts = datetime.fromisoformat(str(ts_str))

            if progress.status != "cancelled":
                progress.status = "completed"
                progress.completed_at = utc_now()
                log.info(
                    "replay_completed",
                    replay_id=config.replay_id,
                    total=progress.total_events,
                    replayed=progress.replayed_events,
                )
        except Exception as exc:
            progress.status = "failed"
            progress.error = str(exc)
            log.error("replay_failed", replay_id=config.replay_id, error=str(exc))

    async def _load_events(self, config: ReplayConfig) -> list[dict[str, Any]]:
        """Load events from ADX for the replay window."""
        all_events: list[dict[str, Any]] = []

        start_iso = config.start_time.isoformat()
        end_iso = config.end_time.isoformat()
        region_filter = f"| where Region == '{config.filter_region}'" if config.filter_region else ""
        resource_filter = (
            f"| where ResourceId == '{config.filter_resource_id}'"
            if config.filter_resource_id
            else ""
        )

        if config.include_flows:
            flows_kql = f"""
NetworkFlows
| where Timestamp >= datetime('{start_iso}') and Timestamp <= datetime('{end_iso}')
{region_filter}
{resource_filter}
| extend EventType = 'flow'
| order by Timestamp asc
| limit 500000
"""
            flows = await self._adx.query(flows_kql)
            all_events.extend(flows)

        if config.include_traces:
            traces_kql = f"""
Traces
| where Timestamp >= datetime('{start_iso}') and Timestamp <= datetime('{end_iso}')
{region_filter}
{resource_filter}
| extend EventType = 'trace'
| order by Timestamp asc
| limit 200000
"""
            traces = await self._adx.query(traces_kql)
            all_events.extend(traces)

        return all_events
