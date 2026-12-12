from __future__ import annotations

import gc
import hashlib
import json
import logging
import random
import re
import sys
import time
from typing import Any
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.auth.vault import AuthVault
from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload, DEFAULT_HEADERS
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)

# Indicators that a session expired or encountered a CAPTCHA/WAF gate (never bypassed)
_CAPTCHA_HINTS = ("recaptcha", "hcaptcha", "turnstile", "cf-challenge", "captcha", "verify you are human")
_LOGIN_HINTS = ("signin", "login", "התחברות", "כניסה לחברים", "הזדהות", "קוד אימות")

# Imperva/Incapsula markers also appear on healthy pages (the protection script and
# cookies are injected everywhere), so a marker alone never means "blocked".
_IMPERVA_MARKERS = ("_incapsula_resource", "incapsula incident id", "powered by incapsula", "powered by imperva", "x-iinfo")
_IMPERVA_BLOCK_PHRASES = ("incapsula incident id", "request unsuccessful", "access denied")

LOW_RAM_CHROMIUM_ARGS = [
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--no-sandbox",
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-default-apps",
    "--mute-audio",
]

# Extra launch flag for connectors behind bot protection: hides the automation flag.
STEALTH_CHROMIUM_ARGS = ["--disable-blink-features=AutomationControlled"]

# Note: never include non-CORS-safelisted headers (like upgrade-insecure-requests) in
# BrowserContext extra_http_headers — Playwright attaches them to cross-origin fetch/XHR
# requests too, which breaks CORS preflights (e.g. www.behatsdaa.org.il -> back.behatsdaa.org.il).
STEALTH_EXTRA_HEADERS = {
    "sec-ch-ua": '"Chromium";v="126", "Google Chrome";v="126", "Not-A.Brand";v="8"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"macOS"',
    "accept-language": DEFAULT_HEADERS["Accept-Language"],
}

