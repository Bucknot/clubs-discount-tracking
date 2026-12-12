from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import httpx

from clubs_discount_tracking.config import Settings
from clubs_discount_tracking.connectors.auth_base import ApiGate, BaseAuthenticatedConnector
from clubs_discount_tracking.connectors.behatsdaa_catalog import CatalogAuthError, crawl_catalog
from clubs_discount_tracking.models import RawOffer, SyncStatus


logger = logging.getLogger(__name__)


# ======================================================================
# User Priority Authenticated Connectors
# ======================================================================

class BehatsdaaAuthConnector(BaseAuthenticatedConnector):
    """Priority Club: Behatsdaa (IDF Reservists & Discharged Soldiers)."""

    connector_id = "behatsdaa_auth"
    club_id = "behatsdaa"
    login_url = "https://www.behatsdaa.org.il/"
    catalog_urls = ("https://www.behatsdaa.org.il/",)
    # Site is behind Imperva/Incapsula: use realistic fingerprint, warm-up and pacing.
    stealth = True
    warmup_url = "https://www.behatsdaa.org.il/"
    api_url_keywords = ("back.behatsdaa.org.il", "behatsdaa", "benefit", "voucher", "deal", "catalog", "product", "item", "search", "category")
    login_selectors = {
        "username": 'input[name*="id"], input[name*="user"], input[type="tel"], input[type="text"]',
        "password": 'input[type="password"]',
        "submit": 'button[type="submit"], input[type="submit"]',
        "otp": 'input[name*="otp"], input[name*="code"], input[autocomplete="one-time-code"]',
    }
    # Safety cap on API requests per run (the full catalog is roughly 14k requests).
    api_max_requests = 15000
    # Every known leaf category is re-read about once per this many nightly runs.
    api_refresh_days = 7
    # A complete full crawl is repeated after this many days to drop anything the tree walk missed.
    api_full_every_days = 30
    # Set by fetch_api_offers and read by fetch(): how the pipeline should treat this payload.
    api_partial = False
    api_scope = None

    def _state_path(self) -> Path:
        return Settings().resolved_db_path.parent / f"{self.club_id}_catalog_state.json"

    def _load_state(self) -> dict:
        try:
            return json.loads(self._state_path().read_text())
        except (OSError, ValueError):
            return self._seed_state_from_db()

    def _seed_state_from_db(self) -> dict:
        """First incremental run after an earlier crawl: treat leaves that already have offers as known."""
        leaves: dict[str, float] = {}
        try:
            conn = sqlite3.connect(Settings().resolved_db_path)
            try:
                for ext, seen in conn.execute(
                    "SELECT external_id, last_seen_at FROM offers WHERE club_id = ? AND is_active = 1 AND external_id LIKE 'api::%'",
                    (self.club_id,),
                ):
                    cid = ext.split("::")[2] if ext.count("::") >= 2 else ""
                    if cid.isdigit():
                        ts = datetime.fromisoformat(seen).timestamp() if seen else 0.0
                        leaves[cid] = max(leaves.get(cid, 0.0), ts)
            finally:
                conn.close()
        except (sqlite3.Error, ValueError):
            return {}
        return {"leaves": leaves}

    def _save_state(self, state: dict) -> None:
        path = self._state_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(path)

    def fetch_api_offers(self, page, *, max_pages: int) -> list[RawOffer] | None:
        state = self._load_state()
        known = {int(k): float(v) for k, v in (state.get("leaves") or {}).items()}
        last_full = float(state.get("last_full") or 0)
        full_due = last_full and time.time() - last_full > self.api_full_every_days * 86400
        # A full crawl that was cut short (request cap / time budget) must NOT restart from scratch every night:
        # continue incrementally (unread leaves count as never-fetched, so they are picked first) until one run completes.
        full = os.environ.get("CDT_BEHATSDAA_FULL") == "1" or not known or bool(full_due)
        refresh_days = self.api_refresh_days
        if known and not last_full and os.environ.get("CDT_BEHATSDAA_FULL") != "1":
            full = False  # catch-up: leaves never read are fetched first, the rest rotate (bounded by the time budget)
        report: dict = {}
        try:
            offers = crawl_catalog(
                page,
                self.club_id,
                max_requests=self.api_max_requests,
                known=None if full else known,
                refresh_days=refresh_days,
                report=report,
            )
        except CatalogAuthError as exc:
            raise ApiGate(SyncStatus.AUTH_EXPIRED, f"session not authenticated ({exc})") from exc

        complete = report["complete"]
        fetched: dict[int, float] = report["fetched"]
        leaves_seen: set[int] = report["leaves_seen"]
        retired = (set(known) - leaves_seen) if complete else set()
        logger.info(
            "[%s] %s crawl %s: %d leaves read, %d retired",
            self.club_id, "full" if full else "incremental", "complete" if complete else "INCOMPLETE", len(fetched), len(retired),
        )

        if full and complete:
            self.api_partial, self.api_scope = False, None
        else:
            in_scope = {str(c) for c in set(fetched) | retired}
            self.api_partial = True
            self.api_scope = lambda ext, ids=in_scope: (ext.split("::") + ["", "", ""])[2] in ids

        leaves = {c: ts for c, ts in known.items() if c not in retired}
        leaves.update(fetched)
        state["leaves"] = {str(c): ts for c, ts in leaves.items()}
        if complete and (full or not last_full):
            state["last_full"] = time.time()
        # Persist incremental state only after pipeline commits upsert_offers() to SQLite
        self._pending_state: dict | None = state
        return offers

    def fetch(self, *, max_pages: int = 15, timeout: float = 25.0):
        """Default: browser-free crawl over httpx with the stored member session.
        Set CDT_BROWSER_FETCH=1 to use the original Playwright path instead."""
        if os.environ.get("CDT_BROWSER_FETCH") == "1":
            return super().fetch(max_pages=max_pages, timeout=timeout)
        from clubs_discount_tracking.connectors.base import ConnectorPayload
        from clubs_discount_tracking.connectors.httpx_page import HttpxPage

        relogin = "Re-login: /workspace/mcp-servers/clubs-discount-tracking/login.sh behatsdaa request, then login.sh behatsdaa submit <code>"
        entry = self.vault.get_club(self.club_id) if self.vault is not None else None
        state = (entry or {}).get("storage_state")
        if not state or not state.get("cookies"):
            return ConnectorPayload(status=SyncStatus.AUTH_EXPIRED, error_message=f"No Behatsdaa session stored. {relogin}")
        page = HttpxPage(state)
        from clubs_discount_tracking.connectors.behatsdaa_wallets import WALLET_PREFIX

        wallet_instruments: list = []
        wallet_merchants: dict = {}
        try:
            page.warm_up()
            try:
                # Wallets (real discount % + real chain lists) first: tiny, and independent of the catalog crawl budget.
                from clubs_discount_tracking.connectors.behatsdaa_wallets import fetch_behatsdaa_wallets

                wallet_instruments, wallet_merchants = fetch_behatsdaa_wallets(page)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[%s] wallet read failed: %s", self.club_id, exc)
            try:
                offers = self.fetch_api_offers(page, max_pages=max_pages)
            except ApiGate as gate:
                return ConnectorPayload(status=gate.status, error_message=f"behatsdaa: {gate}. {relogin}")
            except Exception as exc:  # noqa: BLE001
                logger.error("behatsdaa httpx crawl failed: %s", exc)
                return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))
            refreshed = page.cookies_as_state(state)
            if refreshed.get("cookies"):
                self.vault.set_storage_state(self.club_id, refreshed)
        finally:
            page.close()
        return ConnectorPayload(
            offers=offers or [],
            partial=bool(getattr(self, "api_partial", False)),
            scope=getattr(self, "api_scope", None),
            instruments=wallet_instruments,
            instrument_merchants=wallet_merchants,
            instrument_family_prefix=WALLET_PREFIX if wallet_instruments else None,
        )

    def on_upsert_committed(self) -> None:
        pending = getattr(self, "_pending_state", None)
        if pending is not None:
            self._save_state(pending)
            self._pending_state = None


