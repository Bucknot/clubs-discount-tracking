"""Tier 1 public JSON connector for Bank Leumi — Leumi Bonus (formerly Leumi Goodys).

Bank Leumi exposes its full ~1,900-offer catalog publicly at https://bonus.leumi.co.il
via SSR `window.__PRELOADED_STATE__` (category tree + standing brand discounts) and
paginated JSON `POST /category/{category_id}` (`{"page": N}`) — no login required.
"""
from __future__ import annotations

import html
import json
import logging
import re
from typing import Any

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import BenefitType, Channel, RawOffer, SyncStatus

logger = logging.getLogger(__name__)

LEUMI_BONUS_BASE = "https://bonus.leumi.co.il"
_PRELOADED_RE = re.compile(r"window\.__PRELOADED_STATE__\s*=\s*(\{.*?\});?\s*</script>", re.S)
_CSRF_RE = re.compile(r'csrf-token"\s+content="([^"]+)"')
_PCT_RE = re.compile(r"(\d{1,2}(?:\.\d+)?)\s*%\s*הנחה")
_GENERIC_PREFIX_RE = re.compile(
    r"^(?:תו\s*קני[הי]ה|שובר|ארוחת|כרטיס|מבצע|הטבה|הנחה|\d+\s*(?:₪|ש\"ח|%))",
    re.I,
)
_BRAND_IN_TITLE_RE = re.compile(r"(?:בסניפי\s+רשת|ברשת\s+חנויות|ברשת|לרשת|מבית)\s+([^\-–|,₪]{2,40})")
_CORP_NOISE_RE = re.compile(r'\s*(?:בע"מ|ע\.מ\.|ח\.פ\.|\([^)]*\))\s*')


def _clean_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = LexborHTMLParser(raw).text(separator=" ", strip=True)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _to_float(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        v = float(raw)
        return v if v >= 0 else None
    except (TypeError, ValueError):
        return None


def _extract_merchant(title: str, provider_name: str | None) -> str:
    head = re.split(r"\s[-–:|]\s", title, maxsplit=1)[0].strip()
    if head and len(head) >= 2 and not _GENERIC_PREFIX_RE.match(head):
        # Strip leading "רשת "
        head = re.sub(r"^רשת\s+", "", head).strip()
        if len(head) <= 45:
            return head
    m_brand = _BRAND_IN_TITLE_RE.search(title)
    if m_brand:
        return m_brand.group(1).strip()[:80]
    if provider_name:
        cleaned = _CORP_NOISE_RE.sub(" ", provider_name)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" -–|,")
        if cleaned:
            return cleaned[:80]
    return head[:80] or title[:80]


def _flatten_categories(cats: list[dict] | None) -> list[tuple[int, str]]:
    seen: set[int] = set()
    out: list[tuple[int, str]] = []

    def _walk(nodes: list[dict] | None) -> None:
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            if node.get("require_login") == "Y":
                continue
            cid = node.get("category_id")
            name = str(node.get("name") or "").strip()
            if cid is not None:
                try:
                    cid_int = int(cid)
                    if cid_int not in seen:
                        seen.add(cid_int)
                        out.append((cid_int, name))
                except (TypeError, ValueError):
                    pass
            _walk(node.get("categories"))

    _walk(cats)
    return out


