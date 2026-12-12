from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

from app.adapters.base import BaseLSPAdapter
from app.models import (
    AdapterFetchResult,
    CanonicalStatus,
    IntegrationTier,
    ReferenceType,
    SourceMode,
    TrackingEvent,
)

KEYWORD_STATUS_MAP: list[tuple[str, CanonicalStatus]] = [
    ("delivered", CanonicalStatus.DELIVERED),
    ("out for delivery", CanonicalStatus.OUT_FOR_DELIVERY),
    ("customs", CanonicalStatus.CUSTOMS_HOLD),
    ("departed", CanonicalStatus.IN_TRANSIT),
    ("arrived", CanonicalStatus.IN_TRANSIT),
    ("picked up", CanonicalStatus.PICKED_UP),
    ("shipment information received", CanonicalStatus.BOOKED),
]


def _classify_status(raw_text: str) -> CanonicalStatus:
    lowered = raw_text.lower()
    for keyword, canonical in KEYWORD_STATUS_MAP:
        if keyword in lowered:
            return canonical
    return CanonicalStatus.UNKNOWN


class DHLPortalHTMLAdapter(BaseLSPAdapter):
    """Tier 2 pattern: HTML/Browser-scraping adapter using BeautifulSoup + selector drift fallback."""

    provider_id = "dhl_portal_html"
    name = "AirExpress Web Portal (Simulated HTML Scraper)"
    integration_tier = IntegrationTier.HTML_BROWSER
    source_mode = SourceMode.SIMULATED
    supported_reference_types = [ReferenceType.AWB, ReferenceType.BOOKING]
    notes = "Simulated carrier tracking webpage parsed via BeautifulSoup. References containing 'DRIFT' trigger DOM-change heuristic fallback."

    def _render_simulated_portal_html(self, reference_number: str, now: datetime) -> str:
        """Produce realistic carrier HTML. If ref contains DRIFT, emit renamed CSS classes to test fallback."""
        t1 = (now - timedelta(hours=40)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t2 = (now - timedelta(hours=22)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t3 = (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")

        if "DRIFT" in reference_number:
            # Simulates carrier frontend redesign where primary CSS selectors break.
            return f"""
            <html><body>
              <section data-v2-tracking="{reference_number}">
                <table>
                  <tr data-row="milestone"><td>{t1}</td><td>Bengaluru Air Cargo (BLR)</td><td>Shipment information received</td></tr>
                  <tr data-row="milestone"><td>{t2}</td><td>Dubai Hub (DXB)</td><td>Departed transit facility</td></tr>
                  <tr data-row="milestone"><td>{t3}</td><td>Frankfurt Airport (FRA)</td><td>Held for customs clearance review</td></tr>
                </table>
              </section>
            </body></html>
            """

        return f"""
        <html><body>
          <div class="carrier-timeline" data-awb="{reference_number}">
            <div class="checkpoint-row">
              <span class="cp-time">{t1}</span>
              <span class="cp-loc">Bengaluru Air Cargo (BLR)</span>
              <span class="cp-status">Shipment picked up at origin facility</span>
            </div>
            <div class="checkpoint-row">
              <span class="cp-time">{t2}</span>
              <span class="cp-loc">Dubai Hub (DXB)</span>
              <span class="cp-status">Departed regional air hub</span>
            </div>
            <div class="checkpoint-row">
              <span class="cp-time">{t3}</span>
              <span class="cp-loc">Frankfurt Airport (FRA)</span>
              <span class="cp-status">Arrived at destination customs clearance hub</span>
            </div>
          </div>
        </body></html>
        """

    def fetch_tracking(self, reference_number: str, reference_type: ReferenceType) -> AdapterFetchResult:
        ref = reference_number.strip().upper()
        now = datetime.now(timezone.utc)
        html = self._render_simulated_portal_html(ref, now)
        soup = BeautifulSoup(html, "html.parser")

        events: list[TrackingEvent] = []
        strategy = "deterministic_css_selector"

        # Primary deterministic parser
        rows = soup.select("div.checkpoint-row")
        if rows:
            for row in rows:
                t_str = row.select_one(".cp-time").get_text(strip=True)
                loc = row.select_one(".cp-loc").get_text(strip=True)
                desc = row.select_one(".cp-status").get_text(strip=True)
                events.append(
                    TrackingEvent(
                        event_time=datetime.fromisoformat(t_str.replace("Z", "+00:00")),
                        status=_classify_status(desc),
                        location=loc,
                        description=desc,
                        raw_status=desc,
                    )
                )
        else:
            # Fallback heuristic parser when carrier DOM classes change (in production, triggers schema-drift alert / LLM fallback)
            strategy = "dom_drift_table_fallback"
            for tr in soup.select("tr[data-row='milestone']"):
                cells = [td.get_text(strip=True) for td in tr.find_all("td")]
                if len(cells) >= 3:
                    events.append(
                        TrackingEvent(
                            event_time=datetime.fromisoformat(cells[0].replace("Z", "+00:00")),
                            status=_classify_status(cells[2]),
                            location=cells[1],
                            description=cells[2],
                            raw_status=cells[2],
                        )
                    )

        if not events:
            return AdapterFetchResult(
                ok=False,
                provider_id=self.provider_id,
                source_mode=self.source_mode,
                integration_tier=self.integration_tier,
                http_status=200,
                error_code="PARSE_FAILURE",
                error_message="Portal HTML loaded but neither primary nor fallback selectors extracted milestones.",
                raw_payload={"simulated": True, "html_length": len(html), "reference": ref},
                parser_strategy=strategy,
            )

        latest = events[-1]
        eta = now + timedelta(days=1, hours=12)
        return AdapterFetchResult(
            ok=True,
            provider_id=self.provider_id,
            source_mode=self.source_mode,
            integration_tier=self.integration_tier,
            http_status=200,
            canonical_status=latest.status,
            current_location=latest.location,
            eta=eta,
            events=events,
            raw_payload={
                "simulated": True,
                "reference": ref,
                "reference_type": reference_type.value,
                "parser_strategy": strategy,
                "html_bytes": len(html),
                "extracted_count": len(events),
            },
            parser_strategy=strategy,
        )
