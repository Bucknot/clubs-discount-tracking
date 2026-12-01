"""HTZone login over the site's own HTTP API (no browser).

  POST /api/auth/login    {email, password}  -> sets the session cookies (HttpOnly) + `htz_session_exp`
  POST /api/auth/refresh  (session cookies)  -> extends the session; the site calls it when fewer than
                                                10 minutes remain
Failures come back as {"error": {"code": ..., "message": ...}}.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx

from clubs_discount_tracking.auth.http_state import cookies_to_playwright

if TYPE_CHECKING:
    from clubs_discount_tracking.auth.vault import AuthVault

SITE_BASE = "https://www.htzone.co.il"
HEADERS = {
    "user-agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "accept": "application/json, text/plain, */*",
    "accept-language": "he-IL,he;q=0.9,en-US;q=0.8,en;q=0.7",
    "origin": SITE_BASE,
    "referer": SITE_BASE + "/login",
}
ERROR_TEXT = {
    "invalid_credentials": "wrong email or password",
    "account_inactive": "the account is not active",
    "validation_failed": "email and password are both required",
    "too_many_requests": "too many attempts, try again in a minute",
}


class LoginError(Exception):
    """The site refused the login; the message says why."""


class HTZoneLogin:
    def __init__(self, email: str, password: str, *, timeout: float = 25.0) -> None:
        self.email = email.strip()
        self._password = password
        self.client = httpx.Client(headers=HEADERS, timeout=timeout, follow_redirects=True)

    def __enter__(self) -> "HTZoneLogin":
        return self

    def __exit__(self, *exc: object) -> None:
        self.client.close()

    def _post(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.client.post(SITE_BASE + path, json=payload) if payload is not None else self.client.post(SITE_BASE + path)
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if resp.status_code >= 400:
            err = body.get("error") if isinstance(body.get("error"), dict) else {}
            code = str(err.get("code") or "")
            raise LoginError(ERROR_TEXT.get(code) or str(err.get("message") or f"HTTP {resp.status_code}"))
        return body

    def login(self) -> dict[str, Any]:
        """Sign in with the email and password. Returns a Playwright storage_state."""
        before = {c.name for c in self.client.cookies.jar}
        self._post("/api/auth/login", {"email": self.email, "password": self._password})
        cookies = cookies_to_playwright(self.client.cookies.jar)
        if not any(c["name"] not in before for c in cookies):
            raise LoginError("login was accepted but the site did not set a session cookie")
        return {"cookies": cookies, "origins": []}


def login_and_store(vault: "AuthVault", email: str | None = None, password: str | None = None) -> int:
    """Sign in and save the session. Missing email/password fall back to the ones saved in the vault.

    The credentials are kept (encrypted) so the nightly sync can sign in again by itself.
    Returns the number of cookies saved.
    """
    saved = (vault.get_club("htzone") or {}).get("credentials") or {}
    email = (email or saved.get("username") or "").strip()
    password = password or saved.get("password") or ""
    if not email or not password:
        raise LoginError("email and password are required (none saved in the vault yet)")
    with HTZoneLogin(email, password) as login:
        state = login.login()
    vault.set_credentials("htzone", username=email, password=password)
    vault.set_storage_state("htzone", state)
    return len(state["cookies"])