class HTZoneAuthConnector(BaseAuthenticatedConnector):
    """Priority Club: HTZone (HiTech Zone) member-authenticated catalog & Zone vouchers."""

    connector_id = "htzone_auth"
    club_id = "htzone"
    login_url = "https://www.htzone.co.il/login"
    catalog_urls = ("https://www.htzone.co.il/",)
    api_url_keywords = ("htzone", "benefit", "voucher", "deal", "catalog", "product", "item", "zone")

    def fetch_api_offers(self, page, *, max_pages: int) -> list[RawOffer] | None:
        from clubs_discount_tracking.connectors.htzone_catalog import (
            crawl_htzone_catalog,
            fetch_htzone_voucher_zones,
        )

        try:
            self.api_instrument_merchants = fetch_htzone_voucher_zones()
        except Exception as exc:
            logger.warning("[%s] voucher-zone directory fetch failed: %s", self.club_id, exc)
            self.api_instrument_merchants = {}

        offers = crawl_htzone_catalog(page, max_pages=max_pages)
        try:
            from clubs_discount_tracking.connectors.htzone_catalog import derive_htzone_instrument_discounts

            self.api_instruments = derive_htzone_instrument_discounts(offers or [])
        except Exception as exc:  # noqa: BLE001
            logger.warning("[%s] voucher discount derivation failed: %s", self.club_id, exc)
            self.api_instruments = []
        return offers

    def refresh_session(self, creds: dict) -> dict | None:
        """Email + password are enough to sign in over HTTP, so each sync starts from a fresh session."""
        if not (creds.get("username") and creds.get("password")) or self.vault is None:
            return None
        from clubs_discount_tracking.auth.htzone_login import HTZoneLogin, LoginError

        try:
            with HTZoneLogin(creds["username"], creds["password"]) as login:
                state = login.login()
        except (LoginError, httpx.HTTPError) as exc:
            logger.warning("[%s] API sign-in failed (%s); using the stored session", self.club_id, exc)
            return None
        self.vault.set_storage_state(self.club_id, state)
        return state
    login_selectors = {
        "username": 'input[type="email"], input[name*="email"], input[name*="phone"], input[type="tel"]',
        "password": 'input[type="password"]',
        "submit": 'button[type="submit"]',
        "otp": 'input[name*="otp"], input[name*="code"], input[autocomplete="one-time-code"]',
    }


