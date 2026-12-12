"""Browser-free page shim for the Behatsdaa API crawl.

The original crawl issues fetch() calls from a stealth-patched headless browser to get past Imperva.
Here the same API calls are made with plain httpx using the member's own session cookies (the same way
the login flow already works), at the crawler's own modest pace. No bot-detection evasion is used: if the
site blocks the request, the sync reports "blocked" and stops.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx

log = logging.getLogger(__name__)
SITE_BASE = "https://www.behatsdaa.org.il"
BASE_HEADERS = {
    "user-agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "accept": "application/json, text/plain, */*",
    "accept-language": "he-IL,he;q=0.9,en-US;q=0.8,en;q=0.7",
    "origin": SITE_BASE,
    "referer": SITE_BASE + "/",
}


class HttpxPage:
    """Implements just the two Page methods the Behatsdaa crawler uses: evaluate() and wait_for_timeout()."""

    def __init__(self, storage_state: dict[str, Any], *, workers: int = 4, timeout: float = 30.0) -> None:
        self.client = httpx.Client(headers=BASE_HEADERS, timeout=timeout, follow_redirects=True)
        for c in (storage_state or {}).get("cookies", []):
            self.client.cookies.set(c["name"], c["value"], domain=c.get("domain") or None, path=c.get("path") or "/")
        self._pool = ThreadPoolExecutor(max_workers=workers)
        self.requests = 0
        self.t0 = time.time()
        self._last_log = 0

    def warm_up(self) -> None:
        try:
            self.client.get(SITE_BASE + "/")  # lets the site hand out its own session cookies, like any visitor
        except httpx.HTTPError:
            pass

    def _one(self, url: str, headers: dict[str, str]) -> list[Any]:
        try:
            r = self.client.get(url, headers=headers)
            return [r.status_code, r.text]
        except httpx.HTTPError as exc:
            return [0, str(exc)]

    def evaluate(self, _js: str, args: list[Any]) -> list[list[Any]]:
        paths, headers = args
        out = list(self._pool.map(lambda p: self._one(p, headers), paths))
        self.requests += len(paths)
        if self.requests - self._last_log >= 200:
            self._last_log = self.requests
            el = max(time.time() - self.t0, 1e-6)
            log.info("behatsdaa http: %d requests in %.0fs (%.1f req/s), AccessToken expires %s",
                     self.requests, el, self.requests / el, self.token_expiry())
        return out

    def token_expiry(self) -> str:
        from datetime import datetime, timezone
        for c in self.client.cookies.jar:
            if c.name == "AccessToken" and c.expires:
                return datetime.fromtimestamp(c.expires, timezone.utc).strftime("%H:%M:%SZ")
        return "n/a"

    def wait_for_timeout(self, ms: int) -> None:
        time.sleep(ms / 1000.0)

    def cookies_as_state(self, previous: dict[str, Any] | None) -> dict[str, Any]:
        from clubs_discount_tracking.auth.http_state import cookies_to_playwright

        return {"cookies": cookies_to_playwright(self.client.cookies.jar), "origins": (previous or {}).get("origins", [])}

    def close(self) -> None:
        self._pool.shutdown(wait=False)
        self.client.close()
