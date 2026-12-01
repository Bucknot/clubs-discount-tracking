from __future__ import annotations

import sqlite3
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from clubs_discount_tracking.config import Settings, get_settings
from clubs_discount_tracking.db.connection import init_db
from clubs_discount_tracking.db.repository import Repository
from clubs_discount_tracking.observability import get_metrics
from clubs_discount_tracking.search.embedder import LazyLocalEmbedder
from clubs_discount_tracking.search.engine import SearchEngine
from clubs_discount_tracking.sync.pipeline import run_sync


class ServiceRuntime:
    """Shared lightweight runtime backing both FastMCP tools and FastAPI REST routes."""

    def __init__(self, settings: Settings | None = None, conn: sqlite3.Connection | None = None) -> None:
        self.settings = settings or get_settings()
        self.log_file = self.settings.log_dir / "clubs-discount-tracking.log"
        self.conn = conn or init_db(self.settings.resolved_db_path)
        self.repo = Repository(self.conn)
        # Ensure Tier 4 curated rules are seeded even on a fresh database
        club_count = self.conn.execute("SELECT COUNT(*) FROM clubs").fetchone()[0]
        if club_count == 0 and self.settings.rules_dir.exists():
            self.repo.load_rules_dir(self.settings.rules_dir)

        self.embedder = LazyLocalEmbedder(
            model_name=self.settings.embedding_model,
            threads=self.settings.onnx_threads,
            idle_unload_seconds=self.settings.embedder_idle_unload_seconds,
            enabled=self.settings.enable_semantic_search,
        )
        self.engine = SearchEngine(
            self.conn,
            embedder=self.embedder,
            stale_after_hours=self.settings.stale_after_hours,
        )

    def close(self) -> None:
        self.embedder.unload()
        self.conn.close()


