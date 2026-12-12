from __future__ import annotations

from app.adapters.base import BaseLSPAdapter
from app.adapters.dhl_portal_html import DHLPortalHTMLAdapter
from app.adapters.flaky_portal import FlakyCarrierPortalAdapter
from app.adapters.maersk_api import MaerskAPIAdapter
from app.models import IntegrationTier, ProviderInfoOut, ReferenceType, SourceMode


class ProviderRegistry:
    """Central registry isolating carrier adapters so onboarding LSPs #4 through #27 requires zero core rewrites."""

    def __init__(self) -> None:
        self._adapters: dict[str, BaseLSPAdapter] = {}
        for adapter in (
            MaerskAPIAdapter(),
            DHLPortalHTMLAdapter(),
            FlakyCarrierPortalAdapter(),
        ):
            self.register(adapter)

    def register(self, adapter: BaseLSPAdapter) -> None:
        self._adapters[adapter.provider_id] = adapter

    def get(self, provider_id: str) -> BaseLSPAdapter:
        if provider_id not in self._adapters:
            raise KeyError(f"Provider '{provider_id}' is not registered.")
        return self._adapters[provider_id]

    def list_implemented(self) -> list[ProviderInfoOut]:
        return [adapter.to_info() for adapter in self._adapters.values()]

    def list_full_27_scope_roadmap(self) -> list[ProviderInfoOut]:
        """Return the 3 active PoC adapters plus a representative blueprint for scaling to all 27 LSPs."""
        items = self.list_implemented()
        planned_buckets = [
            ("planned_tier1_apis", "Tier 1 Direct API Carriers (9 LSPs: MSC, Hapag-Lloyd, CMA CGM, FedEx, UPS, etc.)", IntegrationTier.DIRECT_API, "Standardized OAuth/API-key adapters with DCSA/JSON mappers."),
            ("planned_tier2_aggregators", "Tier 2 Aggregator / EDI Feeds (8 LSPs via Vizion / Project44 / CargoSmart)", IntegrationTier.DIRECT_API, "Single webhook adapter covering multiple ocean & air carriers at lower maintenance cost."),
            ("planned_tier3_browser", "Tier 3 Browser-Automated Portals (7 Regional / Customs Portals)", IntegrationTier.HTML_BROWSER, "Playwright worker pool with selector health checks, residential proxies, and LLM fallback."),
        ]
        for pid, name, tier, notes in planned_buckets:
            items.append(
                ProviderInfoOut(
                    provider_id=pid,
                    name=name,
                    integration_tier=tier,
                    source_mode=SourceMode.SIMULATED,
                    supported_reference_types=[ReferenceType.BOL, ReferenceType.AWB, ReferenceType.CONTAINER],
                    implemented_in_poc=False,
                    notes=notes,
                )
            )
        return items
