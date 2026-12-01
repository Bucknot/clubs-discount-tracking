"""Convert an httpx cookie jar into Playwright `storage_state` cookies (what the vault stores)."""
from __future__ import annotations

from http.cookiejar import CookieJar
from typing import Any


def cookies_to_playwright(jar: CookieJar) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in jar:
        cookie: dict[str, Any] = {
            "name": c.name,
            "value": c.value or "",
            "domain": c.domain,
            "path": c.path or "/",
            "secure": bool(c.secure),
            "httpOnly": "httponly" in {k.lower() for k in getattr(c, "_rest", {})},
            "sameSite": "Lax",
        }
        if c.expires:
            cookie["expires"] = float(c.expires)
        out.append(cookie)
    return out
