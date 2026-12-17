from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

CDT_UPSTREAM_URL = (
    os.environ.get("CDT_UPSTREAM_URL")
    or os.environ.get("FID_UPSTREAM_URL")
    or "http://127.0.0.1:8765"
).rstrip("/")
_DEFAULT_ENV_FILES = [
    Path(os.environ["CDT_ENV_FILE"]) if os.environ.get("CDT_ENV_FILE") else None,
    Path(os.environ["FID_ENV_FILE"]) if os.environ.get("FID_ENV_FILE") else None,
    Path.home() / ".config/clubs-discount-tracking/env",
    Path.home() / ".config/fid-mcp/env",
]


def _load_api_token() -> str | None:
    token = os.environ.get("CDT_API_TOKEN") or os.environ.get("FID_API_TOKEN")
    if token:
        return token.strip()
    for env_file in _DEFAULT_ENV_FILES:
        if env_file and env_file.is_file():
            for line in env_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                if key.strip() in ("CDT_API_TOKEN", "FID_API_TOKEN"):
                    return val.strip().strip('"').strip("'")
    return None


def _upstream_headers() -> dict[str, str]:
    headers: dict[str, str] = {"Accept": "application/json"}
    token = _load_api_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


class WalletUpdateRequest(BaseModel):
    club_ids: list[str]
    preferred_city: str | None = None


class SyncRequest(BaseModel):
    club_id: str | None = None
    skip_embeddings: bool = False


app = FastAPI(
    title="Clubs Discounts Web",
    version="0.1.0",
    description="Web UI for Israeli consumer-club & credit-card discounts (fid-mcp)",
)

# fid-mcp uses a single shared sqlite3.Connection across FastAPI worker threads
# and some read endpoints (list_clubs, get_sync_health) don't acquire _db_lock.
# Serializing upstream calls here prevents concurrent SQLite thread contention.
_upstream_lock = asyncio.Lock()


async def _proxy_request(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    timeout: float = 45.0,
) -> Any:
    url = f"{CDT_UPSTREAM_URL}{path}"
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        async with _upstream_lock:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.request(
                    method,
                    url,
                    params=clean_params,
                    json=json_body,
                    headers=_upstream_headers(),
                )
    except httpx.ConnectError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Cannot reach clubs-discount-tracking backend at {CDT_UPSTREAM_URL}: {exc}",
        ) from exc
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail="Timed out waiting for fid-mcp backend",
        ) from exc

    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except Exception:
            detail = resp.text or f"Upstream HTTP {resp.status_code}"
        raise HTTPException(status_code=resp.status_code, detail=detail)

    return resp.json()


@app.get("/api/health")
async def api_health() -> JSONResponse:
    try:
        upstream = await _proxy_request("GET", "/healthz", timeout=10.0)
        return JSONResponse({"status": "ok", "upstream": upstream})
    except HTTPException as exc:
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "upstream_error": exc.detail},
        )


@app.get("/api/compare")
async def api_compare(
    merchant: str = Query(..., min_length=1),
    amount: float | None = Query(None, gt=0),
    clubs: str | None = Query(None),
    channel: str = Query("any"),
    include_other_clubs: bool = Query(False),
    limit: int = Query(30, ge=1, le=100),
) -> Any:
    return await _proxy_request(
        "GET",
        "/v1/compare",
        params={
            "merchant": merchant,
            "amount": amount,
            "clubs": clubs,
            "channel": channel,
            "include_other_clubs": str(include_other_clubs).lower(),
            "limit": limit,
        },
    )


@app.get("/api/search")
async def api_search(
    q: str = Query(..., min_length=1),
    clubs: str | None = Query(None),
    category: str | None = Query(None),
    city: str | None = Query(None),
    amount: float | None = Query(None, gt=0),
    include_giftcards: bool = Query(True),
    limit: int = Query(20, ge=1, le=50),
) -> Any:
    return await _proxy_request(
        "GET",
        "/v1/search",
        params={
            "q": q,
            "clubs": clubs,
            "category": category,
            "city": city,
            "amount": amount,
            "include_giftcards": str(include_giftcards).lower(),
            "limit": limit,
        },
    )


@app.get("/api/city")
async def api_city(
    city: str = Query(..., min_length=2),
    category: str | None = Query(None),
    clubs: str | None = Query(None),
    limit: int = Query(25, ge=1, le=50),
) -> Any:
    return await _proxy_request(
        "GET",
        "/v1/city",
        params={
            "city": city,
            "category": category,
            "clubs": clubs,
            "limit": limit,
        },
    )


@app.get("/api/benefits/{benefit_id:path}")
async def api_benefit_details(benefit_id: str) -> Any:
    return await _proxy_request("GET", f"/v1/benefits/{benefit_id}")


@app.get("/api/clubs")
async def api_clubs(include_stats: bool = Query(True)) -> Any:
    return await _proxy_request(
        "GET",
        "/v1/clubs",
        params={"include_stats": str(include_stats).lower()},
    )


@app.get("/api/wallet")
async def api_get_wallet() -> Any:
    return await _proxy_request("GET", "/v1/wallet")


@app.put("/api/wallet")
async def api_put_wallet(req: WalletUpdateRequest) -> Any:
    return await _proxy_request(
        "PUT",
        "/v1/wallet",
        json_body=req.model_dump(),
    )


@app.get("/api/health/sources")
async def api_sources_health() -> Any:
    return await _proxy_request("GET", "/v1/health/sources")


@app.post("/api/sync")
async def api_sync(req: SyncRequest) -> Any:
    return await _proxy_request(
        "POST",
        "/v1/sync",
        json_body=req.model_dump(),
        timeout=300.0,
    )


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index(request: Request) -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )
