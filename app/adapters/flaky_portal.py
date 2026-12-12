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


class FlakyCarrierPortalAdapter(BaseLSPAdapter):
    """Tier 3 pattern: Demonstrates rate-limiting/outage behavior and truthful UNAVAILABLE/STALE handling."""

    provider_id = "flaky_carrier_portal"
    name = "CoastalFreight Portal (Simulated Flaky/Rate-Limited LSP)"
    integration_tier = IntegrationTier.FLAKY_PORTAL
    source_mode = SourceMode.SIMULATED
    supported_reference_types = [ReferenceType.BOL, ReferenceType.CONTAINER]
    notes = "Simulated unreliable carrier portal. Fails with HTTP 429 by default to prove stale/unavailable truthfulness; references ending in 'OK' succeed."

    def fetch_tracking(self, reference_number: str, reference_type: ReferenceType) -> AdapterFetchResult:
        ref = reference_number.strip().upper()
        now = datetime.now(timezone.utc)

        if ref.endswith("OK"):
            events = [
                TrackingEvent(
                    event_time=now - timedelta(hours=1),
                    status=CanonicalStatus.IN_TRANSIT,
                    location="Port of Singapore (SGSIN)",
                    description="Vessel berthed and container discharged after portal recovery",
                    raw_status="PORT_DISCHARGE_OK",
                )
            ]
            return AdapterFetchResult(
                ok=True,
                provider_id=self.provider_id,
                source_mode=self.source_mode,
                integration_tier=self.integration_tier,
                http_status=200,
                canonical_status=CanonicalStatus.IN_TRANSIT,
                current_location="Port of Singapore (SGSIN)",
                eta=now + timedelta(days=2),
                events=events,
                raw_payload={"simulated": True, "reference": ref, "status": "RECOVERED"},
                parser_strategy="playwright_dom_v1",
            )

        return AdapterFetchResult(
            ok=False,
            provider_id=self.provider_id,
            source_mode=self.source_mode,
            integration_tier=self.integration_tier,
            http_status=429,
            error_code="PROVIDER_RATE_LIMITED",
            error_message="Carrier portal returned HTTP 429 Too Many Requests (anti-bot throttling). Last verified milestone preserved.",
            raw_payload={
                "simulated": True,
                "reference": ref,
                "reference_type": reference_type.value,
                "http_status": 429,
                "retry_after_seconds": 180,
            },
            parser_strategy="playwright_dom_v1",
        )
