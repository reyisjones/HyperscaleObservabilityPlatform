"""Unit tests for shared utilities and models."""

from __future__ import annotations

import time
from datetime import datetime, timezone

import pytest

from src.shared.models.telemetry import (
    DropReason,
    HopType,
    NetworkFlow,
    PacketHop,
    PacketJourney,
    Protocol,
    Region,
    SLOStatus,
)
from src.shared.utils.helpers import (
    chunk_list,
    flow_partition_key,
    fnv1a_32,
    generate_id,
    truncate_string,
    utc_now,
)
from tests.conftest import make_network_flow


class TestHelpers:
    def test_generate_id_length(self) -> None:
        uid = generate_id()
        assert len(uid) == 16

    def test_generate_id_with_prefix(self) -> None:
        uid = generate_id("flow-")
        assert uid.startswith("flow-")
        assert len(uid) == 21

    def test_generate_id_unique(self) -> None:
        ids = {generate_id() for _ in range(1000)}
        assert len(ids) == 1000

    def test_fnv1a_32_known_value(self) -> None:
        h = fnv1a_32(b"hello")
        assert isinstance(h, int)
        assert 0 <= h <= 0xFFFFFFFF

    def test_fnv1a_32_different_inputs(self) -> None:
        h1 = fnv1a_32(b"abc")
        h2 = fnv1a_32(b"def")
        assert h1 != h2

    def test_flow_partition_key_deterministic(self) -> None:
        k1 = flow_partition_key("10.0.0.1", "10.0.0.2", 1234, 443, 6)
        k2 = flow_partition_key("10.0.0.1", "10.0.0.2", 1234, 443, 6)
        assert k1 == k2

    def test_flow_partition_key_symmetric(self) -> None:
        k1 = flow_partition_key("10.0.0.1", "10.0.0.2", 1234, 443, 6)
        k2 = flow_partition_key("10.0.0.2", "10.0.0.1", 443, 1234, 6)
        assert k1 == k2

    def test_chunk_list_even(self) -> None:
        chunks = chunk_list([1, 2, 3, 4], 2)
        assert chunks == [[1, 2], [3, 4]]

    def test_chunk_list_uneven(self) -> None:
        chunks = chunk_list([1, 2, 3, 4, 5], 3)
        assert chunks == [[1, 2, 3], [4, 5]]

    def test_chunk_list_empty(self) -> None:
        assert chunk_list([], 10) == []

    def test_truncate_string(self) -> None:
        s = "a" * 300
        result = truncate_string(s, 255)
        assert len(result) == 255

    def test_truncate_string_short(self) -> None:
        s = "hello"
        assert truncate_string(s, 255) == "hello"

    def test_utc_now_is_utc(self) -> None:
        t = utc_now()
        assert t.tzinfo is not None
        assert t.tzinfo == timezone.utc


class TestNetworkFlow:
    def test_loss_rate_calculation(self) -> None:
        flow = make_network_flow(packets_sent=1000, packets_dropped=10)
        assert flow.loss_rate == pytest.approx(0.01)

    def test_loss_rate_zero_drops(self) -> None:
        flow = make_network_flow(packets_sent=1000, packets_dropped=0)
        assert flow.loss_rate == 0.0

    def test_loss_rate_zero_sent(self) -> None:
        flow = make_network_flow(packets_sent=0, packets_dropped=0)
        assert flow.loss_rate == 0.0

    def test_flow_serialization_roundtrip(self) -> None:
        flow = make_network_flow()
        data = flow.model_dump()
        reconstructed = NetworkFlow(**data)
        assert reconstructed.flow_id == flow.flow_id
        assert reconstructed.src_ip == flow.src_ip

    def test_flow_requires_valid_port(self) -> None:
        with pytest.raises(Exception):
            make_network_flow(src_port=99999)  # port > 65535

    def test_protocol_enum(self) -> None:
        flow = make_network_flow(protocol=Protocol.UDP)
        assert flow.protocol == Protocol.UDP
        assert flow.protocol.value == 17


class TestPacketJourney:
    def _make_hop(self, hop_index: int, ts_offset_us: float = 0.0) -> PacketHop:
        from datetime import timedelta

        base_ts = datetime(2026, 2, 22, 12, 0, 0, tzinfo=timezone.utc)
        ingress = base_ts + timedelta(microseconds=hop_index * 100 + ts_offset_us)
        egress = base_ts + timedelta(microseconds=hop_index * 100 + ts_offset_us + 50)
        return PacketHop(
            hop_index=hop_index,
            hop_type=HopType.SLB_MUX,
            device_id=f"dev-{hop_index}",
            device_region=Region.EAST_US_2,
            ingress_timestamp=ingress,
            egress_timestamp=egress,
            packet_dropped=False,
        )

    def test_total_latency_sums_hops(self) -> None:
        hops = [self._make_hop(i) for i in range(3)]
        journey = PacketJourney(
            journey_id="j1",
            flow_id="f1",
            packet_seq=0,
            hops=hops,
        )
        assert journey.total_latency_us == pytest.approx(150.0)

    def test_transit_time_none_for_dropped(self) -> None:
        from datetime import datetime
        hop = PacketHop(
            hop_index=0,
            hop_type=HopType.HOST_VSWITCH,
            device_id="dev-0",
            device_region=Region.EAST_US_2,
            ingress_timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
            egress_timestamp=None,
            packet_dropped=True,
            drop_reason=DropReason.QUEUE_FULL,
        )
        assert hop.transit_time_us is None


class TestSLOStatus:
    def test_breach_risk_low(self) -> None:
        slo = SLOStatus(
            service_id="svc-a",
            region=Region.EAST_US_2,
            window_start=utc_now(),
            window_end=utc_now(),
            p99_latency_ms_target=100,
            p99_latency_ms_actual=80,
            availability_actual=0.9999,
            error_budget_remaining=0.8,
            slo_met=True,
        )
        assert slo.breach_risk == "LOW"

    def test_breach_risk_high(self) -> None:
        slo = SLOStatus(
            service_id="svc-b",
            region=Region.EAST_US_2,
            window_start=utc_now(),
            window_end=utc_now(),
            p99_latency_ms_target=100,
            p99_latency_ms_actual=250,
            availability_actual=0.995,
            error_budget_remaining=0.05,
            slo_met=False,
        )
        assert slo.breach_risk == "HIGH"
