"""Typed contracts passed between provider, storage, aggregation and presentation.

Identity rules (see docs/design-pipeline.md, "Identity"):
  * ``obs_id`` is the local identity of one received message. It is assigned by
    SQLite AUTOINCREMENT in ingestion order and is never reused, so it is also
    the ingestion sequence and the cursor used by snapshots and replay.
  * ``provider_event_id`` / ``provider_seq`` are the provider's own identity when
    it sends one. Yahoo PricingData has neither, so both are NULL for Yahoo.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class Arrival:
    """One frame exactly as received, before any interpretation."""

    provider: str
    receipt_time_us: int
    connection_id: int | None
    raw_frame: str


@dataclass(frozen=True)
class Normalized:
    """Provider-neutral fields extracted from one frame.

    ``invalid_reason`` is set when the frame must be quarantined; the frame is
    still stored so the rejection can be inspected.
    """

    provider: str
    symbol: str | None
    source_time_ms: int | None
    price: str | None  # decimal text, rounded to the provider's price precision
    price_raw: float | None
    cumulative_volume: int | None
    market_hours: str | None
    provider_event_id: str | None = None
    provider_seq: int | None = None
    corrects_event_id: str | None = None
    payload_b64: str | None = None
    payload: dict[str, Any] | None = None
    payload_key: str | None = None
    invalid_reason: str | None = None
    extras: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Obs:
    """A stored observation as the aggregation layer sees it (read model)."""

    obs_id: int
    recording_id: int
    connection_id: int | None
    provider: str
    symbol: str | None
    source_time_ms: int | None
    receipt_time_us: int
    price: Decimal | None
    cumulative_volume: int | None
    market_hours: str | None
    validity: str  # valid | invalid
    invalid_reason: str | None
    classification: str  # original | exact_repeat | revision | quarantined
    duplicate_of: int | None
    supersedes: int | None
    revision: int
    same_time_distinct: bool
    arrived_late: bool
    late_by_ms: int | None
    provider_event_id: str | None = None

    @property
    def sort_key(self) -> tuple[int, int]:
        """Source-time order with receipt order (obs_id) as the stable tie-breaker."""
        return (self.source_time_ms or 0, self.obs_id)

    def brief(self) -> dict:
        return {
            "obs_id": self.obs_id,
            "source_time_ms": self.source_time_ms,
            "receipt_time_us": self.receipt_time_us,
            "price": float(self.price) if self.price is not None else None,
            "cumulative_volume": self.cumulative_volume,
            "classification": self.classification,
            "duplicate_of": self.duplicate_of,
            "supersedes": self.supersedes,
            "revision": self.revision,
            "same_time_distinct": self.same_time_distinct,
            "arrived_late": self.arrived_late,
            "late_by_ms": self.late_by_ms,
            "market_hours": self.market_hours,
            "validity": self.validity,
            "invalid_reason": self.invalid_reason,
            "connection_id": self.connection_id,
            "receipt_lag_ms": (self.receipt_time_us // 1000 - self.source_time_ms)
            if self.source_time_ms is not None
            else None,
        }
