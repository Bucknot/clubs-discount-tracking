# clubs-discount-tracking

A self-hosted, open-source **clubs discount tracking** engine built to run with minimal RAM/CPU overhead on an **Oracle Cloud Free Tier ARM64 VM** (shared with OpenClaw).

It collects benefits nightly across Israeli consumer clubs, credit card benefit portals, and multi-brand gift card networks, normalizes them **100% locally** (zero external LLM API costs), and serves both a **FastAPI REST API** and an **MCP Server** (`stdio` and `streamable-http`).

## Key Capabilities

- **Two-Hop Redemption Modeling:** Compares direct club vouchers/coupons, standing credit-card billing discounts, *and* reloadable multi-brand cards (`Club -> Multi-Brand Card -> Accepting Merchant`, e.g., Hever Teamim 30%, Hever Giftcard 25%, Behatsdaa 20%, Mizrahi Tefahot Executive Gift Card 15%, HTZone Gift Card 14%, DreamCard VIP 10%).
- **Dynamic Basket Economics:** Given a planned purchase amount in NIS, calculates exact NIS savings, effective `%` discount, cap truncation, min-spend eligibility, monthly card spend prerequisites, and double-discount (`kefel mivtzaim`) warnings.
- **Bilingual Hebrew + English Entity Resolution:** Deterministic cross-club merchant matching using website domains, curated aliases + retail groups (Fox Group, Castro-Hoodies, Golf Group, Electra), Hever `search_words`, and `RapidFuzz` phonetic/fuzzy fallbacks.
- **100% Local Hybrid Retrieval:** Combines Exact/Alias Merchant Resolution + Hebrew prefix-expanded SQLite **FTS5 BM25** + local ONNX multilingual vectors (`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, 384-dim via `sqlite-vec`) fused with Reciprocal Rank Fusion (RRF). The ONNX embedder lazy-loads on demand and **auto-unloads after 120s idle**.
- **Anti-Fragile Nightly Sync:** Sequential single-connector runner with a regression quarantine guard (preserves yesterday's valid snapshot if a connector unexpectedly drops >60%).
- **Encrypted Auth Vault (`cdt-auth`):** Fernet-encrypted (`chmod 0600`) storage for user-supplied credentials and Playwright `storage_state` sessions (supporting interactive SSH OTP login and desktop cookie import) for private clubs.

## Quick Start (Local & Oracle Cloud ARM64)

```bash
# 1. Install dependencies (Python 3.12+)
uv sync --python 3.12 --extra browser
uv run playwright install chromium

# 2. Run initial sync of public clubs + curated standing rules
uv run cdt-sync --no-auth

# 3. Inspect database & club health
uv run cdt-sync --health
```

## Configuring Your Private Clubs (`cdt-auth`)

Priority authenticated clubs built in:
- `behatsdaa` (Behatsdaa)
- `htzone` (HTZone member prices)
- `bituach_yashir` (Bituach Yashir — Moadon Yashir)
- `mizrahi_tefahot` (Mizrahi Tefahot — HaKartis / Katom)
- `mami` (Mami Club — public brand + campaign pages incl. Mami Plus exclusives and Mami Money accrual; no login needed. ~750 offers, sync ≈ 1-2 min)
- Plus `beyahad`, `hvr`, `ashmoret`, `kranot`, `extramembers`.

```bash
# Initialize encrypted vault (~/.config/clubs-discount-tracking/vault.enc & vault.key, chmod 0600)
uv run cdt-auth init

# Option A: Interactive login (supports SMS OTP prompts over SSH, or --headed on desktop)
uv run cdt-auth login behatsdaa
uv run cdt-auth login htzone
uv run cdt-auth login bituach_yashir
uv run cdt-auth login mizrahi_tefahot
uv run cdt-auth login mami

# Option B (recommended for strict WAF/OTP portals):
# Export cookies from your desktop browser (Cookie-Editor JSON) and import them once:
uv run cdt-auth import-cookies behatsdaa ~/behatsdaa-cookies.json

# Check vault status (never prints secrets)
uv run cdt-auth status
```

## Running the API & MCP Server

### Mode 1: OpenClaw Local `stdio` MCP (**0 MB idle RAM**)
Configure OpenClaw using [deploy/openclaw-mcp.json](deploy/openclaw-mcp.json) (`cdt-serve --transport stdio`).

### Mode 2: On-Demand HTTP REST + Streamable HTTP MCP (`/mcp`)
```bash
CDT_API_TOKEN="your-secret-token" uv run cdt-serve --transport http --host 127.0.0.1 --port 8765
```

### Mode 3: Oracle Cloud ARM64 `systemd` Deployment (0 MB idle RAM + Nightly Timer)
```bash
mkdir -p ~/.config/systemd/user ~/.config/clubs-discount-tracking
cp deploy/systemd/cdt-* ~/.config/systemd/user/
echo "CDT_API_TOKEN=$(openssl rand -hex 24)" > ~/.config/clubs-discount-tracking/env
chmod 600 ~/.config/clubs-discount-tracking/env

systemctl --user daemon-reload
systemctl --user enable --now cdt-serve.socket
systemctl --user enable --now cdt-sync.timer
```
With `cdt-serve.socket` enabled, `systemd` listens on `127.0.0.1:8765` with **0 MB RAM**, starts `cdt-serve` automatically on the first request, and exits cleanly after 5 minutes of inactivity.

## MCP Tools & REST Endpoints

| MCP Tool | REST Endpoint | Purpose |
| :--- | :--- | :--- |
| `compare_merchant` | `GET /v1/compare?merchant=Fox&amount=300` | Best single deal across direct coupons + two-hop gift cards |
| `search_benefits` | `GET /v1/search?q=coffee&city=...` | Hybrid brand / item / category search (Alias + FTS5 + `sqlite-vec`) |
| `get_benefit_details` | `GET /v1/benefits/{id}` | Full terms, branch cities, expiry, and source URL |
| `find_city_benefits` | `GET /v1/city?city=...` | Location-based deals & restaurant branches |
| `list_clubs` | `GET /v1/clubs` | Supported clubs, auth status, active counts |
| `manage_wallet` | `GET/PUT /v1/wallet` | Save/read your default clubs list |
| `get_sync_health` | `GET /v1/health/sources` | Nightly run telemetry, stale/quarantined/`auth_expired` alerts |
| `get_diagnostics` | `GET /v1/diagnostics` | Full debugging dump: RSS, DB/WAL size, p50/p95 latencies, zero-result queries, last 20 sync runs, recent error logs |
| — | `GET /metrics` | Prometheus metrics (`cdt_process_rss_megabytes`, `cdt_http_requests_total`, `cdt_latency_ms`, `cdt_active_offers`, etc.) |
| `trigger_sync` | `POST /v1/sync` | Trigger on-demand refresh for one or all clubs |

## Logging & Debugging

- **Rotating logs:** Automatically written to `~/.local/share/clubs-discount-tracking/logs/clubs-discount-tracking.log` (5 MB x 3 backups) + `stderr` (never `stdout`, keeping `stdio` MCP clean).
- **JSON logging:** Set `CDT_LOG_FORMAT=json` and `CDT_LOG_LEVEL=DEBUG` in `~/.config/clubs-discount-tracking/env` for structured production logs.
- **Query tracing:** Pass `debug=true` to `compare_merchant` / `GET /v1/compare` to inspect normalized query, entity resolution candidates & confidence, fallback usage, and millisecond timings.

## Web UI (`webapp/`)

A lightweight bilingual (Hebrew/English) FastAPI web interface is included under [`webapp/`](webapp/) for browsing deals, comparing merchants across clubs & multi-brand gift cards, managing your wallet, and inspecting sync health.

```bash
cd webapp
uv sync --python 3.12
CDT_UPSTREAM_URL="http://127.0.0.1:8765" uv run uvicorn app:app --host 127.0.0.1 --port 8039
```