class LeumiGoodysConnector(BaseConnector):
    """Tier 1 Public JSON API connector for Bank Leumi — Leumi Bonus (formerly Leumi Goodys)."""

    connector_id = "leumi_goodys"
    club_id = "leumi_goodys"
    tier = 1
    requires_auth = False

    def fetch(self, *, max_pages: int = 20, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen_ids: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                home = client.get(LEUMI_BONUS_BASE + "/")
                home.raise_for_status()
                html_text = home.text

                m_state = _PRELOADED_RE.search(html_text)
                if not m_state:
                    return ConnectorPayload(
                        status=SyncStatus.ERROR,
                        error_message="bonus.leumi.co.il missing window.__PRELOADED_STATE__",
                    )
                state = json.loads(m_state.group(1))
                config = state.get("config") or {}

                # Standing brand discount tiles from homepage config
                for item in config.get("products_discount") or []:
                    offer = self.parse_discount_item(item)
                    if offer and offer.external_id not in seen_ids:
                        seen_ids.add(offer.external_id)
                        offers.append(offer)

                m_csrf = _CSRF_RE.search(html_text)
                post_headers = {
                    "Accept": "application/json, text/plain, */*",
                    "X-Requested-With": "XMLHttpRequest",
                }
                if m_csrf:
                    post_headers["X-CSRF-TOKEN"] = m_csrf.group(1)

                categories = _flatten_categories(config.get("categories"))
                for cid, cat_name in categories:
                    for page_num in range(1, max_pages + 1):
                        resp = client.post(
                            f"{LEUMI_BONUS_BASE}/category/{cid}",
                            json={"page": page_num},
                            headers=post_headers,
                        )
                        if resp.status_code >= 400:
                            break
                        try:
                            data = resp.json()
                        except ValueError:
                            break
                        if not isinstance(data, dict) or data.get("status_code") != 0:
                            break
                        products = data.get("products") or data.get("items") or []
                        if not products:
                            break
                        effective_cat = str(data.get("category_name") or cat_name or "").strip() or None
                        for prod in products:
                            offer = self.parse_product(prod, category=effective_cat)
                            if offer and offer.external_id not in seen_ids:
                                seen_ids.add(offer.external_id)
                                offers.append(offer)
                        if data.get("has_more") != "Y":
                            break

            logger.info("[leumi_goodys] fetched %d unique public offers across %d categories", len(offers), len(categories))
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("leumi_goodys connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_product(
        prod: dict[str, Any],
        *,
        category: str | None = None,
        club_id: str = "leumi_goodys",
        base_url: str = LEUMI_BONUS_BASE,
    ) -> RawOffer | None:
        if not isinstance(prod, dict):
            return None
        if prod.get("out_of_stock") == "Y":
            return None
        pid = prod.get("product_id")
        name = _clean_html(str(prod.get("name") or ""))
        if not pid or not name:
            return None

        short_desc = _clean_html(prod.get("short_description"))
        provider = str(prod.get("provider_name") or "").strip() or None
        ptype_name = str(prod.get("product_type_name") or "")
        cat = str(prod.get("category_name") or category or "").strip() or None
        is_giveaway = prod.get("is_giveaway") == "Y"

        club_price = _to_float(prod.get("club_price"))
        discounted_price = _to_float(prod.get("discounted_price"))
        market_price = _to_float(prod.get("market_price"))
        elig = prod.get("eligibilities_use")

        # Choose member price: club_price (with Bonus eligibility) if positive or giveaway, else discounted_price
        price = club_price if (club_price is not None and (club_price > 0 or is_giveaway)) else discounted_price
        if price is not None and price == 0 and not is_giveaway:
            price = None

        orig_price = market_price if (market_price is not None and price is not None and market_price > price) else None
        disc_amt: float | None = None
        disc_pct: float | None = None
        if orig_price is not None and price is not None and orig_price > price:
            disc_amt = round(orig_price - price, 2)
            disc_pct = round((disc_amt / orig_price) * 100.0, 1)
        else:
            m_pct = _PCT_RE.search(f"{name} {short_desc}")
            if m_pct:
                disc_pct = _to_float(m_pct.group(1))

        low = f"{name} {short_desc} {ptype_name}"
        if is_giveaway:
            btype = BenefitType.FREE_PERK
        elif "תו כספי" in ptype_name or "תו קני" in low or "שובר" in low or "gift card" in low.lower():
            btype = BenefitType.VOUCHER
        elif price is not None:
            btype = BenefitType.FIXED_PRICE
        elif disc_pct is not None:
            btype = BenefitType.PERCENT_DISCOUNT
        else:
            btype = BenefitType.VOUCHER

        dbl = True if "כולל כפל מבצעים" in low else (False if "ללא כפל מבצעים" in low else None)
        if "באתר הסחר" in low or "אונליין בלבד" in low or "באתר בלבד" in low:
            channel = Channel.ONLINE
        elif "בסניפי הרשת בלבד" in low or "בסניפים בלבד" in low:
            channel = Channel.IN_STORE
        else:
            channel = Channel.BOTH

        terms_parts = [p for p in (short_desc,) if p]
        if elig and int(elig) > 0 and club_price is not None:
            note = f"במימוש {int(elig)} בונוסים"
            if discounted_price is not None and discounted_price > club_price:
                note += f" (או {discounted_price:g} ₪ ללא בונוס)"
            terms_parts.append(note)
        terms_raw = " | ".join(terms_parts)[:700]

        merchant = _extract_merchant(name, provider)
        return RawOffer(
            club_id=club_id,
            external_id=str(pid),
            title=name[:220],
            description=(short_desc or terms_raw)[:500],
            raw_merchant_name=merchant[:120],
            category=cat[:80] if cat else None,
            benefit_type=btype,
            original_price_nis=orig_price,
            club_price_nis=price,
            discount_percent=disc_pct,
            discount_amount_nis=disc_amt,
            double_discount_allowed=dbl,
            channel=channel,
            terms_raw=terms_raw,
            source_url=f"{base_url}/product/{pid}",
        )

    @staticmethod
    def parse_discount_item(item: dict[str, Any]) -> RawOffer | None:
        if not isinstance(item, dict):
            return None
        pid = item.get("PRODUCT_ID")
        name = _clean_html(str(item.get("PRODUCT_NAME") or ""))
        if not pid or not name:
            return None
        short_desc = _clean_html(item.get("SHORT_DESCRIPTION"))
        m_pct = _PCT_RE.search(f"{name} {short_desc}")
        disc_pct = _to_float(m_pct.group(1)) if m_pct else None
        merchant = _extract_merchant(name, None)
        return RawOffer(
            club_id="leumi_goodys",
            external_id=str(pid),
            title=name[:220],
            description=short_desc[:500],
            raw_merchant_name=merchant[:120],
            category="הנחות במעמד חיוב",
            benefit_type=BenefitType.PERCENT_DISCOUNT if disc_pct is not None else BenefitType.VOUCHER,
            discount_percent=disc_pct,
            terms_raw=short_desc[:700],
            source_url=f"{LEUMI_BONUS_BASE}/product/{pid}",
        )
