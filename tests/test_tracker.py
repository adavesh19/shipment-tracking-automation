from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.adapters.registry import ProviderRegistry
from app.database import TrackerDatabase, to_iso, utc_now
from app.main import create_app
from app.models import FreshnessState, ReferenceType, ShipmentCreateRequest
from app.service import TrackingService


class ShipmentTrackerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_tracker.db"
        self.db = TrackerDatabase(self.db_path)
        self.registry = ProviderRegistry()
        self.service = TrackingService(db=self.db, registry=self.registry)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_tier1_api_verified_and_not_found(self) -> None:
        verified = self.service.create_shipment(
            ShipmentCreateRequest(
                reference_number="MAEU7788991",
                reference_type=ReferenceType.CONTAINER,
                provider_id="maersk_api",
                origin="Mumbai, IN",
                destination="Rotterdam, NL",
            )
        )
        self.assertEqual(verified.freshness_state, FreshnessState.VERIFIED)
        self.assertGreaterEqual(verified.event_count, 4)
        self.assertEqual(len(verified.audit_logs), 1)
        self.assertEqual(verified.audit_logs[0].outcome, "VERIFIED")

        missing = self.service.create_shipment(
            ShipmentCreateRequest(
                reference_number="MAEU1230000",
                reference_type=ReferenceType.CONTAINER,
                provider_id="maersk_api",
                origin="Mumbai, IN",
                destination="Rotterdam, NL",
            )
        )
        self.assertEqual(missing.freshness_state, FreshnessState.NOT_FOUND)
        self.assertEqual(missing.audit_logs[0].http_status, 404)

    def test_tier2_html_portal_and_dom_drift_fallback(self) -> None:
        normal = self.service.create_shipment(
            ShipmentCreateRequest(
                reference_number="176-99887766",
                reference_type=ReferenceType.AWB,
                provider_id="dhl_portal_html",
                origin="BLR",
                destination="FRA",
            )
        )
        self.assertEqual(normal.freshness_state, FreshnessState.VERIFIED)
        self.assertEqual(normal.audit_logs[0].parser_strategy, "deterministic_css_selector")

        drifted = self.service.create_shipment(
            ShipmentCreateRequest(
                reference_number="AWB-DRIFT-101",
                reference_type=ReferenceType.AWB,
                provider_id="dhl_portal_html",
                origin="BLR",
                destination="FRA",
            )
        )
        self.assertEqual(drifted.freshness_state, FreshnessState.VERIFIED)
        self.assertEqual(drifted.audit_logs[0].parser_strategy, "dom_drift_table_fallback")

    def test_tier3_flaky_provider_preserves_last_verified_state(self) -> None:
        sid = self.db.create_shipment(
            reference_number="COSU11223344",
            reference_type="BOL",
            provider_id="flaky_carrier_portal",
            origin="Chennai, IN",
            destination="Singapore, SG",
            stale_after_hours=12,
        )
        old_ts = to_iso(utc_now() - timedelta(hours=30))
        self.db.update_shipment_verified(
            shipment_id=sid,
            canonical_status="IN_TRANSIT",
            current_location="Bay of Bengal",
            eta=None,
            verified_at=old_ts,
            source_mode="SIMULATED",
        )

        # Before refreshing, dynamic SLA check must mark the 30h-old record STALE.
        before = self.service.get_shipment_detail(sid)
        self.assertEqual(before.freshness_state, FreshnessState.STALE)

        # Refreshing hits simulated HTTP 429; must retry, flag UNAVAILABLE, and preserve last verified data.
        after = self.service.refresh_shipment(sid, max_attempts=2)
        self.assertEqual(after.freshness_state, FreshnessState.UNAVAILABLE)
        self.assertEqual(after.current_location, "Bay of Bengal")
        self.assertEqual(after.last_verified_at, old_ts)
        self.assertEqual(after.audit_logs[0].attempts, 2)
        self.assertEqual(after.audit_logs[0].http_status, 429)

    def test_fastapi_endpoints_work_end_to_end(self) -> None:
        app = create_app(db_path=self.db_path, auto_seed=True)
        client = TestClient(app)

        health = client.get("/api/health")
        self.assertEqual(health.status_code, 200)

        shipments = client.get("/api/shipments")
        self.assertEqual(shipments.status_code, 200)
        data = shipments.json()
        self.assertEqual(len(data), 4)
        states = {row["freshness_state"] for row in data}
        self.assertIn("VERIFIED", states)
        self.assertIn("STALE", states)
        self.assertIn("NOT_FOUND", states)


if __name__ == "__main__":
    unittest.main()