# Patches the most common headless tells before any page script (incl. Imperva's) runs.
STEALTH_INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['he-IL', 'he', 'en-US', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
window.chrome = window.chrome || {runtime: {}};
"""


def is_imperva_block(html_text: str, *, min_visible_chars: int = 400) -> bool:
    """True when the page is an Imperva/Incapsula block or challenge, not a normal page carrying its script.

    A page is treated as blocked when it has an Imperva marker AND either contains a known
    block phrase or has almost no visible text (the challenge/interstitial stub, typically < 1 KB).
    """
    low = html_text.lower()
    if not any(m in low for m in _IMPERVA_MARKERS):
        return False
    if any(p in low for p in _IMPERVA_BLOCK_PHRASES):
        return True
    visible = re.sub(r"<(script|style)\b.*?</\1>", " ", low, flags=re.S)
    visible = re.sub(r"<[^>]+>", " ", visible)
    return len(re.sub(r"\s+", " ", visible).strip()) < min_visible_chars


class ApiGate(Exception):
    """Raised by `fetch_api_offers` when the session/gate prevents reading the catalog."""

    def __init__(self, status: SyncStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


class BaseAuthenticatedConnector(BaseConnector):
    """
    Tier 3 Authenticated Playwright connector base class.
    - Uses user-supplied encrypted `storage_state` (cookies/localStorage) and/or credentials from `AuthVault`.
    - Launches a single low-RAM headless Chromium context and tears it down immediately after scraping.
    - Intercepts JSON API responses AND parses rendered DOM cards for maximum SPA accuracy.
    - Detects CAPTCHAs / expired sessions cleanly without attempting any bypass.
    """

    tier = 3
    requires_auth = True
    login_url: str = ""
    catalog_urls: tuple[str, ...] = ()
    api_url_keywords: tuple[str, ...] = ("benefit", "deal", "voucher", "offer", "catalog", "product", "coupon", "hatav")
    login_selectors: dict[str, str] = {}
    # Opt-in for sites behind Imperva/Incapsula: realistic browser fingerprint, session
    # warm-up and human-like pacing (the session/IP stay constant for the whole run).
    stealth: bool = False
    warmup_url: str = ""
    pace_seconds: tuple[float, float] = (1.5, 4.0)

    def __init__(self, vault: AuthVault | None = None) -> None:
        self.vault = vault

    def _launch_args(self) -> list[str]:
        return LOW_RAM_CHROMIUM_ARGS + (STEALTH_CHROMIUM_ARGS if self.stealth else [])

    def _context_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "user_agent": DEFAULT_HEADERS["User-Agent"],
            "locale": "he-IL",
            "timezone_id": "Asia/Jerusalem",
            "viewport": {"width": 1280, "height": 900},
        }
        if self.stealth:
            kwargs["extra_http_headers"] = dict(STEALTH_EXTRA_HEADERS)
        return kwargs

    def _prepare_context(self, context) -> None:
        if self.stealth:
            context.add_init_script(STEALTH_INIT_SCRIPT)

    def _pace(self, page) -> None:
        if self.stealth:
            page.wait_for_timeout(int(random.uniform(*self.pace_seconds) * 1000))

    def _goto(self, page, url: str):
        """Navigate; on HTTP 429 wait for Retry-After (capped) and retry once."""
        resp = page.goto(url, wait_until="domcontentloaded")
        if self.stealth and resp is not None and resp.status == 429:
            try:
                wait_s = min(float(resp.headers.get("retry-after", "10")), 60.0)
            except ValueError:
                wait_s = 10.0
            logger.warning("[%s] 429 at %s; waiting %.0fs", self.connector_id, url, wait_s)
            page.wait_for_timeout(int(wait_s * 1000))
            resp = page.goto(url, wait_until="domcontentloaded")
        return resp

    def _warm_up(self, page) -> None:
        """Visit the homepage first so Imperva's JS can set its session cookies like a normal visitor."""
        if not (self.stealth and (self.warmup_url or self.login_url)):
            return
        try:
            self._goto(page, self.warmup_url or self.login_url)
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            self._pace(page)
        except Exception as exc:
            logger.debug("[%s] warm-up failed: %s", self.connector_id, exc)

    def refresh_session(self, creds: dict[str, Any]) -> dict[str, Any] | None:
        """Hook: sign in over HTTP with saved credentials before the browser starts.

        Return a fresh Playwright storage_state (already saved to the vault), or None to keep the stored one.
        """
        return None

    def fetch_api_offers(self, page, *, max_pages: int) -> list[RawOffer] | None:
        """Optional hook: crawl the site's own JSON API from the logged-in page.

        Return None to fall back to the generic DOM/intercept scrape; raise `ApiGate` when the
        session is expired or gated. Subclasses that know their backend override this.
        """
        return None

    def _detect_gate(self, url: str, html_text: str) -> SyncStatus | None:
        low_html = html_text.lower()[:20000]
        low_url = url.lower()
        if is_imperva_block(html_text):
            return SyncStatus.BLOCKED
        # A redirect to the login page means the session expired; login pages routinely
        # embed reCAPTCHA, so check this before the generic CAPTCHA hints.
        if any(seg in low_url for seg in ("/login", "/signin", "signin.aspx", "/auth")):
            return SyncStatus.AUTH_EXPIRED
        if any(h in low_html for h in _CAPTCHA_HINTS):
            return SyncStatus.BLOCKED
        return None

    def fetch(self, *, max_pages: int = 15, timeout: float = 25.0) -> ConnectorPayload:
        if self.vault is None:
            return ConnectorPayload(
                status=SyncStatus.AUTH_EXPIRED,
                error_message=f"Vault not configured for {self.club_id}. Run `/workspace/mcp-servers/clubs-discount-tracking/login.sh {self.club_id}`.",
            )
        entry = self.vault.get_club(self.club_id)
        if not entry or (not entry.get("storage_state") and not entry.get("credentials")):
            return ConnectorPayload(
                status=SyncStatus.AUTH_EXPIRED,
                error_message=f"No session/credentials in vault for {self.club_id}. Run `/workspace/mcp-servers/clubs-discount-tracking/login.sh {self.club_id}`.",
            )

        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return ConnectorPayload(
                status=SyncStatus.ERROR,
                error_message="Playwright not installed. Run `uv sync --extra browser && uv run playwright install chromium`.",
            )

        captured_json_payloads: list[tuple[str, Any]] = []
        offers: list[RawOffer] = []
        seen: set[str] = set()
        storage_state = entry.get("storage_state")
        creds = entry.get("credentials") or {}
        storage_state = self.refresh_session(creds) or storage_state

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True, args=self._launch_args())
                try:
                    ctx_kwargs = self._context_kwargs()
                    if storage_state:
                        ctx_kwargs["storage_state"] = storage_state
                    context = browser.new_context(**ctx_kwargs)
                    self._prepare_context(context)
                    page = context.new_page()
                    page.set_default_timeout(int(timeout * 1000))

                    # Block heavy media/fonts to save RAM & bandwidth on Oracle VM
                    page.route(
                        "**/*",
                        lambda route: route.abort()
                        if route.request.resource_type in ("image", "media", "font")
                        else route.continue_(),
                    )

                    uses_api_crawler = type(self).fetch_api_offers is not BaseAuthenticatedConnector.fetch_api_offers

                    def on_response(resp) -> None:
                        try:
                            ctype = (resp.headers.get("content-type") or "").lower()
                            if "application/json" not in ctype:
                                return
                            rurl = resp.url.lower()
                            if any(kw in rurl for kw in self.api_url_keywords):
                                data = resp.json()
                                logger.info("[%s] Intercepted JSON %s", self.connector_id, resp.url)
                                captured_json_payloads.append((resp.url, data))
                        except Exception:
                            pass

                    if not uses_api_crawler:
                        page.on("response", on_response)

                    self._warm_up(page)

                    # Attempt credential login if no storage_state yet and password creds exist
                    if not storage_state and creds and self.login_url:
                        login_status = self._attempt_password_login(page, creds)
                        if login_status != SyncStatus.SUCCESS:
                            return ConnectorPayload(
                                status=login_status,
                                error_message=f"{self.club_id} requires interactive OTP or browser cookies. Run `/workspace/mcp-servers/clubs-discount-tracking/login.sh {self.club_id}`.",
                            )

                    try:
                        api_offers = self.fetch_api_offers(page, max_pages=max_pages)
                    except ApiGate as gate_exc:
                        return ConnectorPayload(
                            status=gate_exc.status,
                            error_message=(
                                f"{self.club_id}: {gate_exc}. "
                                f"Re-authenticate with `/workspace/mcp-servers/clubs-discount-tracking/login.sh {self.club_id}`."
                            ),
                        )
                    if api_offers is not None:
                        for o in api_offers:
                            if o.external_id not in seen:
                                seen.add(o.external_id)
                                offers.append(o)
                    elif uses_api_crawler:
                        # Subclass opted to fall back to generic DOM/intercept scraping
                        page.on("response", on_response)

                    # Visit catalog pages (+ discover category links on SPA portals if needed)
                    visited_urls: set[str] = set()
                    queue = [] if api_offers is not None else list(self.catalog_urls[:max_pages])
                    while queue and len(visited_urls) < max_pages:
                        url = queue.pop(0)
                        if url in visited_urls:
                            continue
                        visited_urls.add(url)
                        self._goto(page, url)
                        page.wait_for_timeout(2500)
                        html_text = page.content()
                        gate = self._detect_gate(page.url, html_text)
                        if gate is not None:
                            return ConnectorPayload(
                                status=gate,
                                error_message=(
                                    f"{self.club_id} session expired or gated ({gate.value}) at {page.url}. "
                                    f"Re-authenticate with `/workspace/mcp-servers/clubs-discount-tracking/login.sh {self.club_id}`."
                                ),
                            )
                        for o in self.parse_dom(html_text, page.url):
                            if o.external_id not in seen:
                                seen.add(o.external_id)
                                offers.append(o)
                        # Discover SPA category links from the homepage on first load
                        if len(visited_urls) == 1:
                            tree = LexborHTMLParser(html_text)
                            for a in tree.css('a[href*="/category"], a[href*="/products"], a[href*="/benefits"]'):
                                href = a.attributes.get("href")
                                if href and not href.startswith("javascript:"):
                                    full = urljoin(page.url, href)
                                    if full not in visited_urls and full not in queue and len(queue) < max_pages:
                                        queue.append(full)
                        self._pace(page)

                    # Parse intercepted SPA JSON responses (skipped when the API crawl already produced offers)
                    for resp_url, payload_obj in ([] if api_offers else captured_json_payloads):
                        for o in self.parse_intercepted_json(payload_obj, resp_url):
                            if o.external_id not in seen:
                                seen.add(o.external_id)
                                offers.append(o)

                    # Persist refreshed session cookies back to encrypted vault
                    refreshed_state = context.storage_state()
                    if refreshed_state.get("cookies"):
                        self.vault.set_storage_state(self.club_id, refreshed_state)
                finally:
                    browser.close()
        except Exception as exc:
            logger.error("Auth connector %s failed: %s", self.connector_id, exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))
        finally:
            gc.collect()

        return ConnectorPayload(
            offers=offers,
            instrument_merchants=dict(getattr(self, "api_instrument_merchants", {}) or {}),
            instruments=list(getattr(self, "api_instruments", []) or []),
            instrument_family_prefix=getattr(self, "api_instrument_family_prefix", None),
            partial=bool(getattr(self, "api_partial", False)),
            scope=getattr(self, "api_scope", None),
        )

    def _attempt_password_login(self, page, creds: dict[str, Any]) -> SyncStatus:
        """Best-effort standard username/password form fill; stops cleanly if OTP or CAPTCHA appears."""
        if not self.login_selectors:
            return SyncStatus.AUTH_EXPIRED
        page.goto(self.login_url, wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        if self._detect_gate(page.url, page.content()) == SyncStatus.BLOCKED:
            return SyncStatus.BLOCKED
        try:
            u_sel = self.login_selectors.get("username")
            p_sel = self.login_selectors.get("password")
            sub_sel = self.login_selectors.get("submit")
            user_val = creds.get("username") or creds.get("id_number") or creds.get("phone")
            pass_val = creds.get("password")
            if not (u_sel and p_sel and user_val and pass_val):
                return SyncStatus.AUTH_EXPIRED
            page.fill(u_sel, str(user_val))
            page.fill(p_sel, str(pass_val))
            if sub_sel:
                page.click(sub_sel)
            else:
                page.keyboard.press("Enter")
            page.wait_for_timeout(3000)
            gate = self._detect_gate(page.url, page.content())
            return gate or SyncStatus.SUCCESS
        except Exception:
            return SyncStatus.AUTH_EXPIRED

    def interactive_login(self, headed: bool = False) -> tuple[bool, str]:
        """
        Interactive CLI login supporting SMS OTP over SSH or headed desktop login.
        Saves the authenticated Playwright `storage_state` into the encrypted vault.
        """
        if self.vault is None:
            return False, "Vault not initialized"
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return False, "Playwright not installed (`uv sync --extra browser && uv run playwright install chromium`)"

        entry = self.vault.get_club(self.club_id) or {}
        creds = entry.get("credentials") or {}

        with sync_playwright() as p:
            if headed:
                # For interactive desktop login, launch a clean real browser without
                # extra_http_headers / UA mismatch so CORS and reCAPTCHA work natively.
                try:
                    browser = p.chromium.launch(headless=False, channel="chrome")
                except Exception:
                    browser = p.chromium.launch(headless=False)
                ctx_kwargs: dict[str, Any] = {
                    "locale": "he-IL",
                    "timezone_id": "Asia/Jerusalem",
                    "viewport": {"width": 1280, "height": 900},
                }
            else:
                browser = p.chromium.launch(headless=True, args=self._launch_args())
                ctx_kwargs = self._context_kwargs()
            try:
                context = browser.new_context(**ctx_kwargs)
                if not headed:
                    self._prepare_context(context)
                page = context.new_page()
                target_url = self.login_url or (self.catalog_urls[0] if self.catalog_urls else "")
                if not target_url:
                    return False, "Connector has no login_url configured"
                page.goto(target_url, wait_until="domcontentloaded")
                page.wait_for_timeout(1500)

                if headed and sys.stdin.isatty():
                    input(
                        f"Complete login (including SMS OTP if prompted) for {self.club_id} "
                        f"in the browser window, then press ENTER here to save session..."
                    )
                elif headed:
                    # No interactive stdin (e.g. run from an agent shell): wait until the
                    # browser leaves the login page, then save the session automatically.
                    print(f"Complete login for {self.club_id} in the browser window; waiting up to 5 minutes...", flush=True)
                    login_segs = ("/login", "/signin", "signin.aspx", "/auth")
                    deadline = time.monotonic() + 300
                    snapshot: dict[str, Any] | None = None
                    off_login_since: float | None = None
                    while time.monotonic() < deadline:
                        try:
                            pages = [pg for pg in context.pages if not pg.is_closed()]
                            if not pages:
                                break
                            pages[-1].wait_for_timeout(2000)
                            urls = [pg.url.lower() for pg in context.pages if not pg.is_closed()]
                            if urls and not any(seg in u for u in urls for seg in login_segs):
                                off_login_since = off_login_since or time.monotonic()
                                snapshot = context.storage_state()
                                if time.monotonic() - off_login_since >= 5:
                                    break  # logged in and settled
                            else:
                                off_login_since = None
                        except Exception:
                            break  # browser/context closed
                    if snapshot is not None:
                        self.vault.set_storage_state(self.club_id, snapshot)
                        return True, (
                            f"Saved {len(snapshot.get('cookies', []))} cookies and "
                            f"{len(snapshot.get('origins', []))} localStorage origins to encrypted vault."
                        )
                    return False, "Browser closed or timed out before login completed (never left the login page)."
                else:
                    # Headless SSH OTP flow
                    if self.login_selectors.get("username"):
                        u_val = creds.get("username") or creds.get("id_number") or creds.get("phone") or input(f"{self.club_id} username/ID/phone: ")
                        page.fill(self.login_selectors["username"], str(u_val))
                    if self.login_selectors.get("password"):
                        p_val = creds.get("password") or input(f"{self.club_id} password: ")
                        page.fill(self.login_selectors["password"], str(p_val))
                    if self.login_selectors.get("submit"):
                        page.click(self.login_selectors["submit"])
                    page.wait_for_timeout(2500)
                    if self.login_selectors.get("otp"):
                        otp = input(f"Enter SMS/Email OTP code for {self.club_id} (or leave blank if not needed): ").strip()
                        if otp:
                            page.fill(self.login_selectors["otp"], otp)
                            if self.login_selectors.get("otp_submit"):
                                page.click(self.login_selectors["otp_submit"])
                            else:
                                page.keyboard.press("Enter")
                            page.wait_for_timeout(3000)

                state = context.storage_state()
                cookies_count = len(state.get("cookies", []))
                origins_count = len(state.get("origins", []))
                if cookies_count == 0 and origins_count == 0:
                    return False, "No cookies or localStorage captured; login may not have completed."
                self.vault.set_storage_state(self.club_id, state)
                return True, f"Saved {cookies_count} cookies and {origins_count} localStorage origins to encrypted vault."
            finally:
                browser.close()
                gc.collect()

    def parse_dom(self, html_text: str, page_url: str) -> list[RawOffer]:
        """Generic high-recall DOM card parser over rendered Israeli club catalogs."""
        tree = LexborHTMLParser(html_text)
        offers: list[RawOffer] = []
        seen: set[str] = set()
        for card in tree.css(
            '[class*="benefit"], [class*="voucher"], [class*="coupon"], [class*="deal"], '
            '[class*="product"], [class*="offer"], [class*="card"], article'
        ):
            text = re.sub(r"\s+", " ", card.text(separator=" ", strip=True)).strip()
            if len(text) < 10 or len(text) > 750:
                continue
            if not any(kw in text for kw in ("₪", 'ש"ח', "%", "1+1", "הנחה", "הטבה", "שובר", "קופון", "מתנה")):
                continue
            heading = card.css_first("h1, h2, h3, h4, [class*='title'], [class*='name']")
            title = re.sub(r"\s+", " ", heading.text(strip=True)).strip() if heading else text[:110]
            if len(title) < 3:
                continue
            a = card.css_first("a[href]")
            href = a.attributes.get("href") if a else None
            if href and href.startswith("javascript:"):
                href = None
            ext_id = f"auth::{hashlib.sha1(f'{href or page_url}|{title}'.encode('utf-8', 'replace')).hexdigest()[:16]}"
            if ext_id in seen:
                continue
            seen.add(ext_id)
            merchant = re.split(r"\s[-–:|]\s", title, 1)[0].strip()
            offers.append(
                RawOffer(
                    club_id=self.club_id,
                    external_id=ext_id,
                    title=title[:220],
                    description=text[:500],
                    raw_merchant_name=merchant,
                    terms_raw=text[:700],
                    source_url=urljoin(page_url, href) if href else page_url,
                )
            )
        return offers

    def parse_intercepted_json(self, payload: Any, source_url: str) -> list[RawOffer]:
        """Recursively extract offer objects from intercepted club SPA JSON APIs."""
        offers: list[RawOffer] = []
        seen: set[str] = set()

        def walk(node: Any) -> None:
            if isinstance(node, list):
                for item in node:
                    walk(item)
            elif isinstance(node, dict):
                title = (
                    node.get("title")
                    or node.get("Title")
                    or node.get("benefitName")
                    or node.get("BenefitName")
                    or node.get("dealName")
                    or node.get("productName")
                    or node.get("name")
                    or node.get("Name")
                )
                price = (
                    node.get("clubPrice")
                    or node.get("memberPrice")
                    or node.get("salePrice")
                    or node.get("price")
                    or node.get("Price")
                )
                orig = (
                    node.get("originalPrice")
                    or node.get("regularPrice")
                    or node.get("marketPrice")
                    or node.get("OriginalPrice")
                )
                disc = node.get("discountPercent") or node.get("DiscountPercent") or node.get("discount")
                desc = node.get("description") or node.get("Description") or node.get("subTitle") or ""

                if isinstance(title, str) and len(title.strip()) >= 3 and (price is not None or disc is not None or any(k in f"{title} {desc}" for k in ("₪", "%", "הנחה", "הטבה", "שובר", "1+1"))):
                    t_clean = title.strip()
                    ext = str(
                        node.get("id")
                        or node.get("Id")
                        or node.get("benefitId")
                        or node.get("dealId")
                        or hashlib.sha1(t_clean.encode("utf-8", "replace")).hexdigest()[:16]
                    )
                    if ext not in seen:
                        seen.add(ext)
                        merchant = str(
                            node.get("supplierName")
                            or node.get("SupplierName")
                            or node.get("merchantName")
                            or node.get("brandName")
                            or re.split(r"\s[-–:|]\s", t_clean, 1)[0]
                        ).strip()
                        item_url = node.get("url") or node.get("link") or source_url
                        offers.append(
                            RawOffer(
                                club_id=self.club_id,
                                external_id=f"api::{ext}",
                                title=t_clean[:220],
                                description=str(desc)[:500],
                                raw_merchant_name=merchant[:120],
                                category=str(node.get("categoryName") or node.get("category") or "") or None,
                                original_price_nis=_num(orig),
                                club_price_nis=_num(price),
                                discount_percent=_num(disc),
                                terms_raw=f"{t_clean} {desc}"[:700],
                                source_url=urljoin(source_url, str(item_url)),
                            )
                        )
                for v in node.values():
                    if isinstance(v, (list, dict)):
                        walk(v)

        walk(payload)
        return offers


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(str(v).replace(",", "").replace("₪", "").replace("%", "").strip())
        return f if f > 0 else None
    except ValueError:
        return None
