from __future__ import annotations

from abc import ABC, abstractmethod

from app.models import (
    AdapterFetchResult,
    IntegrationTier,
    ProviderInfoOut,
    ReferenceType,
    SourceMode,
)


class BaseLSPAdapter(ABC):
    """Unified contract every LSP adapter implements so scaling to 27+ providers stays isolated."""

    provider_id: str
    name: str
    integration_tier: IntegrationTier
    source_mode: SourceMode = SourceMode.SIMULATED
    supported_reference_types: list[ReferenceType]
    notes: str

    @abstractmethod
    def fetch_tracking(self, reference_number: str, reference_type: ReferenceType) -> AdapterFetchResult:
        """Fetch raw tracking data from the provider and normalize it into CanonicalStatus + TrackingEvent."""

    def to_info(self) -> ProviderInfoOut:
        return ProviderInfoOut(
            provider_id=self.provider_id,
            name=self.name,
            integration_tier=self.integration_tier,
            source_mode=self.source_mode,
            supported_reference_types=self.supported_reference_types,
            implemented_in_poc=True,
            notes=self.notes,
        )
