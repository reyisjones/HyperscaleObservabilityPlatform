"""Causal graph builder for packet traversal analysis.

Constructs a Directed Acyclic Graph (DAG) of packet hops to enable:
- Visual causal chain rendering in Grafana
- Root-cause isolation
- Blast-radius scope detection

The graph is built incrementally as LossAttributionEvents arrive.
Nodes represent SDN devices; edges represent observed flow paths.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any, Optional

import networkx as nx
import structlog
from opentelemetry import metrics

from src.shared.models.telemetry import (
    CausalGraph,
    CausalGraphEdge,
    CausalGraphNode,
    LossAttributionEvent,
    Region,
)
from src.shared.utils.helpers import generate_id, utc_now

log = structlog.get_logger(__name__)
_meter = metrics.get_meter(__name__)

_graphs_built = _meter.create_counter("obs.processing.causal_graphs_built")
_graph_node_count = _meter.create_histogram("obs.processing.graph_node_count", unit="nodes")


class CausalGraphBuilder:
    """Builds and maintains causal graphs for packet traversal attribution.

    Uses networkx DiGraph internally; serializes to CausalGraph model
    for storage in ADX.
    """

    def __init__(self, max_nodes: int = 10_000) -> None:
        self._max_nodes = max_nodes
        # region → DiGraph
        self._graphs: dict[str, nx.DiGraph] = defaultdict(nx.DiGraph)
        self._emit_callbacks: list[Any] = []
        self._lock = asyncio.Lock()

    def on_graph_built(self, callback: Any) -> None:
        self._emit_callbacks.append(callback)

    async def process_attribution(self, attribution: LossAttributionEvent) -> None:
        """Incorporate a LossAttributionEvent into the regional causal graph."""
        region_key = attribution.region.value
        async with self._lock:
            g = self._graphs[region_key]

            if len(g.nodes) >= self._max_nodes:
                log.warning(
                    "causal_graph_max_nodes_reached",
                    region=region_key,
                    max=self._max_nodes,
                )
                return

            fault_node_id = attribution.fault_domain
            flow_node_id = f"flow:{attribution.flow_id}"

            # Add or update fault domain node
            if fault_node_id not in g:
                g.add_node(
                    fault_node_id,
                    node_type=attribution.attributed_hop.value,
                    device_id=attribution.fault_domain.split("/")[-1],
                    region=region_key,
                    loss_count=0,
                    drop_reason="",
                )
            g.nodes[fault_node_id]["loss_count"] += 1
            g.nodes[fault_node_id]["drop_reason"] = attribution.drop_reason.value

            # Add flow as leaf node
            g.add_node(
                flow_node_id,
                node_type="FLOW",
                device_id=attribution.flow_id,
                region=region_key,
                loss_count=1,
                drop_reason=attribution.drop_reason.value,
            )

            # Edge: fault_domain → flow
            if g.has_edge(fault_node_id, flow_node_id):
                g[fault_node_id][flow_node_id]["flow_count"] += 1
                g[fault_node_id][flow_node_id]["dropped_flow_count"] += 1
            else:
                g.add_edge(
                    fault_node_id,
                    flow_node_id,
                    flow_count=1,
                    dropped_flow_count=1,
                )

        # Build and emit serialized graph
        causal_graph = await self._build_causal_graph(region_key, attribution.region)
        await self._emit(causal_graph)

    async def _build_causal_graph(self, region_key: str, region: Region) -> CausalGraph:
        async with self._lock:
            g = self._graphs[region_key]

            nodes = [
                CausalGraphNode(
                    node_id=nid,
                    node_type=data.get("node_type", "UNKNOWN"),  # type: ignore[arg-type]
                    device_id=data.get("device_id", "unknown"),
                    region=region,
                    loss_count=data.get("loss_count", 0),
                    drop_reason=data.get("drop_reason") or None,  # type: ignore[arg-type]
                )
                for nid, data in g.nodes(data=True)
            ]

            edges = [
                CausalGraphEdge(
                    source_id=src,
                    target_id=dst,
                    flow_count=data.get("flow_count", 1),
                    dropped_flow_count=data.get("dropped_flow_count", 0),
                )
                for src, dst, data in g.edges(data=True)
            ]

            # Identify root cause: node with highest loss_count and in-degree 0
            root_cause: Optional[str] = None
            candidate_loss = 0
            for nid, data in g.nodes(data=True):
                if g.in_degree(nid) == 0 and data.get("loss_count", 0) > candidate_loss:
                    root_cause = nid
                    candidate_loss = data["loss_count"]

            _graph_node_count.record(len(nodes))
            _graphs_built.add(1, {"region": region_key})

            return CausalGraph(
                graph_id=generate_id("graph-"),
                timestamp=utc_now(),
                region=region,
                nodes=nodes,
                edges=edges,
                root_cause_node_id=root_cause,
            )

    async def get_graph(self, region: str) -> Optional[CausalGraph]:
        """Return the current causal graph for a region."""
        if region not in self._graphs:
            return None
        region_enum = Region(region)
        return await self._build_causal_graph(region, region_enum)

    def reset_graph(self, region: str) -> None:
        """Reset the graph for a region (post-incident cleanup)."""
        self._graphs[region] = nx.DiGraph()
        log.info("causal_graph_reset", region=region)

    async def _emit(self, graph: CausalGraph) -> None:
        for cb in self._emit_callbacks:
            try:
                await cb(graph)
            except Exception as exc:
                log.error("graph_emit_error", error=str(exc))
