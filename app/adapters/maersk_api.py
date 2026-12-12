from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.adapters.base import BaseLSPAdapter
from app.models import (
    AdapterFetchResult,
    CanonicalStatus,
    IntegrationTier,
    ReferenceType,
    SourceMode,
    TrackingEvent,
)

# Maps carrier-specific DCSA/ocean codes into Ayyo's canonical status enum.
CARRIER_STATUS_MAP: dict[str, CanonicalStatus] = {
    "BOOK_CONF": CanonicalStatus.BOOKED,
    "GATE_IN_FULL": CanonicalStatus.PICKED_UP,
    "VESSEL_LOAD": CanonicalStatus.IN_TRANSIT,
    "VESSEL_DEPA": CanonicalStatus.IN_TRANSIT,
    "CUSTOMS_INSPECT": CanonicalStatus.CUSTOMS_HOLD,
    "DISCHARGE_PORT": CanonicalStatus.IN_TRANSIT,
    "GATE_OUT_FULL": CanonicalStatus.OUT_FOR_DELIVERY,
    "DELIVERED": CanonicalStatus.DELIVERED,
}


class MaerskAPIAdapter(BaseLSPAdapter):
    """Tier 1 pattern: Structured REST/JSON API adapter (explicitly SIMULATED for PoC)."""

    provider_id = "maersk_api"
    name = "OceanLine Direct API (Simulated Maersk-style)"
    integration_tier = IntegrationTier.DIRECT_API
    source_mode = SourceMode.SIMULATED
    supported_reference_types = [ReferenceType.CONTAINER, ReferenceType.BOL, ReferenceType.BOOKING]
    notes = "Simulated DCSA-style JSON API. References ending in 0000 return 404 NOT_FOUND to demonstrate invalid reference handling."

    def fetch_tracking(self, reference_number: str, reference_type: ReferenceType) -> AdapterFetchResult:
        ref = reference_number.strip().upper()
        now = datetime.now(timezone.utc)

        if ref.endswith("0000"):
            raw = {
                "simulated": True,
                "carrier": "oceanline_api",
                "reference": ref,
                "error": "SHIPMENT_NOT_FOUND",
                "detail": "No active container or BOL matched this reference in carrier registry.",
            }
            return AdapterFetchResult(
                ok=False,
                provider_id=self.provider_id,
                source_mode=self.source_mode,
                integration_tier=self.integration_tier,
                http_status=404,
                error_code="NOT_FOUND",
                error_message=raw["detail"],
                raw_payload=raw,
                parser_strategy="dcsa_json_v2",
            )

        raw_events = [
            {
                "timestamp": (now - timedelta(days=5)).isoformat(),
                "code": "BOOK_CONF",
                "port": "Nhava Sheva (INNSA), India",
                "remarks": "Booking confirmed and equipment assigned",
            },
            {
                "timestamp": (now - timedelta(days=3, hours=6)).isoformat(),
                "code": "GATE_IN_FULL",
                "port": "Nhava Sheva Terminal 2, India",
                "remarks": "Loaded container gated in at origin terminal",
            },
            {
                "timestamp": (now - timedelta(hours=18)).isoformat(),
                "code": "VESSEL_DEPA",
                "port": "Arabian Sea (Vessel MV HORIZON)",
                "remarks": "Vessel departed origin port on schedule",
            },
            {
                "timestamp": (now - timedelta(hours=2)).isoformat(),
                "code": "DISCHARGE_PORT",
                "port": "Jebel Ali Transshipment Hub, UAE",
                "remarks": "Arrived at transshipment hub for onward feeder connection",
            },
        ]

        normalized_events = [
            TrackingEvent(
                event_time=datetime.fromisoformat(item["timestamp"]),
                status=CARRIER_STATUS_MAP.get(item["code"], CanonicalStatus.UNKNOWN),
                location=item["port"],
                description=item["remarks"],
                raw_status=item["code"],
            )
            for item in raw_events
        ]

        latest = normalized_events[-1]
        eta = now + timedelta(days=9)
        raw_payload = {
            "simulated": True,
            "carrier": "oceanline_api",
            "reference": ref,
            "reference_type": reference_type.value,
            "eta": eta.isoformat(),
            "events": raw_events,
        }

        return AdapterFetchResult(
            ok=True,
            provider_id=self.provider_id,
            source_mode=self.source_mode,
            integration_tier=self.integration_tier,
            http_status=200,
            canonical_status=latest.status,
            current_location=latest.location,
            eta=eta,
            events=normalized_events,
            raw_payload=raw_payload,
            parser_strategy="dcsa_json_v2",
        )
