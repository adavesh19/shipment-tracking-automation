from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.adapters.registry import ProviderRegistry
from app.database import TrackerDatabase
from app.models import (
    ProviderInfoOut,
    ShipmentCreateRequest,
    ShipmentDetailOut,
    ShipmentSummaryOut,
)
from app.service import TrackingService

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


def create_app(db_path: Path | str | None = None, auto_seed: bool = True) -> FastAPI:
    app = FastAPI(
        title="Ayyo Shipment Tracking Automation PoC",
        version="1.0.0",
        description="Reliable, traceable multi-LSP shipment tracking prototype.",
    )

    db = TrackerDatabase(db_path) if db_path else TrackerDatabase()
    registry = ProviderRegistry()
    service = TrackingService(db=db, registry=registry)

    if auto_seed:
        db.seed_demo_data_if_empty()
        # Run an initial refresh on never-checked seeded shipments (leaves the 36h stale record untouched so STALE is visible immediately).
        for row in db.list_shipments():
            if row["freshness_state"] == "NEVER_CHECKED":
                service.refresh_shipment(int(row["id"]))

    app.state.service = service
    app.state.registry = registry

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "mode": "POC_SIMULATED_PROVIDERS"}

    @app.get("/api/providers", response_model=list[ProviderInfoOut])
    def list_providers(include_roadmap: bool = True) -> list[ProviderInfoOut]:
        if include_roadmap:
            return registry.list_full_27_scope_roadmap()
        return registry.list_implemented()

    @app.get("/api/shipments", response_model=list[ShipmentSummaryOut])
    def list_shipments() -> list[ShipmentSummaryOut]:
        return service.list_shipments()

    @app.post("/api/shipments", response_model=ShipmentDetailOut, status_code=201)
    def create_shipment(payload: ShipmentCreateRequest) -> ShipmentDetailOut:
        try:
            return service.create_shipment(payload)
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="A shipment with this reference number and provider already exists.",
            ) from exc

    @app.get("/api/shipments/{shipment_id}", response_model=ShipmentDetailOut)
    def get_shipment(shipment_id: int) -> ShipmentDetailOut:
        try:
            return service.get_shipment_detail(shipment_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/shipments/{shipment_id}/refresh", response_model=ShipmentDetailOut)
    def refresh_shipment(shipment_id: int) -> ShipmentDetailOut:
        try:
            return service.refresh_shipment(shipment_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/shipments/refresh-all", response_model=list[ShipmentSummaryOut])
    def refresh_all_shipments() -> list[ShipmentSummaryOut]:
        return service.refresh_all()

    return app


app = create_app()