class BituachYashirAuthConnector(BaseAuthenticatedConnector):
    """Priority Club: Bituach Yashir (Moadon Yashir — personal zone & monthly star perks)."""

    connector_id = "bituach_yashir_auth"
    club_id = "bituach_yashir"
    login_url = "https://www.555.co.il/pearl/apps/personalarea/"
    catalog_urls = (
        "https://www.555.co.il/pearl/apps/personalarea/",
        "https://www.555.co.il/about/555club.html",
    )
    api_url_keywords = ("555", "yashir", "club", "benefit", "perk", "star", "voucher", "moadon")
    login_selectors = {
        "username": 'input[name*="id"], input[name*="tz"], input[type="tel"], input[type="text"]',
        "submit": 'button[type="submit"]',
        "otp": 'input[name*="otp"], input[name*="code"], input[autocomplete="one-time-code"]',
    }


class MamiAuthConnector(BaseAuthenticatedConnector):
    """Priority Club: Mami Club (Hi Mami — Mami Plus & Mami Store member vouchers)."""

    connector_id = "mami_auth"
    club_id = "mami"
    login_url = "https://www.hi-mami.com/login"
    catalog_urls = (
        "https://www.hi-mami.com/",
        "https://www.hi-mami.com/brands",
        "https://www.hi-mami.com/store",
    )
    api_url_keywords = ("mami", "brand", "coupon", "deal", "benefit", "offer", "store", "voucher")
    login_selectors = {
        "username": 'input[type="tel"], input[type="email"], input[name*="phone"], input[name*="email"]',
        "password": 'input[type="password"]',
        "submit": 'button[type="submit"]',
        "otp": 'input[name*="otp"], input[name*="code"], input[autocomplete="one-time-code"]',
    }


# ======================================================================
# Additional Major Closed Israeli Consumer Clubs (Pluggable)
# ======================================================================

class BeyahadAuthConnector(BaseAuthenticatedConnector):
    """Histadrut — Beyahad Bishvilcha (hist.org.il)."""

    connector_id = "beyahad_auth"
    club_id = "beyahad"
    login_url = "https://www.hist.org.il/"
    catalog_urls = ("https://www.hist.org.il/",)
    api_url_keywords = ("hist", "benefit", "voucher", "deal", "catalog", "product")


class HvrAuthConnector(BaseAuthenticatedConnector):
    """Hever logged-in rotating leisure/shows/hotels catalog (extends hvr_public)."""

    connector_id = "hvr_auth"
    club_id = "hvr"
    login_url = "https://www.hvr.co.il/signin.aspx"
    catalog_urls = ("https://www.hvr.co.il/",)
    api_url_keywords = ("hvr", "benefit", "voucher", "show", "deal", "catalog")


