"""Locust load test for the Hyperscale Observability Query API.

Usage:
    locust -f tests/load/locustfile.py --headless -u 100 -r 10 \
           --host http://localhost:8080 --run-time 60s

Scenarios:
    - ReadHeavyUser: Simulates constant dashboard refresh (GET flows/slo/loss)
    - DebugUser: Simulates an engineer investigating an incident
    - CustomerUser: Simulates customer self-diagnosis workflow
"""

from __future__ import annotations

import random
import uuid

from locust import HttpUser, between, task


SAMPLE_FLOW_IDS = [f"flow-{uuid.uuid4().hex[:16]}" for _ in range(50)]
SAMPLE_TRACE_IDS = [uuid.uuid4().hex for _ in range(50)]
SAMPLE_FAULT_DOMAINS = [
    f"eastus2/SLB_MUX/mux-{i:02d}" for i in range(5)
]
SAMPLE_SUBSCRIPTIONS = [f"sub-{uuid.uuid4().hex[:8]}" for _ in range(10)]
SAMPLE_IPS = [f"10.{random.randint(0,255)}.{random.randint(0,255)}.{random.randint(1,254)}" for _ in range(100)]


class ReadHeavyUser(HttpUser):
    """Simulates a Grafana dashboard auto-refreshing every 15 seconds."""

    wait_time = between(5, 15)
    weight = 50

    @task(5)
    def query_flows(self) -> None:
        src = random.choice(SAMPLE_IPS)
        dst = random.choice(SAMPLE_IPS)
        with self.client.get(
            f"/v1/flows/?src={src}&dst={dst}&window=5",
            catch_response=True,
            name="/v1/flows/ (time-window query)",
        ) as resp:
            if resp.status_code not in (200, 404):
                resp.failure(f"Unexpected status: {resp.status_code}")

    @task(3)
    def query_loss_attributions(self) -> None:
        with self.client.get(
            "/v1/loss-attribution/?window=15&min_confidence=0.7",
            catch_response=True,
            name="/v1/loss-attribution/ (window)",
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Unexpected status: {resp.status_code}")

    @task(2)
    def check_slo(self) -> None:
        service = f"svc-{random.randint(1, 20)}"
        with self.client.get(
            f"/v1/slo/?service={service}&window=24",
            catch_response=True,
            name="/v1/slo/ (24h view)",
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Unexpected status: {resp.status_code}")

    @task(1)
    def health_check(self) -> None:
        self.client.get("/healthz", name="/healthz")


class DebugUser(HttpUser):
    """Simulates an on-call engineer investigating a packet-loss incident."""

    wait_time = between(1, 5)
    weight = 20

    @task(4)
    def get_packet_journey(self) -> None:
        flow_id = random.choice(SAMPLE_FLOW_IDS)
        with self.client.get(
            f"/v1/flows/packet-journey/{flow_id}",
            catch_response=True,
            name="/v1/flows/packet-journey/{flow_id}",
        ) as resp:
            if resp.status_code not in (200, 404):
                resp.failure(f"Unexpected status: {resp.status_code}")

    @task(3)
    def get_blast_radius(self) -> None:
        fd = random.choice(SAMPLE_FAULT_DOMAINS)
        with self.client.get(
            f"/v1/loss-attribution/blast-radius?fault_domain={fd}&window=30",
            catch_response=True,
            name="/v1/loss-attribution/blast-radius",
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Unexpected status: {resp.status_code}")

    @task(2)
    def get_trace(self) -> None:
        trace_id = random.choice(SAMPLE_TRACE_IDS)
        with self.client.get(
            f"/v1/traces/{trace_id}",
            catch_response=True,
            name="/v1/traces/{trace_id}",
        ) as resp:
            if resp.status_code not in (200, 404):
                resp.failure(f"Unexpected status: {resp.status_code}")

    @task(1)
    def query_loss_high_confidence(self) -> None:
        with self.client.get(
            "/v1/loss-attribution/?window=60&min_confidence=0.9",
            catch_response=True,
            name="/v1/loss-attribution/ (high confidence)",
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Unexpected status: {resp.status_code}")


class CustomerUser(HttpUser):
    """Simulates a customer running self-service diagnostics."""

    wait_time = between(10, 30)
    weight = 30

    @task(3)
    def check_slo(self) -> None:
        sub_id = random.choice(SAMPLE_SUBSCRIPTIONS)
        with self.client.get(
            f"/v1/slo/?service={sub_id}&window=1",
            catch_response=True,
            name="/v1/slo/ (customer 1h)",
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Unexpected status: {resp.status_code}")

    @task(2)
    def query_my_flows(self) -> None:
        src = random.choice(SAMPLE_IPS)
        with self.client.get(
            f"/v1/flows/?src={src}&window=60",
            catch_response=True,
            name="/v1/flows/ (customer 60m)",
        ) as resp:
            if resp.status_code not in (200, 404):
                resp.failure(f"Unexpected status: {resp.status_code}")

    @task(1)
    def check_loss(self) -> None:
        with self.client.get(
            "/v1/loss-attribution/?window=60&min_confidence=0.5",
            catch_response=True,
            name="/v1/loss-attribution/ (customer)",
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Unexpected status: {resp.status_code}")
