from __future__ import annotations

import time
from datetime import timedelta
from typing import Any

from app.adapters.registry import ProviderRegistry
from app.database import TrackerDatabase, parse_iso, to_iso, utc_now
from app.models import (
    AuditLogOut,
    CanonicalStatus,
    FreshnessState,
    ReferenceType,
    ShipmentCreateRequest,
    ShipmentDetailOut,
    ShipmentSummaryOut,
    SourceMode,
    TrackingEventOut,
)

RETRYABLE_ERROR_CODES = {"PROVIDER_RATE_LIMITED", "TIMEOUT", "UPSTREAM_5XX"}


class TrackingService:
    """Core tracking orchestrator enforcing truthfulness, retries, staleness SLA, and audit logging."""

    def __init__(self, db: TrackerDatabase, registry: ProviderRegistry) -> None:
        self.db = db
        self.registry = registry

    def _compute_live_freshness(self, row: dict[str, Any]) -> tuple[FreshnessState, str]:
        """Re-evaluate staleness dynamically at read time so outdated records are never shown as verified."""
        stored_state = FreshnessState(row["freshness_state"])
        last_verified = parse_iso(row["last_verified_at"])
        stale_hours = int(row["stale_after_hours"])
        now = utc_now()

        if stored_state in (FreshnessState.UNAVAILABLE, FreshnessState.NOT_FOUND, FreshnessState.NEVER_CHECKED):
            if stored_state == FreshnessState.UNAVAILABLE and last_verified is not None:
                age_h = round((now - last_verified).total_seconds() / 3600, 1)
                return (
                    FreshnessState.UNAVAILABLE,
                    f"Provider unavailable ({row['last_error'] or 'fetch failed'}). Showing last verified update from {age_h}h ago.",
                )
            return stored_state, row["freshness_reason"]

        if last_verified is None:
            return FreshnessState.NEVER_CHECKED, "Not yet verified against provider."

        age = now - last_verified
        if age > timedelta(hours=stale_hours):
            age_h = round(age.total_seconds() / 3600, 1)
            return (
                FreshnessState.STALE,
                f"Outdated: last verified {age_h}h ago (exceeds {stale_hours}h SLA). Refresh required.",
            )

        age_m = max(0, int(age.total_seconds() // 60))
        return FreshnessState.VERIFIED, f"Verified {age_m}m ago (within {stale_hours}h SLA)."

    def _format_summary(self, row: dict[str, Any]) -> ShipmentSummaryOut:
        freshness_state, freshness_reason = self._compute_live_freshness(row)
        try:
            provider_name = self.registry.get(row["provider_id"]).name
        except KeyError:
            provider_name = row["provider_id"]

        return ShipmentSummaryOut(
            id=row["id"],
            reference_number=row["reference_number"],
            reference_type=ReferenceType(row["reference_type"]),
            provider_id=row["provider_id"],
            provider_name=provider_name,
            origin=row["origin"],
            destination=row["destination"],
            canonical_status=CanonicalStatus(row["canonical_status"]),
            freshness_state=freshness_state,
            freshness_reason=freshness_reason,
            source_mode=SourceMode(row["source_mode"]),
            current_location=row["current_location"],
            eta=row["eta"],
            last_verified_at=row["last_verified_at"],
            last_attempted_at=row["last_attempted_at"],
            last_error=row["last_error"],
            stale_after_hours=int(row["stale_after_hours"]),
            event_count=int(row["event_count"]),
        )

    def list_shipments(self) -> list[ShipmentSummaryOut]:
        return [self._format_summary(row) for row in self.db.list_shipments()]

    def get_shipment_detail(self, shipment_id: int) -> ShipmentDetailOut:
        row = self.db.get_shipment(shipment_id)
        if not row:
            raise LookupError(f"Shipment {shipment_id} not found.")
        summary = self._format_summary(row)
        events = [TrackingEventOut(**ev) for ev in self.db.get_events(shipment_id)]
        audits = [AuditLogOut(**al) for al in self.db.get_audit_logs(shipment_id)]
        return ShipmentDetailOut(**summary.model_dump(), events=events, audit_logs=audits)

    def create_shipment(self, payload: ShipmentCreateRequest) -> ShipmentDetailOut:
        adapter = self.registry.get(payload.provider_id)
        shipment_id = self.db.create_shipment(
            reference_number=payload.reference_number,
            reference_type=payload.reference_type.value,
            provider_id=payload.provider_id,
            origin=payload.origin,
            destination=payload.destination,
            stale_after_hours=payload.stale_after_hours,
            source_mode=adapter.source_mode.value,
        )
        return self.refresh_shipment(shipment_id)

    def refresh_shipment(self, shipment_id: int, max_attempts: int = 2) -> ShipmentDetailOut:
        row = self.db.get_shipment(shipment_id)
        if not row:
            raise LookupError(f"Shipment {shipment_id} not found.")

        adapter = self.registry.get(row["provider_id"])
        ref_type = ReferenceType(row["reference_type"])
        ref_num = row["reference_number"]

        start = time.perf_counter()
        attempts = 0
        result = None

        while attempts < max_attempts:
            attempts += 1
            result = adapter.fetch_tracking(ref_num, ref_type)
            if result.ok or (result.error_code not in RETRYABLE_ERROR_CODES):
                break
            # Brief bounded backoff for PoC (in production: async queue with exponential jitter)
            time.sleep(0.05 * attempts)

        assert result is not None
        latency_ms = max(1, int((time.perf_counter() - start) * 1000))
        now_iso = to_iso(utc_now())

        if result.ok:
            event_dicts = [
                {
                    "event_time": to_iso(ev.event_time),
                    "status": ev.status.value,
                    "location": ev.location,
                    "description": ev.description,
                    "raw_status": ev.raw_status,
                }
                for ev in result.events
            ]
            self.db.upsert_events(shipment_id, event_dicts)
            self.db.update_shipment_verified(
                shipment_id=shipment_id,
                canonical_status=(result.canonical_status or CanonicalStatus.UNKNOWN).value,
                current_location=result.current_location,
                eta=to_iso(result.eta),
                verified_at=now_iso,
                source_mode=result.source_mode.value,
            )
            outcome = "VERIFIED"
        else:
            if result.error_code == "NOT_FOUND":
                state = FreshnessState.NOT_FOUND.value
                reason = f"Reference not found at provider: {result.error_message}"
                outcome = "NOT_FOUND"
            else:
                state = FreshnessState.UNAVAILABLE.value
                reason = f"Provider unavailable ({result.error_code}): {result.error_message}"
                outcome = "UNAVAILABLE"

            self.db.update_shipment_failure(
                shipment_id=shipment_id,
                freshness_state=state,
                freshness_reason=reason,
                attempted_at=now_iso,
                last_error=f"{result.error_code}: {result.error_message}",
            )

        self.db.insert_audit_log(
            shipment_id=shipment_id,
            fetched_at=now_iso,
            provider_id=result.provider_id,
            source_mode=result.source_mode.value,
            integration_tier=result.integration_tier.value,
            outcome=outcome,
            attempts=attempts,
            latency_ms=latency_ms,
            http_status=result.http_status,
            error_code=result.error_code,
            error_message=result.error_message,
            parser_strategy=result.parser_strategy,
            raw_snapshot=result.raw_payload,
        )

        return self.get_shipment_detail(shipment_id)

    def refresh_all(self) -> list[ShipmentSummaryOut]:
        for row in self.db.list_shipments():
            self.refresh_shipment(int(row["id"]))
        return self.list_shipments()
