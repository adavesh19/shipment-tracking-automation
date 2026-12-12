from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class ReferenceType(str, Enum):
    BOL = "BOL"
    AWB = "AWB"
    CONTAINER = "CONTAINER"
    BOOKING = "BOOKING"


class CanonicalStatus(str, Enum):
    BOOKED = "BOOKED"
    PICKED_UP = "PICKED_UP"
    IN_TRANSIT = "IN_TRANSIT"
    CUSTOMS_HOLD = "CUSTOMS_HOLD"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    EXCEPTION = "EXCEPTION"
    UNKNOWN = "UNKNOWN"


class FreshnessState(str, Enum):
    VERIFIED = "VERIFIED"
    STALE = "STALE"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_FOUND = "NOT_FOUND"
    NEVER_CHECKED = "NEVER_CHECKED"


class SourceMode(str, Enum):
    SIMULATED = "SIMULATED"
    LIVE = "LIVE"


class IntegrationTier(str, Enum):
    DIRECT_API = "DIRECT_API"
    HTML_BROWSER = "HTML_BROWSER"
    FLAKY_PORTAL = "FLAKY_PORTAL"


class TrackingEvent(BaseModel):
    event_time: datetime
    status: CanonicalStatus
    location: str
    description: str
    raw_status: str


class AdapterFetchResult(BaseModel):
    ok: bool
    provider_id: str
    source_mode: SourceMode
    integration_tier: IntegrationTier
    http_status: Optional[int] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    canonical_status: Optional[CanonicalStatus] = None
    current_location: Optional[str] = None
    eta: Optional[datetime] = None
    events: list[TrackingEvent] = Field(default_factory=list)
    raw_payload: dict[str, Any] = Field(default_factory=dict)
    parser_strategy: str = "deterministic"


class ShipmentCreateRequest(BaseModel):
    reference_number: str = Field(..., min_length=4, max_length=64)
    reference_type: ReferenceType
    provider_id: str
    origin: str = Field(..., min_length=2, max_length=80)
    destination: str = Field(..., min_length=2, max_length=80)
    stale_after_hours: int = Field(default=12, ge=1, le=168)


class TrackingEventOut(BaseModel):
    id: int
    event_time: str
    status: CanonicalStatus
    location: str
    description: str
    raw_status: str


class AuditLogOut(BaseModel):
    id: int
    fetched_at: str
    provider_id: str
    source_mode: SourceMode
    integration_tier: IntegrationTier
    outcome: str
    attempts: int
    latency_ms: int
    http_status: Optional[int]
    error_code: Optional[str]
    error_message: Optional[str]
    parser_strategy: str
    raw_payload_hash: str
    raw_snapshot: dict[str, Any]


class ShipmentSummaryOut(BaseModel):
    id: int
    reference_number: str
    reference_type: ReferenceType
    provider_id: str
    provider_name: str
    origin: str
    destination: str
    canonical_status: CanonicalStatus
    freshness_state: FreshnessState
    freshness_reason: str
    source_mode: SourceMode
    current_location: Optional[str]
    eta: Optional[str]
    last_verified_at: Optional[str]
    last_attempted_at: Optional[str]
    last_error: Optional[str]
    stale_after_hours: int
    event_count: int


class ShipmentDetailOut(ShipmentSummaryOut):
    events: list[TrackingEventOut]
    audit_logs: list[AuditLogOut]


class ProviderInfoOut(BaseModel):
    provider_id: str
    name: str
    integration_tier: IntegrationTier
    source_mode: SourceMode
    supported_reference_types: list[ReferenceType]
    implemented_in_poc: bool
    notes: str
