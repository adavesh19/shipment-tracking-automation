# Shipment Tracking Automation (PoC)

Practical assessment submission for **Ayyo Tech Solutions LLP (SDE Intern, Product Engineering)** by **Adavesh Adavimath**.

This prototype demonstrates how to turn an unreliable, multi-carrier tracking workflow into a **traceable, status-truthful tracking service** designed to scale cleanly to **27 Logistics Service Providers (LSPs)**.

---

## Quick Start (Run Locally in Under 60 Seconds)

```bash
python3 -m venv .venv
source .venv/bin/activate        # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open **http://127.0.0.1:8000** in your browser.
Interactive API docs are also available at **http://127.0.0.1:8000/docs**.

Run the automated test suite:

```bash
python3 -m unittest discover -s tests -v
```

> **Note on Simulated Data:** All 3 PoC provider adapters use explicitly labeled `SIMULATED` data (tagged in the database, API responses, audit trail, and UI badges) so every operational state can be verified cleanly without private carrier credentials.

---

## Task 1: Proposed Approach

### 1. Understanding the Business Requirement
Shipment references (`BOL`, `AWB`, `Container`, `Booking`) are already extracted upstream. The core bottleneck is not fetching data once, it is **operational trust**:
1. Different LSPs expose wildly different interfaces (clean REST APIs, messy HTML portals, CAPTCHA-protected web forms, or EDI feeds) and different status vocabularies.
2. When a carrier portal times out, rate-limits, or changes its HTML layout, naive scrapers either crash silently or display stale cached data as if it were current.
3. Operations teams need to know **what happened, when it was last verified, and whether the data can be trusted right now**, without manually checking 27 carrier portals.

### 2. Key Questions & Assumptions
Before building for full production, I would confirm the following with operations and product stakeholders:
- **Carrier mix:** Of the 27 initial LSPs, how many offer official APIs or EDI credentials under Ayyo's customer accounts versus public web portals only?
- **Freshness SLAs by mode:** Air freight (`AWB`) typically needs updates every 2 to 6 hours; ocean freight (`BOL`/`Container`) is usually fine at 12 to 24 hours.
- **Volume & cost ceiling:** How many active shipments are tracked concurrently? This determines whether a visibility aggregator (such as Vizion, Project44, or CargoSmart) is cheaper than maintaining custom browser scrapers.
- **Compliance & ToS:** Which carrier portals permit automated access versus requiring partner API keys?

**PoC Assumptions:**
- Document extraction is out of scope; structured references enter via API or UI.
- Every shipment has a configurable freshness SLA (`stale_after_hours`, defaulting to 12h).
- Failures must never overwrite or erase the last verified milestone; instead, they must surface an explicit `UNAVAILABLE` or `STALE` state alongside the last verified timestamp.

### 3. Proposed Architecture & Why I Chose It
I chose a **Pluggable Provider Adapter + Canonical Event Store + Immutable Audit Log** architecture in **Python (FastAPI + SQLite for PoC, PostgreSQL + Redis/Celery for production)**:

1. **Unified Adapter Interface (`BaseLSPAdapter` + `ProviderRegistry`):**
   Every LSP implements one contract (`fetch_tracking(ref, ref_type) -> AdapterFetchResult`). Adding LSP #4 through #27 never touches core orchestration, database, or UI code.
2. **Three-Tier Integration Strategy for 27 LSPs:**
   - **Tier 1 (Direct APIs):** OAuth/API-key JSON clients with DCSA-style mappers (fastest, cheapest, highest reliability).
   - **Tier 2 (Aggregator / EDI Webhooks):** A single webhook adapter covering multiple ocean/air carriers where commercial aggregators beat maintaining brittle scrapers.
   - **Tier 3 (Browser / HTML Automation):** Playwright + BeautifulSoup workers with deterministic CSS selectors first, semantic fallback second, and bounded LLM extraction only when deterministic parsing fails (emitting a DOM-drift alert so engineers fix the selector permanently).
3. **Truthfulness State Machine (`FreshnessState`):**
   Separates **shipment progress** (`CanonicalStatus`: `BOOKED`, `IN_TRANSIT`, `CUSTOMS_HOLD`, `DELIVERED`, etc.) from **data reliability** (`VERIFIED`, `STALE`, `UNAVAILABLE`, `NOT_FOUND`, `NEVER_CHECKED`). Staleness is re-evaluated dynamically at read time so an unrefreshed record automatically transitions from `VERIFIED` to `STALE` once its SLA expires.
4. **Immutable Fetch Audit Trail (`fetch_audit_logs`):**
   Every attempt records `fetched_at`, `provider_id`, `source_mode`, `integration_tier`, `outcome`, `attempts`, `latency_ms`, `http_status`, `parser_strategy`, `raw_payload_hash`, and a JSON snapshot of the raw provider payload.

### 4. Key Trade-Offs
- **Deterministic parsers first, AI fallback second:** Running an LLM on every page load is slow, expensive, and non-deterministic. Deterministic JSON/CSS parsers handle 95%+ of traffic at near-zero cost, while heuristic/AI fallbacks keep ops running during carrier redesigns and trigger engineering alerts.
- **Pull-on-demand + scheduled polling vs. webhooks:** Most regional LSPs do not offer webhooks. A hybrid model (webhooks where available, priority-based polling for active shipments) balances latency against carrier rate limits.
- **SQLite for PoC vs. PostgreSQL in production:** SQLite gives zero-friction setup for a 3-hour prototype while preserving relational integrity and exact SQL semantics for easy migration to PostgreSQL.

### 5. How I Would Evaluate Success
- **Freshness SLA Compliance:** % of active shipments with `VERIFIED` status inside their mode-specific SLA window (target: >98% for API carriers, >92% for portal carriers).
- **Zero Silent Staleness:** 100% of outdated or failed fetches explicitly flagged as `STALE` or `UNAVAILABLE` with root-cause error codes.
- **Parse Reliability & MTTR:** Rate of fallback activations (`dom_drift_table_fallback`) and mean time to repair a broken carrier selector (<4 hours).
- **End-to-End Traceability:** Every displayed milestone links back to a hashed raw provider snapshot and timestamp.

---

## Task 2: What Was Built (Proof of Concept)

To fit the 3-hour timebox cleanly while proving the hardest reliability mechanics, I prioritized a working vertical slice with **3 representative provider adapters** and an **Ops Control Tower dashboard**:

1. **`maersk_api` (Tier 1: Structured REST API Pattern, Simulated):**
   Normalizes DCSA-style carrier codes into canonical milestones. Any reference ending in `0000` returns HTTP 404 (`NOT_FOUND`) to prove distinction between invalid references and carrier outages.
2. **`dhl_portal_html` (Tier 2: HTML / Browser Scraper Pattern, Simulated):**
   Parses real raw HTML using **BeautifulSoup4**. Any reference containing `DRIFT` serves redesigned HTML with broken CSS classes, automatically triggering `dom_drift_table_fallback` and logging the fallback strategy in the audit trail.
3. **`flaky_carrier_portal` (Tier 3: Unreliable / Rate-Limited Portal Pattern, Simulated):**
   Returns HTTP 429 (`PROVIDER_RATE_LIMITED`) by default. The orchestrator performs bounded retries, preserves the 36-hour-old last-verified milestone, flips the shipment to `UNAVAILABLE`, and records every attempt in the audit log. References ending in `OK` simulate recovery.

### Seeded Demo Scenarios (Visible Immediately on Startup)
- `MAEU9284710` (`CONTAINER`, `maersk_api`) -> **VERIFIED** with 4 normalized milestones.
- `176-48291045` (`AWB`, `dhl_portal_html`) -> **VERIFIED** via deterministic CSS parser.
- `COSU63918274` (`BOL`, `flaky_carrier_portal`) -> **STALE** (last verified 36h ago; clicking **Refresh** triggers HTTP 429 and transitions it to **UNAVAILABLE** while preserving the last known milestone).
- `MAEU0000000` (`CONTAINER`, `maersk_api`) -> **NOT_FOUND** (404 invalid reference).

---

## Task 3: What Remains for Production (Scaling to 27 LSPs)

### Intentionally Out of Scope in This 3-Hour PoC
- Live carrier HTTP calls, OAuth credential vaulting, and Playwright browser workers (simulated adapters used instead to avoid ToS issues and credential blockers).
- Background scheduling, distributed queues, and per-provider rate-limit buckets.
- Multi-tenant authentication, RBAC, and ops alerting (Slack/Email/PagerDuty).

### Dependencies & Risks
- **Carrier API Onboarding Lag:** Getting sandbox and production API keys from 10+ enterprise carriers often takes 2 to 6 weeks of commercial paperwork.
- **Anti-Bot & CAPTCHA Friction:** Portal-only LSPs frequently deploy Cloudflare/Akamai challenges that break headless browsers without managed proxy/session infrastructure.
- **Schema & DOM Drift:** Carrier websites change layouts without notice; without automated drift detection, parsers silently return empty lists.
- **Reference Ambiguity:** Some carriers require both container number and BOL or SCAC code to resolve a shipment.

### Prioritized Production Roadmap
1. **P0 (Weeks 1 to 2) — Async Orchestration & Persistence:** Migrate SQLite to PostgreSQL (JSONB for raw snapshots + retention policies), add Redis + Celery/BullMQ workers, per-LSP token-bucket rate limiters, and circuit breakers so one failing carrier never stalls the other 26.
2. **P0 (Weeks 2 to 3) — Onboard Top 80% Volume Carriers (Tier 1 & Tier 2):** Integrate direct APIs for high-volume carriers and evaluate a visibility aggregator for long-tail ocean/air carriers to cut maintenance overhead.
3. **P1 (Weeks 3 to 5) — Browser Automation Pool & Drift Alerting (Tier 3):** Deploy isolated Playwright workers for remaining portal-only LSPs, store screenshot/HTML failure artifacts, add schema-drift alerts when fallback parsers fire, and use bounded LLM extraction strictly as a self-healing fallback with confidence checks.
4. **P2 (Week 6+) — Adaptive Polling & Ops Notifications:** Poll shipments faster near departure/customs/ETA windows and slower mid-ocean; stop polling after `DELIVERED`; emit webhooks/alerts on `CUSTOMS_HOLD`, ETA slippage, or prolonged `STALE` states.
