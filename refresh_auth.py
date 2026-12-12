#!/usr/bin/env python3
"""Authenticated nightly refresh: Behatsdaa + HTZone (logged in) plus the public sources.

Exit codes: 0 ok | 1 error | 3 a session is missing/expired (re-login needed) | 4 site blocked the request
Logs: state/logs/refresh_auth-YYYYMMDD.log   Summary: state/last-auth-sync.json
Optional env (e.g. from the platform secret store): HTZONE_USER + HTZONE_PASSWORD let the script sign in to
HTZone by itself when its session has lapsed. Behatsdaa always needs a fresh SMS code once its session lapses.
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

from clubs_discount_tracking.auth.htzone_login import HTZoneLogin, LoginError as HtError
from clubs_discount_tracking.auth.vault import AuthVault
from clubs_discount_tracking.config import get_settings
from clubs_discount_tracking.connectors.httpx_page import SITE_BASE as BH_SITE, HttpxPage
from clubs_discount_tracking.db.connection import init_db
from clubs_discount_tracking.sync.pipeline import run_sync
from clubs_discount_tracking.connectors.registry import AUTH_CONNECTOR_CLASSES, PUBLIC_CONNECTOR_CLASSES

DIR = Path("/workspace/mcp-servers/clubs-discount-tracking")
LOGIN = str(DIR / "login.sh")
AUTH_CONNECTORS = ["behatsdaa_auth", "htzone_auth"]
# EVERY public connector the code supports (registry.PUBLIC_CONNECTOR_CLASSES); htzone_public is only used when HTZone login is unavailable.
PUBLIC_CONNECTORS = [c.connector_id for c in PUBLIC_CONNECTOR_CLASSES if c.connector_id != "htzone_public"]
logdir = DIR / "state" / "logs"
logdir.mkdir(parents=True, exist_ok=True)
logfile = logdir / f"refresh_auth-{datetime.now():%Y%m%d}.log"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    handlers=[logging.FileHandler(logfile, encoding="utf-8")],
    force=True,
)
log = logging.getLogger("refresh_auth")


def say(msg: str) -> None:
    print(msg, flush=True)
    log.info(msg)


def check_behatsdaa(vault: AuthVault) -> tuple[str, str]:
    """-> (status, message): ok | expired | blocked | error"""
    state = (vault.get_club("behatsdaa") or {}).get("storage_state")
    if not state or not state.get("cookies"):
        return "expired", f"Behatsdaa: no session stored. Run: {LOGIN} behatsdaa request  then  {LOGIN} behatsdaa submit <code>"
    page = HttpxPage(state)
    try:
        page.warm_up()
        (status, text), = page.evaluate("", [["https://back.behatsdaa.org.il/api/users/getCurrentUser"],
                                              {"organizationid": "20", "native": "true"}])
        if status == 200:
            try:
                ok = bool((json.loads(text) or {}).get("data"))
            except ValueError:
                ok = False
            if ok:
                refreshed = page.cookies_as_state(state)
                vault.set_storage_state("behatsdaa", refreshed)
                return "ok", "Behatsdaa: session valid"
            return "expired", f"Behatsdaa: session no longer logged in. Run: {LOGIN} behatsdaa request  then  {LOGIN} behatsdaa submit <code>"
        if status in (401, 403):
            if "incapsula" in text.lower() or "incident" in text.lower():
                return "blocked", f"Behatsdaa: blocked by the site's bot protection (HTTP {status})"
            return "expired", f"Behatsdaa: session expired (HTTP {status}). Run: {LOGIN} behatsdaa request  then  {LOGIN} behatsdaa submit <code>"
        return "error", f"Behatsdaa: unexpected HTTP {status} on session check"
    finally:
        page.close()


def check_htzone(vault: AuthVault) -> tuple[str, str]:
    entry = vault.get_club("htzone") or {}
    state = entry.get("storage_state")
    creds = entry.get("credentials") or {}
    env_user, env_pw = os.environ.get("HTZONE_USER", ""), os.environ.get("HTZONE_PASSWORD", "")
    user, pw = env_user or creds.get("username", ""), env_pw or creds.get("password", "")

    if state and state.get("cookies"):
        with httpx.Client(timeout=25, follow_redirects=True, headers={"origin": "https://www.htzone.co.il",
                          "user-agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"}) as c:
            for ck in state["cookies"]:
                c.cookies.set(ck["name"], ck["value"], domain=ck.get("domain") or None, path=ck.get("path") or "/")
            try:
                r = c.post("https://www.htzone.co.il/api/auth/refresh")
            except httpx.HTTPError as exc:
                return "error", f"HTZone: session check failed ({type(exc).__name__})"
            if r.status_code < 300:
                from clubs_discount_tracking.auth.http_state import cookies_to_playwright
                vault.set_storage_state("htzone", {"cookies": cookies_to_playwright(c.cookies.jar), "origins": state.get("origins", [])})
                return "ok", "HTZone: session valid (extended via /api/auth/refresh)"
            if r.status_code not in (401, 403):
                return "error", f"HTZone: unexpected HTTP {r.status_code} on session refresh"
    if user and pw:
        try:
            with HTZoneLogin(user, pw) as login:
                new_state = login.login()
        except (HtError, httpx.HTTPError) as exc:
            return "expired", f"HTZone: automatic sign-in failed ({exc}). Check HTZONE_USER/HTZONE_PASSWORD, then run: {LOGIN} htzone"
        vault.set_storage_state("htzone", new_state)
        return "ok", "HTZone: signed in again from HTZONE_USER/HTZONE_PASSWORD"
    return "expired", f"HTZone: session missing/expired and no HTZONE_USER/HTZONE_PASSWORD available. Run: {LOGIN} htzone"


def main() -> int:
    lock = open(DIR / "state" / "refresh.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        say("another refresh is already running; exiting")
        return 1
    t0 = time.time()
    settings = get_settings()
    vault = AuthVault(settings.vault_path, settings.vault_key_path, env_key=settings.vault_key)
    problems: dict[str, str] = {}
    ids: list[str] = []
    for name, fn, cid in (("behatsdaa", check_behatsdaa, "behatsdaa_auth"), ("htzone", check_htzone, "htzone_auth")):
        try:
            st, msg = fn(vault)
        except Exception as exc:  # noqa: BLE001
            st, msg = "error", f"{name}: session check crashed ({type(exc).__name__}: {exc})"
        say(msg)
        if st == "ok":
            ids.append(cid)
        else:
            problems[name] = st
    if "htzone" in problems and not os.environ.get("CDT_AUTH_ONLY"):
        ids.append("htzone_public")  # fall back to the public HTZone banners/merchant list
    # Every other login-only club (bituach_yashir, mami, amex, ...) runs only when a session/credentials exist in the vault.
    other_login: list[str] = []
    for cls in AUTH_CONNECTOR_CLASSES:
        if cls.connector_id in AUTH_CONNECTORS:
            continue
        entry = vault.get_club(cls.club_id) or {}
        if (entry.get("storage_state") or {}).get("cookies") or any((entry.get("credentials") or {}).get(k) for k in ("username", "id_number", "phone")):
            other_login.append(cls.connector_id)
    ids += other_login
    if not os.environ.get("CDT_AUTH_ONLY"):
        ids += PUBLIC_CONNECTORS
    conn = init_db(settings.resolved_db_path)
    # Order matters for the time budget: the logged-in clubs (Behatsdaa can be long) run FIRST and are committed before the
    # ~25 min of public connectors, so a timeout later in the run cannot lose the Behatsdaa chunk that was fetched.
    results: list[dict] = []
    auth_ids = [i for i in ids if i.endswith("_auth")]
    public_ids = [i for i in ids if not i.endswith("_auth")]
    try:
        if auth_ids:
            results += run_sync(conn, settings, connector_ids=auth_ids, include_auth=True, skip_embeddings=True)["results"]
        if public_ids:
            results += run_sync(conn, settings, connector_ids=public_ids, include_auth=False, skip_embeddings=True)["results"]
        # One polite retry pass for public connectors that failed with a transient error (timeouts, 429); gated/blocked ones are not retried.
        retry_ids = [r["connector_id"] for r in results if r["status"] == "error" and r["connector_id"] in PUBLIC_CONNECTORS]
        if retry_ids:
            say(f"retrying after a pause: {', '.join(retry_ids)}")
            time.sleep(90)
            second = run_sync(conn, settings, connector_ids=retry_ids, include_auth=False, skip_embeddings=True)
            by_id = {r["connector_id"]: r for r in second["results"]}
            results = [by_id.get(r["connector_id"], r) for r in results]
        # Search embeddings last; each connector's data is already committed, so an interruption here loses nothing.
        if settings.enable_semantic_search:
            from clubs_discount_tracking.sync.pipeline import embed_missing_offers
            say(f"embeddings: {embed_missing_offers(conn, settings)} offers embedded")
    finally:
        conn.close()
    summary = {"results": results}
    for r in summary["results"]:
        say(f"sync {r['connector_id']}: {r['status']} offers={r.get('fetched_offers')} "
            f"added/updated/off={r.get('added')}/{r.get('updated')}/{r.get('deactivated')}"
            + (f" error={str(r.get('error'))[:200]}" if r.get("error") else ""))
        if r["connector_id"] in AUTH_CONNECTORS and r["status"] != "success":
            key = "behatsdaa" if r["connector_id"].startswith("behatsdaa") else "htzone"
            problems[key] = {"auth_expired": "expired", "blocked": "blocked"}.get(r["status"], "error")
    (DIR / "state" / "last-auth-sync.json").write_text(json.dumps(
        {"finished": datetime.now().isoformat(), "seconds": round(time.time() - t0), "problems": problems, "other_login_connectors": other_login,
         "results": [{k: r.get(k) for k in ("connector_id", "status", "fetched_offers", "added", "updated", "deactivated")}
                     for r in summary["results"]]}, ensure_ascii=False, indent=1))
    if not problems:
        say(f"OK: all done in {round(time.time() - t0)}s")
        return 0
    say("PROBLEMS: " + ", ".join(f"{k}={v}" for k, v in problems.items()))
    if "expired" in problems.values():
        return 3
    if "blocked" in problems.values():
        return 4
    return 1


if __name__ == "__main__":
    sys.exit(main())
