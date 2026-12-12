from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "tracker.db"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class TrackerDatabase:
    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = str(db_path)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS shipments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reference_number TEXT NOT NULL,
                    reference_type TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    destination TEXT NOT NULL,
                    canonical_status TEXT NOT NULL DEFAULT 'UNKNOWN',
                    freshness_state TEXT NOT NULL DEFAULT 'NEVER_CHECKED',
                    freshness_reason TEXT NOT NULL DEFAULT 'Not yet fetched from provider',
                    source_mode TEXT NOT NULL DEFAULT 'SIMULATED',
                    current_location TEXT,
                    eta TEXT,
                    last_verified_at TEXT,
                    last_attempted_at TEXT,
                    last_error TEXT,
                    stale_after_hours INTEGER NOT NULL DEFAULT 12,
                    created_at TEXT NOT NULL,
                    UNIQUE(reference_number, provider_id)
                );

                CREATE TABLE IF NOT EXISTS tracking_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shipment_id INTEGER NOT NULL,
                    event_time TEXT NOT NULL,
                    status TEXT NOT NULL,
                    location TEXT NOT NULL,
                    description TEXT NOT NULL,
                    raw_status TEXT NOT NULL,
                    dedupe_key TEXT NOT NULL,
                    FOREIGN KEY (shipment_id) REFERENCES shipments(id) ON DELETE CASCADE,
                    UNIQUE(shipment_id, dedupe_key)
                );

                CREATE TABLE IF NOT EXISTS fetch_audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shipment_id INTEGER NOT NULL,
                    fetched_at TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    source_mode TEXT NOT NULL,
                    integration_tier TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    attempts INTEGER NOT NULL,
                    latency_ms INTEGER NOT NULL,
                    http_status INTEGER,
                    error_code TEXT,
                    error_message TEXT,
                    parser_strategy TEXT NOT NULL,
                    raw_payload_hash TEXT NOT NULL,
                    raw_snapshot_json TEXT NOT NULL,
                    FOREIGN KEY (shipment_id) REFERENCES shipments(id) ON DELETE CASCADE
                );
                """
            )

    def create_shipment(
        self,
        reference_number: str,
        reference_type: str,
        provider_id: str,
        origin: str,
        destination: str,
        stale_after_hours: int = 12,
        source_mode: str = "SIMULATED",
    ) -> int:
        now = to_iso(utc_now())
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO shipments (
                    reference_number, reference_type, provider_id, origin, destination,
                    source_mode, stale_after_hours, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reference_number.strip().upper(),
                    reference_type,
                    provider_id,
                    origin.strip(),
                    destination.strip(),
                    source_mode,
                    stale_after_hours,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def list_shipments(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.*,
                       (SELECT COUNT(*) FROM tracking_events e WHERE e.shipment_id = s.id) AS event_count
                FROM shipments s
                ORDER BY s.id ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def get_shipment(self, shipment_id: int) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT s.*,
                       (SELECT COUNT(*) FROM tracking_events e WHERE e.shipment_id = s.id) AS event_count
                FROM shipments s
                WHERE s.id = ?
                """,
                (shipment_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_events(self, shipment_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, event_time, status, location, description, raw_status
                FROM tracking_events
                WHERE shipment_id = ?
                ORDER BY event_time DESC, id DESC
                """,
                (shipment_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_audit_logs(self, shipment_id: int, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, fetched_at, provider_id, source_mode, integration_tier,
                       outcome, attempts, latency_ms, http_status, error_code,
                       error_message, parser_strategy, raw_payload_hash, raw_snapshot_json
                FROM fetch_audit_logs
                WHERE shipment_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (shipment_id, limit),
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["raw_snapshot"] = json.loads(d.pop("raw_snapshot_json"))
                result.append(d)
            return result

    def upsert_events(self, shipment_id: int, events: list[dict[str, Any]]) -> None:
        with self._connect() as conn:
            for ev in events:
                dedupe_raw = f"{ev['event_time']}|{ev['status']}|{ev['location']}|{ev['raw_status']}"
                dedupe_key = hashlib.sha256(dedupe_raw.encode("utf-8")).hexdigest()[:24]
                conn.execute(
                    """
                    INSERT OR IGNORE INTO tracking_events (
                        shipment_id, event_time, status, location, description, raw_status, dedupe_key
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        shipment_id,
                        ev["event_time"],
                        ev["status"],
                        ev["location"],
                        ev["description"],
                        ev["raw_status"],
                        dedupe_key,
                    ),
                )

    def update_shipment_verified(
        self,
        shipment_id: int,
        canonical_status: str,
        current_location: Optional[str],
        eta: Optional[str],
        verified_at: str,
        source_mode: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE shipments
                SET canonical_status = ?,
                    freshness_state = 'VERIFIED',
                    freshness_reason = 'Verified from provider within SLA window',
                    source_mode = ?,
                    current_location = ?,
                    eta = ?,
                    last_verified_at = ?,
                    last_attempted_at = ?,
                    last_error = NULL
                WHERE id = ?
                """,
                (
                    canonical_status,
                    source_mode,
                    current_location,
                    eta,
                    verified_at,
                    verified_at,
                    shipment_id,
                ),
            )

    def update_shipment_failure(
        self,
        shipment_id: int,
        freshness_state: str,
        freshness_reason: str,
        attempted_at: str,
        last_error: str,
    ) -> None:
        """Preserve last verified milestone & timestamp while explicitly flagging current unreliability."""
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE shipments
                SET freshness_state = ?,
                    freshness_reason = ?,
                    last_attempted_at = ?,
                    last_error = ?
                WHERE id = ?
                """,
                (
                    freshness_state,
                    freshness_reason,
                    attempted_at,
                    last_error,
                    shipment_id,
                ),
            )

    def insert_audit_log(
        self,
        shipment_id: int,
        fetched_at: str,
        provider_id: str,
        source_mode: str,
        integration_tier: str,
        outcome: str,
        attempts: int,
        latency_ms: int,
        http_status: Optional[int],
        error_code: Optional[str],
        error_message: Optional[str],
        parser_strategy: str,
        raw_snapshot: dict[str, Any],
    ) -> None:
        serialized = json.dumps(raw_snapshot, sort_keys=True, default=str)
        payload_hash = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO fetch_audit_logs (
                    shipment_id, fetched_at, provider_id, source_mode, integration_tier,
                    outcome, attempts, latency_ms, http_status, error_code,
                    error_message, parser_strategy, raw_payload_hash, raw_snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    shipment_id,
                    fetched_at,
                    provider_id,
                    source_mode,
                    integration_tier,
                    outcome,
                    attempts,
                    latency_ms,
                    http_status,
                    error_code,
                    error_message,
                    parser_strategy,
                    payload_hash,
                    serialized,
                ),
            )

    def seed_demo_data_if_empty(self) -> None:
        """Seed 4 representative demo shipments covering every reliability state."""
        if self.list_shipments():
            return

        now = utc_now()
        # 1. Verified Ocean Container (Direct API adapter)
        s1 = self.create_shipment(
            reference_number="MAEU9284710",
            reference_type="CONTAINER",
            provider_id="maersk_api",
            origin="Nhava Sheva, IN",
            destination="Rotterdam, NL",
            stale_after_hours=12,
        )
        # 2. Verified Air Waybill (HTML Portal Parser adapter)
        s2 = self.create_shipment(
            reference_number="176-48291045",
            reference_type="AWB",
            provider_id="dhl_portal_html",
            origin="Bengaluru (BLR), IN",
            destination="Frankfurt (FRA), DE",
            stale_after_hours=6,
        )
        # 3. Stale / Outdated Ocean BOL (last verified 36 hours ago, provider currently rate-limiting)
        s3 = self.create_shipment(
            reference_number="COSU63918274",
            reference_type="BOL",
            provider_id="flaky_carrier_portal",
            origin="Chennai, IN",
            destination="Singapore, SG",
            stale_after_hours=12,
        )
        stale_ts = to_iso(now - timedelta(hours=36))
        self.upsert_events(
            s3,
            [
                {
                    "event_time": to_iso(now - timedelta(hours=60)),
                    "status": "BOOKED",
                    "location": "Chennai Port, IN",
                    "description": "Bill of Lading confirmed and container gated in",
                    "raw_status": "GATE_IN_FULL",
                },
                {
                    "event_time": stale_ts,
                    "status": "IN_TRANSIT",
                    "location": "Bay of Bengal (Vessel MV CORAL)",
                    "description": "Vessel departed origin port",
                    "raw_status": "VESSEL_DEPARTED",
                },
            ],
        )
        self.update_shipment_verified(
            shipment_id=s3,
            canonical_status="IN_TRANSIT",
            current_location="Bay of Bengal (Vessel MV CORAL)",
            eta=to_iso(now + timedelta(days=4)),
            verified_at=stale_ts,
            source_mode="SIMULATED",
        )
        self.insert_audit_log(
            shipment_id=s3,
            fetched_at=stale_ts,
            provider_id="flaky_carrier_portal",
            source_mode="SIMULATED",
            integration_tier="FLAKY_PORTAL",
            outcome="VERIFIED",
            attempts=1,
            latency_ms=420,
            http_status=200,
            error_code=None,
            error_message=None,
            parser_strategy="deterministic_html",
            raw_snapshot={"simulated": True, "bol": "COSU63918274", "raw_status": "VESSEL_DEPARTED"},
        )

        # 4. Invalid / Not Found reference (proves NOT_FOUND vs UNAVAILABLE distinction)
        self.create_shipment(
            reference_number="MAEU0000000",
            reference_type="CONTAINER",
            provider_id="maersk_api",
            origin="Mundra, IN",
            destination="Hamburg, DE",
            stale_after_hours=12,
        )
