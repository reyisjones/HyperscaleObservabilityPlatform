"""Azure Data Explorer (ADX / Kusto) client.

Wraps the azure-kusto-data SDK with:
- Connection pooling
- Async execution via thread executor
- Retry logic for transient failures
- Query builder helpers
- Managed identity support
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

import structlog
from azure.kusto.data import KustoClient, KustoConnectionStringBuilder
from azure.kusto.data.response import KustoStreamingResponseDataSet
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from src.shared.config.loader import ADXConfig

log = structlog.get_logger(__name__)


class ADXQueryClient:
    """Async wrapper around the synchronous Kusto query client."""

    def __init__(self, config: ADXConfig) -> None:
        self._config = config
        self._executor = ThreadPoolExecutor(max_workers=20, thread_name_prefix="adx-query")
        self._client: Optional[KustoClient] = None

    def connect(self) -> None:
        """Initialize the Kusto client with Managed Identity."""
        if self._config.managed_identity_client_id:
            kcsb = KustoConnectionStringBuilder.with_aad_managed_service_identity_authentication(
                self._config.cluster_uri,
                client_id=self._config.managed_identity_client_id,
            )
        else:
            # Dev: Azure CLI / default credential
            kcsb = KustoConnectionStringBuilder.with_az_cli_authentication(
                self._config.cluster_uri
            )
        self._client = KustoClient(kcsb)
        log.info("adx_client_connected", cluster=self._config.cluster_uri)

    async def query(self, kql: str, timeout_seconds: int = 30) -> list[dict[str, Any]]:
        """Execute a KQL query and return rows as dicts."""
        assert self._client is not None, "Call connect() first"
        loop = asyncio.get_running_loop()

        @retry(
            stop=stop_after_attempt(3),
            wait=wait_exponential(multiplier=1, min=1, max=10),
            retry=retry_if_exception_type(Exception),
            reraise=True,
        )
        def _run() -> list[dict[str, Any]]:
            response = self._client.execute(  # type: ignore[union-attr]
                self._config.database, kql
            )
            return self._response_to_dicts(response)

        return await loop.run_in_executor(self._executor, _run)

    def _response_to_dicts(self, response: Any) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for table in response.primary_results:
            columns = [col.column_name for col in table.columns]
            for row in table.rows:
                rows.append(dict(zip(columns, row)))
        return rows

    async def query_traces(
        self,
        trace_id: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """Query traces table with common filters."""
        filters = ["1==1"]
        if trace_id:
            filters.append(f"TraceId == '{trace_id}'")
        if start_time:
            filters.append(f"Timestamp >= datetime('{start_time}')")
        if end_time:
            filters.append(f"Timestamp <= datetime('{end_time}')")

        kql = f"""
{self._config.traces_table}
| where {' and '.join(filters)}
| order by Timestamp desc
| limit {limit}
"""
        return await self.query(kql)

    async def query_flows(
        self,
        src_ip: Optional[str] = None,
        dst_ip: Optional[str] = None,
        window_minutes: int = 5,
        limit: int = 5000,
    ) -> list[dict[str, Any]]:
        """Query network flows within a time window."""
        filters = [f"Timestamp >= ago({window_minutes}m)"]
        if src_ip:
            filters.append(f"SrcIp == '{src_ip}'")
        if dst_ip:
            filters.append(f"DstIp == '{dst_ip}'")

        kql = f"""
{self._config.flows_table}
| where {' and '.join(filters)}
| order by Timestamp desc
| limit {limit}
"""
        return await self.query(kql)

    async def query_loss_attributions(
        self,
        resource_id: Optional[str] = None,
        fault_domain: Optional[str] = None,
        window_minutes: int = 60,
        min_confidence: float = 0.5,
    ) -> list[dict[str, Any]]:
        """Query loss attribution events."""
        filters = [
            f"Timestamp >= ago({window_minutes}m)",
            f"Confidence >= {min_confidence}",
        ]
        if resource_id:
            filters.append(f"ResourceId == '{resource_id}'")
        if fault_domain:
            filters.append(f"FaultDomain == '{fault_domain}'")

        kql = f"""
{self._config.loss_table}
| where {' and '.join(filters)}
| order by Timestamp desc, Confidence desc
| limit 1000
"""
        return await self.query(kql)

    async def query_slo(
        self,
        service_id: str,
        window_hours: int = 24,
    ) -> list[dict[str, Any]]:
        """Compute SLO availability and latency percentiles."""
        kql = f"""
{self._config.metrics_table}
| where Timestamp >= ago({window_hours}h)
| where ServiceId == '{service_id}'
| summarize
    RequestCount = count(),
    ErrorCount = countif(IsError == true),
    P50LatencyMs = percentile(LatencyMs, 50),
    P99LatencyMs = percentile(LatencyMs, 99),
    P999LatencyMs = percentile(LatencyMs, 99.9)
  by bin(Timestamp, 1m), ServiceId, Region
| extend AvailabilityRate = (RequestCount - ErrorCount) * 1.0 / RequestCount
| order by Timestamp desc
"""
        return await self.query(kql)

    async def query_packet_journey(self, flow_id: str) -> list[dict[str, Any]]:
        """Reconstruct the hop-by-hop journey for a specific flow."""
        kql = f"""
{self._config.flows_table}
| where FlowId == '{flow_id}'
| join kind=leftouter (
    {self._config.loss_table}
    | where FlowId == '{flow_id}'
    | project FlowId, FaultDomain, AttributedHop, DropReason, Confidence
  ) on FlowId
| project
    Timestamp, FlowId, SrcIp, DstIp, SrcPort, DstPort,
    Protocol, PacketsSent, PacketsDropped, DropReason,
    HopType, ResourceId, FaultDomain, Confidence
| order by Timestamp asc
"""
        return await self.query(kql)

    def close(self) -> None:
        self._executor.shutdown(wait=False)
        log.info("adx_client_closed")
