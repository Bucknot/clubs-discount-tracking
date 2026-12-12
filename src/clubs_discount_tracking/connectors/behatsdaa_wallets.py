"""Behatsdaa digital wallets ("ארנק רשתות"): real discount % and the real accepted-chains list.

Source: the member API behind https://www.behatsdaa.org.il/card/chargingCard (same logged-in session and
plain-HTTP shim as the catalog crawl; no bot-protection evasion):
  cards/GetCardGeneralInfo            -> wallets: walletID, walletName, discountRate, maxDepositForMonth, ...
  cards/GetWalletChain?walletId=<id>  -> chains grouped by tag, each with chainID / chainName / webSite / isWebOnline

Each wallet becomes an instrument (id behatsdaa_wallet_<walletID>) with discount_is_estimate=0 and each chain a link
whose source_url is the exact API URL it was read from. Wallets for paid special cards (isSpecialPaidWallet) are
skipped: eligibility cannot be confirmed from the member session.
"""
from __future__ import annotations

import logging
from typing import Any

from clubs_discount_tracking.connectors.behatsdaa_catalog import API_BASE, _call
from clubs_discount_tracking.models import RawInstrument, RawInstrumentMerchant

logger = logging.getLogger(__name__)

WALLET_PREFIX = "behatsdaa_wallet_"
INFO_URL = API_BASE + "cards/GetCardGeneralInfo"
CHAIN_URL = API_BASE + "cards/GetWalletChain?walletId={wid}"
PAGE_URL = "https://www.behatsdaa.org.il/card/chargingCard"


def _f(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("true", "1", "y", "yes")


def parse_wallets(general_info: dict[str, Any]) -> list[RawInstrument]:
    out: list[RawInstrument] = []
    for w in (general_info or {}).get("wallets") or []:
        wid = str(w.get("walletID") or "").strip()
        rate = _f(w.get("discountRate"))
        if not wid or rate is None or rate <= 0:
            continue
        if _truthy(w.get("isSpecialPaidWallet")):
            continue  # needs a paid special card (e.g. FIGHTER); eligibility unknown
        name = (w.get("walletName") or "").strip()
        cap = _f(w.get("maxDepositForMonth"))
        max_bal = _f(w.get("maxBalance"))
        desc = (w.get("walletDescription") or "").strip()
        terms = f"{desc}. Behatsdaa digital wallet: the {rate:g}% discount applies when loading the wallet"
        if cap:
            terms += f" (up to ₪{cap:g}/month"
            terms += f", balance up to ₪{max_bal:g})" if max_bal else ")"
        out.append(
            RawInstrument(
                instrument_id=f"{WALLET_PREFIX}{wid}",
                club_id="behatsdaa",
                name_he=name,
                name_en=f"Behatsdaa digital wallet {wid} ({rate:g}%)",
                discount_percent=rate,
                monthly_load_cap_nis=cap,
                channel="both",
                terms_summary=terms,
                source_url=INFO_URL,
                note=f"Read live from the Behatsdaa member API (walletID {wid}, discountRate {rate:g}); {PAGE_URL}",
            )
        )
    return out


def parse_chains(wallet_id: str, tags: list[dict[str, Any]] | None) -> list[RawInstrumentMerchant]:
    """Chains of one wallet, de-duplicated by chainID (a chain can appear under several tags)."""
    instrument_id = f"{WALLET_PREFIX}{wallet_id}"
    src = CHAIN_URL.format(wid=wallet_id)
    by_id: dict[str, dict[str, Any]] = {}
    for tag in tags or []:
        tag_name = (tag.get("tagName") or "").strip()
        for c in tag.get("walletChainData") or []:
            name = (c.get("chainName") or "").strip()
            if not name:
                continue
            key = str(c.get("chainID") or name)
            e = by_id.setdefault(key, {"name": name, "web": None, "online": False, "tags": []})
            site = (c.get("webSite") or "").strip()
            if site and site.lower() != "none" and not e["web"]:
                e["web"] = site
            e["online"] = e["online"] or _truthy(c.get("isWebOnline"))
            if tag_name and tag_name not in e["tags"]:
                e["tags"].append(tag_name)
    return [
        RawInstrumentMerchant(
            instrument_id=instrument_id,
            raw_merchant_name=e["name"],
            website_url=e["web"],
            category=(e["tags"][0] if e["tags"] else None),
            description=", ".join(e["tags"]),
            is_online=e["online"],
            source_url=src,
        )
        for e in by_id.values()
    ]


def fetch_behatsdaa_wallets(page) -> tuple[list[RawInstrument], dict[str, list[RawInstrumentMerchant]]]:
    """Read all wallets + their chain lists with the logged-in session. Returns ([], {}) if not readable."""
    (status, body), = _call(page, ["cards/GetCardGeneralInfo"])
    data = (body or {}).get("data") if isinstance(body, dict) else None
    if status != 200 or not isinstance(data, dict):
        logger.warning("behatsdaa wallets: GetCardGeneralInfo HTTP %s - not read", status)
        return [], {}
    instruments = parse_wallets(data)
    merchants: dict[str, list[RawInstrumentMerchant]] = {}
    kept: list[RawInstrument] = []
    for inst in instruments:
        wid = inst.instrument_id[len(WALLET_PREFIX):]
        (st, b), = _call(page, [f"cards/GetWalletChain?walletId={wid}"])
        tags = (b or {}).get("data") if isinstance(b, dict) else None
        if st != 200 or not isinstance(tags, list):
            logger.warning("behatsdaa wallet %s: chain list HTTP %s - wallet skipped this run", wid, st)
            continue
        links = parse_chains(wid, tags)
        if not links:
            continue
        kept.append(inst)
        merchants[inst.instrument_id] = links
        logger.info("behatsdaa wallet %s (%g%%): %d chains", wid, inst.discount_percent, len(links))
    return kept, merchants