def create_mcp_server(runtime: ServiceRuntime) -> MCPServer:
    mcp = MCPServer(
        name="clubs-discount-tracking",
        instructions=(
            "Israeli consumer-club & credit-card benefit search and discount tracking engine. "
            "Use `compare_merchant` when the user asks for the best discount at a specific store/brand "
            "(optionally with purchase_amount_nis), and `search_benefits` for products, categories, or general discovery. "
            "Results include both direct club coupons/vouchers AND two-hop reloadable multi-brand gift cards."
        ),
    )

    @mcp.tool()
    def compare_merchant(
        merchant_name: str,
        purchase_amount_nis: float | None = None,
        clubs: list[str] | None = None,
        channel: Literal["any", "in_store", "online"] = "any",
        include_other_clubs: bool = False,
        limit: int = 25,
        debug: bool = False,
    ) -> dict[str, Any]:
        """
        Find the single most worthwhile deal AND list all available deals for a specific Israeli merchant
        across direct coupons, standing credit-card discounts, and two-hop multi-brand gift cards.
        Supports Hebrew or English merchant names (e.g. 'Castro', 'קסטרו', 'Aroma', 'Fox').
        Each returned deal includes its direct `source_url` on the club's website.
        Set debug=True to inspect entity resolution confidence and query timings.
        """
        get_metrics().inc("clubs_discount_tracking_tool_calls_total", tool="compare_merchant")
        return runtime.engine.compare_merchant(
            merchant_name,
            purchase_amount_nis=purchase_amount_nis,
            clubs=clubs,
            channel=channel,
            include_other_clubs=include_other_clubs,
            limit=limit,
            debug=debug,
        )

    @mcp.tool()
    def search_benefits(
        query: str,
        clubs: list[str] | None = None,
        category: str | None = None,
        city: str | None = None,
        purchase_amount_nis: float | None = None,
        include_giftcards: bool = True,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """
        Hybrid search (merchant alias + Hebrew/English FTS5 + local multilingual semantic vectors)
        across all Israeli consumer clubs. Works for brands, products, or categories
        (e.g. 'coffee', 'movie tickets', 'spa', 'ארוחת בוקר', 'סינמה סיטי').
        """
        deals = runtime.engine.search_benefits(
            query,
            clubs=clubs,
            category=category,
            city=city,
            purchase_amount_nis=purchase_amount_nis,
            include_giftcards=include_giftcards,
            limit=max(1, min(limit, 50)),
        )
        return [d.model_dump() for d in deals]

    @mcp.tool()
    def get_benefit_details(benefit_id: str) -> dict[str, Any]:
        """Retrieve full terms, limitations, branch cities, expiry, and source URL for a benefit ID."""
        details = runtime.engine.get_benefit_details(benefit_id)
        if details is None:
            return {"error": f"Benefit '{benefit_id}' not found"}
        return details

    @mcp.tool()
    def find_city_benefits(
        city: str,
        category: str | None = None,
        clubs: list[str] | None = None,
        limit: int = 15,
    ) -> list[dict[str, Any]]:
        """Find location-specific club benefits and participating restaurant/retail branches in a given Israeli city."""
        deals = runtime.engine.find_city_benefits(
            city,
            category=category,
            clubs=clubs,
            limit=max(1, min(limit, 50)),
        )
        return [d.model_dump() for d in deals]

    @mcp.tool()
    def list_clubs(include_stats: bool = True) -> list[dict[str, Any]]:
        """List all supported Israeli consumer clubs, auth modes, active offer counts, and last sync status."""
        return runtime.engine.list_clubs(include_stats=include_stats)

    @mcp.tool()
    def manage_wallet(
        action: Literal["get", "set"] = "get",
        club_ids: list[str] | None = None,
        preferred_city: str | None = None,
    ) -> dict[str, Any]:
        """Get or save the user's default wallet of club IDs (e.g. ['behatsdaa', 'htzone', 'bituach_yashir', 'mizrahi_tefahot', 'mami'])."""
        if action == "set":
            return runtime.repo.set_wallet_profile(club_ids or [], preferred_city=preferred_city)
        return runtime.repo.get_wallet_profile()

    @mcp.tool()
    def get_sync_health() -> dict[str, Any]:
        """Return nightly sync observability, database counts, and any stale, quarantined, or auth_expired club alerts."""
        get_metrics().inc("clubs_discount_tracking_tool_calls_total", tool="get_sync_health")
        return runtime.engine.get_sync_health()

    @mcp.tool()
    def get_diagnostics() -> dict[str, Any]:
        """
        Return full debugging diagnostics: RSS memory, uptime, DB/WAL size, ONNX embedder state,
        p50/p95 query latencies, recent zero-result queries, last 20 sync runs with timings,
        and recent warning/error log entries.
        """
        get_metrics().inc("clubs_discount_tracking_tool_calls_total", tool="get_diagnostics")
        return runtime.engine.get_diagnostics(
            db_path=runtime.settings.resolved_db_path if runtime.settings.db_path or runtime.settings.data_dir else None,
            log_file=runtime.log_file,
        )

    @mcp.tool()
    def trigger_sync(
        club_id: str | None = None,
        skip_embeddings: bool = False,
    ) -> dict[str, Any]:
        """Trigger an on-demand sync for a specific club ID (or all configured clubs if omitted)."""
        ids = [club_id] if club_id else None
        result = run_sync(
            runtime.conn,
            runtime.settings,
            connector_ids=ids,
            skip_embeddings=skip_embeddings,
        )
        runtime.engine.refresh_entity_cache()
        return result

    @mcp.tool()
    def behatsdaa_request_login_code(member_id: str) -> dict[str, Any]:
        """
        Start a Behatsdaa login: the site texts a one-time code to the member's phone.
        `member_id` is the member's national ID. Then ask the user for the code and call
        `behatsdaa_submit_login_code`. Needed when `get_sync_health` reports behatsdaa as auth_expired.
        """
        from clubs_discount_tracking.auth.behatsdaa_login import LoginError, request_login_code

        try:
            contact = request_login_code(_vault(runtime), member_id)
        except LoginError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "sent_to": contact or None, "next": "Ask the user for the SMS code, then call behatsdaa_submit_login_code."}

    @mcp.tool()
    def behatsdaa_submit_login_code(code: str) -> dict[str, Any]:
        """Finish the Behatsdaa login with the SMS code the user received; stores the session for the next sync."""
        from clubs_discount_tracking.auth.behatsdaa_login import LoginError, submit_login_code

        try:
            count = submit_login_code(_vault(runtime), code)
        except LoginError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "cookies_saved": count, "next": "Run trigger_sync with club_id='behatsdaa_auth' (or wait for the nightly sync)."}

    @mcp.tool()
    def htzone_login(email: str | None = None, password: str | None = None) -> dict[str, Any]:
        """
        Sign in to HTZone with the member's email and password and store the session for the next sync.
        Omit both to reuse the credentials already saved in the vault (e.g. when get_sync_health reports
        htzone as auth_expired). The credentials are stored encrypted so the nightly sync can sign in itself.
        """
        from clubs_discount_tracking.auth.htzone_login import LoginError, login_and_store

        try:
            count = login_and_store(_vault(runtime), email, password)
        except LoginError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "cookies_saved": count, "next": "Run trigger_sync with club_id='htzone' (or wait for the nightly sync)."}

    return mcp


def _vault(runtime: ServiceRuntime):
    from clubs_discount_tracking.auth.vault import AuthVault

    s = runtime.settings
    return AuthVault(s.vault_path, s.vault_key_path, env_key=s.vault_key)
