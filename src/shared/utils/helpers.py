"""Shared utilities for the Hyperscale Observability Platform."""

from __future__ import annotations

import hashlib
import struct
import time
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


def utc_now() -> datetime:
    return datetime.now(tz=timezone.utc)


def generate_id(prefix: str = "") -> str:
    """Generate a short unique ID with optional prefix."""
    uid = uuid4().hex[:16]
    return f"{prefix}{uid}" if prefix else uid


def fnv1a_32(data: bytes) -> int:
    """FNV-1a 32-bit hash for fast partition key generation."""
    FNV_PRIME = 0x01000193
    OFFSET_BASIS = 0x811C9DC5
    h = OFFSET_BASIS
    for byte in data:
        h ^= byte
        h = (h * FNV_PRIME) & 0xFFFFFFFF
    return h


def flow_partition_key(src_ip: str, dst_ip: str, src_port: int, dst_port: int, protocol: int) -> int:
    """Compute a stable partition key for a network flow 5-tuple.

    Uses XOR symmetry so (A→B) and (B→A) hash to the same partition,
    ensuring bidirectional flows land on the same consumer.
    """
    src_bytes = _ip_to_bytes(src_ip) + struct.pack(">H", src_port)
    dst_bytes = _ip_to_bytes(dst_ip) + struct.pack(">H", dst_port)
    proto_bytes = struct.pack(">B", protocol)

    src_hash = fnv1a_32(src_bytes)
    dst_hash = fnv1a_32(dst_bytes)
    combined = struct.pack(">II", src_hash ^ dst_hash, fnv1a_32(proto_bytes))
    return fnv1a_32(combined)


def _ip_to_bytes(ip: str) -> bytes:
    """Convert an IPv4 or IPv6 address string to bytes."""
    import ipaddress
    return ipaddress.ip_address(ip).packed


def monotonic_ms() -> int:
    """Monotonically increasing milliseconds timestamp."""
    return int(time.monotonic() * 1000)


def chunk_list(lst: list[Any], size: int) -> list[list[Any]]:
    """Split a list into chunks of at most `size` items."""
    return [lst[i : i + size] for i in range(0, len(lst), size)]


def truncate_string(s: str, max_len: int = 255) -> str:
    return s[:max_len] if len(s) > max_len else s
