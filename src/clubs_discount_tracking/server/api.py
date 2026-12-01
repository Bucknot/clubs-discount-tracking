from __future__ import annotations

import contextlib
import logging
import os
import signal
import threading
import time
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import PlainTextResponse
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel

from clubs_discount_tracking.observability import get_metrics
from clubs_discount_tracking.server.mcp_server import ServiceRuntime, create_mcp_server
from clubs_discount_tracking.sync.pipeline import run_sync

logger = logging.getLogger(__name__)


class WalletUpdateRequest(BaseModel):
    club_ids: list[str]
    preferred_city: str | None = None


class SyncRequest(BaseModel):
    club_id: str | None = None
    skip_embeddings: bool = False


def create_app(runtime: ServiceRuntime | None = None) -> FastAPI:
    rt = runtime or ServiceRuntime()
    mcp = create_mcp_server(rt)
    mcp_http_app = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    last_activity = [time.monotonic()]
    stop_event = threading.Event()

    def _idle_watchdog() -> None:
        idle_limit = rt.settings.idle_exit_seconds
        if idle_limit <= 0:
            return
        while not stop_event.wait(timeout=10.0):
            if time.monotonic() - last_activity[0] >= idle_limit:
                os.kill(os.getpid(), signal.SIGTERM)
                return

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        watchdog_thread = None
        if rt.settings.idle_exit_seconds > 0:
            watchdog_thread = threading.Thread(target=_idle_watchdog, daemon=True)
            watchdog_thread.start()
        async with mcp.session_manager.run():
            yield
        stop_event.set()
        if watchdog_thread:
            watchdog_thread.join(timeout=1.0)
        if runtime is None:
            rt.close()

    app = FastAPI(
        title="clubs-discount-tracking API",
        version="0.1.0",
        description="Self-hosted Israeli consumer-club & credit-card benefit aggregator (REST + MCP)",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def track_activity_and_auth(request, call_next):
        t0 = time.perf_counter()
        last_activity[0] = time.monotonic()
        token = rt.settings.api_token
        if token and request.url.path != "/healthz":
            auth = request.headers.get("authorization", "")
            if auth != f"Bearer {token}":
                from fastapi.responses import JSONResponse

                get_metrics().inc("cdt_http_requests_total", path=request.url.path, status="401")
                return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
        response = await call_next(request)
        dur_ms = (time.perf_counter() - t0) * 1000.0
        get_metrics().inc("cdt_http_requests_total", path=request.url.path, status=str(response.status_code))
        get_metrics().observe_latency(f"http:{request.url.path}", dur_ms)
        logger.info("%s %s -> %d (%.1fms)", request.method, request.url.path, response.status_code, dur_ms)
        return response

    def _parse_clubs(clubs: str | None) -> list[str] | None:
        if not clubs:
            return None
        return [c.strip().lower() for c in clubs.split(",") if c.strip()]

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "embedder_loaded": rt.embedder.is_loaded}

    @app.get("/metrics", response_class=PlainTextResponse)
    def prometheus_metrics() -> str:
        summary = rt.engine.get_sync_health()["summary"]
        return get_metrics().render_prometheus(
            extra_gauges={
                "cdt_active_offers": float(summary["active_offers"]),
                "cdt_canonical_merchants": float(summary["canonical_merchants"]),
                "cdt_two_hop_links": float(summary["two_hop_instrument_links"]),
                "cdt_embedded_offers": float(summary["embedded_offers"]),
                "cdt_source_alerts": float(summary["alerts_count"]),
                "cdt_embedder_loaded": 1.0 if rt.embedder.is_loaded else 0.0,
            }
        )

    @app.get("/v1/diagnostics")
    def api_diagnostics() -> dict[str, Any]:
        return rt.engine.get_diagnostics(
            db_path=rt.settings.resolved_db_path,
            log_file=rt.log_file,
        )

    @app.get("/v1/compare")
    def api_compare(
        merchant: str = Query(..., min_length=1, description="Merchant/brand name in Hebrew or English"),
        amount: float | None = Query(None, gt=0, description="Planned purchase amount in NIS"),
        clubs: str | None = Query(None, description="Comma-separated club IDs (defaults to saved wallet)"),
        channel: Literal["any", "in_store", "online"] = Query("any"),
        include_other_clubs: bool = Query(False),
        limit: int = Query(25, ge=1, le=100, description="Max deals to return per bucket"),
        debug: bool = Query(False),
    ) -> dict[str, Any]:
        return rt.engine.compare_merchant(
            merchant,
            purchase_amount_nis=amount,
            clubs=_parse_clubs(clubs),
            channel=channel,
            include_other_clubs=include_other_clubs,
            limit=limit,
            debug=debug,
        )

    @app.get("/v1/search")
    def api_search(
        q: str = Query(..., min_length=1, description="Brand, product, or category query"),
        clubs: str | None = Query(None),
        category: str | None = Query(None),
        city: str | None = Query(None),
        amount: float | None = Query(None, gt=0),
        include_giftcards: bool = Query(True),
        limit: int = Query(10, ge=1, le=50),
    ) -> list[dict[str, Any]]:
        deals = rt.engine.search_benefits(
            q,
            clubs=_parse_clubs(clubs),
            category=category,
            city=city,
            purchase_amount_nis=amount,
            include_giftcards=include_giftcards,
            limit=limit,
        )
        return [d.model_dump() for d in deals]

    @app.get("/v1/benefits/{benefit_id:path}")
    def api_benefit_details(benefit_id: str) -> dict[str, Any]:
        details = rt.engine.get_benefit_details(benefit_id)
        if details is None:
            raise HTTPException(status_code=404, detail="Benefit not found")
        return details

    @app.get("/v1/city")
    def api_city_benefits(
        city: str = Query(..., min_length=2),
        category: str | None = Query(None),
        clubs: str | None = Query(None),
        limit: int = Query(15, ge=1, le=50),
    ) -> list[dict[str, Any]]:
        deals = rt.engine.find_city_benefits(
            city,
            category=category,
            clubs=_parse_clubs(clubs),
            limit=limit,
        )
        return [d.model_dump() for d in deals]

    @app.get("/v1/clubs")
    def api_clubs(include_stats: bool = Query(True)) -> list[dict[str, Any]]:
        return rt.engine.list_clubs(include_stats=include_stats)

    @app.get("/v1/health/sources")
    def api_sync_health() -> dict[str, Any]:
        return rt.engine.get_sync_health()

    @app.get("/v1/wallet")
    def api_get_wallet() -> dict[str, Any]:
        return rt.repo.get_wallet_profile()

    @app.put("/v1/wallet")
    def api_set_wallet(req: WalletUpdateRequest) -> dict[str, Any]:
        return rt.repo.set_wallet_profile(req.club_ids, preferred_city=req.preferred_city)

    @app.post("/v1/sync")
    def api_trigger_sync(req: SyncRequest) -> dict[str, Any]:
        ids = [req.club_id] if req.club_id else None
        result = run_sync(
            rt.conn,
            rt.settings,
            connector_ids=ids,
            skip_embeddings=req.skip_embeddings,
        )
        rt.engine.refresh_entity_cache()
        return result

    # Mount Streamable HTTP MCP at /mcp
    app.mount("/", mcp_http_app)
    return app
