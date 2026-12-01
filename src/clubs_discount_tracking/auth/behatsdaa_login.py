"""Behatsdaa login over the site's own HTTP API (no browser).

Flow (mirrors the SPA's "login with a one-time code"):
  1. POST  /users/loginBySms?memberId=<id>           -> the site texts a code to the member's phone
  2. GET   /users/validateLoginBySms?code=..&memberId=..  -> sets the HttpOnly `AccessToken` cookie

The resulting cookies plus the two localStorage flags the SPA checks on start-up are returned as a
Playwright `storage_state`, which is what the connector and the vault already use.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import httpx

from clubs_discount_tracking.auth.http_state import cookies_to_playwright

if TYPE_CHECKING:
    from clubs_discount_tracking.auth.vault import AuthVault

API_BASE = "https://back.behatsdaa.org.il/api"
SITE_BASE = "https://www.behatsdaa.org.il"
HEADERS = {
    "user-agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "accept": "application/json, text/plain, */*",
    "accept-language": "he-IL,he;q=0.9,en-US;q=0.8,en;q=0.7",
    "origin": SITE_BASE,
    "referer": SITE_BASE + "/",
    "organizationid": "20",
    "native": "false",
}
# What the SPA keeps in localStorage once a member is signed in (it decides login state client-side).
LOCAL_STORAGE_FLAGS = {"userToken": "true", "session_data": "0"}


class LoginError(Exception):
    """The site refused the request; the message is the site's own explanation when it gave one."""


class BehatsdaaOtpLogin:
    def __init__(self, member_id: str, *, timeout: float = 25.0) -> None:
        self.member_id = member_id.strip()
        self.client = httpx.Client(headers=HEADERS, timeout=timeout, follow_redirects=True)

    def __enter__(self) -> "BehatsdaaOtpLogin":
        return self

    def __exit__(self, *exc: object) -> None:
        self.client.close()

    def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        """Send one request; raise LoginError with the site's own message on an HTTP or API-level failure."""
        resp = self.client.request(method, url, **kwargs)
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if resp.status_code >= 400 or body.get("status") is False:
            reason = str(body.get("errorDescription") or body.get("errorTitle") or "").strip()
            if not reason and body.get("errorHTML"):
                reason = "error page returned"
            raise LoginError(f"HTTP {resp.status_code}" + (f": {reason}" if reason else ""))
        return body

    def send_code(self, recaptcha_token: str | None = None) -> str:
        """Ask the site to text a one-time code. Returns the masked contact details it reports, if any."""
        # The first call also receives the Imperva session cookies the API expects.
        self._request("GET", SITE_BASE + "/")
        body = self._request(
            "POST",
            f"{API_BASE}/users/loginBySms",
            params={"memberId": self.member_id},
            json={"memberId": self.member_id},
            headers={"reCaptchaToken": recaptcha_token} if recaptcha_token else {},
        )
        data = body.get("data")
        return str(data) if data else ""

    def verify_code(self, code: str) -> dict[str, Any]:
        """Exchange the code for a session. Returns a Playwright storage_state."""
        self._request(
            "GET",
            f"{API_BASE}/users/validateLoginBySms",
            params={"code": code.strip(), "memberId": self.member_id},
        )
        cookies = cookies_to_playwright(self.client.cookies.jar)
        if not any(c["name"] == "AccessToken" for c in cookies):
            raise LoginError("code accepted but the site did not issue an AccessToken cookie")
        return {
            "cookies": cookies,
            "origins": [
                {"origin": SITE_BASE, "localStorage": [{"name": k, "value": v} for k, v in LOCAL_STORAGE_FLAGS.items()]}
            ],
        }


# ---- two-step flow shared by the CLI and the MCP tools -------------------------------------------
PENDING_TTL_SECONDS = 600


def request_login_code(vault: "AuthVault", member_id: str) -> str:
    """Step 1: the site texts a code to the member. The half-finished session is kept in the vault."""
    with BehatsdaaOtpLogin(member_id) as login:
        contact = login.send_code()
        pending = {
            "member_id": login.member_id,
            "at": time.time(),
            "cookies": [
                {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path or "/"} for c in login.client.cookies.jar
            ],
        }
    vault.set_credentials("behatsdaa", extra={"pending_login": pending})
    return contact


def submit_login_code(vault: "AuthVault", code: str) -> int:
    """Step 2: exchange the code for a session and store it. Returns the number of cookies saved."""
    creds = (vault.get_club("behatsdaa") or {}).get("credentials") or {}
    pending = creds.get("pending_login")
    if not pending or time.time() - float(pending.get("at", 0)) > PENDING_TTL_SECONDS:
        raise LoginError("no recent code request: request a code first (it is valid for a few minutes)")
    with BehatsdaaOtpLogin(pending["member_id"]) as login:
        for c in pending["cookies"]:
            login.client.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
        state = login.verify_code(code)
        member_id = login.member_id
    vault.set_credentials("behatsdaa", id_number=member_id, extra={"pending_login": None})
    vault.set_storage_state("behatsdaa", state)
    return len(state["cookies"])