class AshmoretAuthConnector(BaseAuthenticatedConnector):
    """Teachers Union — Ashmoret (ashmoret-itu.co.il)."""

    connector_id = "ashmoret_auth"
    club_id = "ashmoret"
    login_url = "https://www.ashmoret-itu.co.il/"
    catalog_urls = ("https://www.ashmoret-itu.co.il/",)
    api_url_keywords = ("ashmoret", "benefit", "voucher", "deal", "product")


class KranotAuthConnector(BaseAuthenticatedConnector):
    """Police & IPS — Kranot HaShoter (kranot.org.il)."""

    connector_id = "kranot_auth"
    club_id = "kranot"
    login_url = "https://www.kranot.org.il/signin.aspx"
    catalog_urls = ("https://www.kranot.org.il/",)
    api_url_keywords = ("kranot", "benefit", "voucher", "deal", "product")


class ExtraMembersAuthConnector(BaseAuthenticatedConnector):
    """Israel Bar Association & Accountants — Extra Members."""

    connector_id = "extramembers_auth"
    club_id = "extramembers"
    login_url = "https://www.extramembers.co.il/"
    catalog_urls = ("https://www.extramembers.co.il/",)
    api_url_keywords = ("extra", "benefit", "voucher", "deal", "product")


# ======================================================================
# Israeli Banks, Amex, Student, Union & Insurance Authenticated Adapters
# ======================================================================

class PoalimWonderAuthConnector(BaseAuthenticatedConnector):
    """Bank Hapoalim — Poalim Wonder."""

    connector_id = "poalim_wonder_auth"
    club_id = "poalim_wonder"
    login_url = "https://www.bankhapoalim.co.il/he/poalim-wonder"
    catalog_urls = ("https://www.bankhapoalim.co.il/he/poalim-wonder",)
    api_url_keywords = ("wonder", "benefit", "voucher", "deal", "poalim", "catalog")


class FibiBeyondAuthConnector(BaseAuthenticatedConnector):
    """First International Bank (FIBI) — Beyond."""

    connector_id = "fibi_beyond_auth"
    club_id = "fibi_beyond"
    login_url = "https://www.fibi.co.il/"
    catalog_urls = ("https://www.fibi.co.il/",)
    api_url_keywords = ("fibi", "beyond", "benefit", "swish", "voucher", "deal")


class AmexAuthConnector(BaseAuthenticatedConnector):
    """American Express Israel — Membership Rewards."""

    connector_id = "amex_auth"
    club_id = "amex"
    login_url = "https://rewards.americanexpress.co.il/"
    catalog_urls = ("https://rewards.americanexpress.co.il/",)
    api_url_keywords = ("amex", "reward", "benefit", "voucher", "deal", "catalog")


class IStudentAuthConnector(BaseAuthenticatedConnector):
    """iStudent — Israel's largest student discounts club."""

    connector_id = "istudent_auth"
    club_id = "istudent"
    login_url = "https://www.istudent.co.il/"
    catalog_urls = ("https://www.istudent.co.il/",)
    api_url_keywords = ("istudent", "benefit", "coupon", "deal", "voucher", "offer")


class YachadAuthConnector(BaseAuthenticatedConnector):
    """Moadon Yachad — IMA Doctors & Institutional Staff."""

    connector_id = "yachad_auth"
    club_id = "yachad"
    login_url = "https://www.ima.org.il/"
    catalog_urls = ("https://www.ima.org.il/",)
    api_url_keywords = ("yachad", "ima", "benefit", "voucher", "deal")


class TmuraAuthConnector(BaseAuthenticatedConnector):
    """Tmura — Secondary School Teachers (Irgun HaMorim)."""

    connector_id = "tmura_auth"
    club_id = "tmura"
    login_url = "https://www.tmura.co.il/"
    catalog_urls = ("https://www.tmura.co.il/",)
    api_url_keywords = ("tmura", "benefit", "voucher", "deal", "product")


class MenoraPlusAuthConnector(BaseAuthenticatedConnector):
    """Menora Plus / iGift — Menora Mivtachim Customer Club."""

    connector_id = "menora_plus_auth"
    club_id = "menora_plus"
    login_url = "https://www.menoramivt.co.il/"
    catalog_urls = ("https://www.menoramivt.co.il/",)
    api_url_keywords = ("menora", "igift", "benefit", "voucher", "deal")
