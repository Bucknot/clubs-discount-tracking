"""Tier 1/2 public JSON-state connector for Shelach / Yours (yours.co.il — Municipal Employees).

Extracts the full category tree from `window.__PRELOADED_STATE__.config.categories`
(83 public categories, zero login required) and parses `config.category.products`
directly from each `/category/{cid}` page's embedded JSON state.
"""
from __future__ import annotations

import json
import logging
import re

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.connectors.leumi_goodys import LeumiGoodysConnector, _flatten_categories
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)

YOURS_BASE = "https://www.yours.co.il"
_PRELOADED_RE = re.compile(r"window\.__PRELOADED_STATE__\s*=\s*(\{.*?\});?\s*</script>", re.S)


class YoursConnector(BaseConnector):
    """Public embedded-JSON connector for Shelach / Yours (Municipal Employees Club)."""

    connector_id = "yours"
    club_id = "yours"
    tier = 1
    requires_auth = False

    def fetch(self, *, max_pages: int = 100, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen_ids: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                home = client.get(YOURS_BASE + "/")
                home.raise_for_status()
                m_state = _PRELOADED_RE.search(home.text)
                if not m_state:
                    return ConnectorPayload(offers=self.parse_page_html(home.text))

                state = json.loads(m_state.group(1))
                categories = _flatten_categories((state.get("config") or {}).get("categories"))
                cat_cap = max(max_pages, 100) if max_pages > 5 else max_pages

                for cid, cat_name in categories[:cat_cap]:
                    try:
                        resp = client.get(f"{YOURS_BASE}/category/{cid}")
                        if resp.status_code != 200:
                            continue
                        for offer in self.parse_category_state(resp.text, fallback_category=cat_name):
                            if offer.external_id not in seen_ids:
                                seen_ids.add(offer.external_id)
                                offers.append(offer)
                    except Exception as page_exc:
                        logger.debug("yours category %s error: %s", cid, page_exc)

            logger.info("[yours] fetched %d unique public offers across %d categories", len(offers), min(len(categories), max_pages))
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("yours connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_category_state(html_text: str, *, fallback_category: str | None = None) -> list[RawOffer]:
        m_state = _PRELOADED_RE.search(html_text)
        if not m_state:
            return YoursConnector.parse_page_html(html_text)
        try:
            state = json.loads(m_state.group(1))
        except ValueError:
            return []
        cfg = state.get("config") or {}
        cat_obj = cfg.get("category") or {}
        cat_name = str(cat_obj.get("category_name") or fallback_category or "").strip() or None

        offers: list[RawOffer] = []
        seen: set[str] = set()
        for prod in cat_obj.get("products") or cat_obj.get("items") or []:
            o = LeumiGoodysConnector.parse_product(
                prod,
                category=cat_name,
                club_id="yours",
                base_url=YOURS_BASE,
            )
            if o and o.external_id not in seen:
                seen.add(o.external_id)
                offers.append(o)

        for sub in cfg.get("sub_categories") or []:
            if not isinstance(sub, dict):
                continue
            sub_cat = str(sub.get("category_name") or sub.get("name") or cat_name or "").strip() or None
            for prod in sub.get("products") or sub.get("items") or []:
                o = LeumiGoodysConnector.parse_product(
                    prod,
                    category=sub_cat,
                    club_id="yours",
                    base_url=YOURS_BASE,
                )
                if o and o.external_id not in seen:
                    seen.add(o.external_id)
                    offers.append(o)
        return offers

    @staticmethod
    def parse_page_html(html_text: str) -> list[RawOffer]:
        """Fallback HTML parser kept for backwards compatibility and unit tests."""
        tree = LexborHTMLParser(html_text)
        cat_node = tree.css_first("h1")
        category = cat_node.text(strip=True) if cat_node else ""
        results: list[RawOffer] = []
        seen: set[str] = set()

        for link in tree.css('a[href*="/product/"]'):
            href = (link.attributes.get("href") or "").strip()
            m = re.search(r"/product/(\d+)", href)
            if not m:
                continue
            pid = m.group(1)
            if pid in seen:
                continue
            heading = link.css_first("h2, h3, h4, .title, .name") or link
            title = re.sub(r"\s+", " ", heading.text(strip=True)).strip()
            if not title or len(title) < 3:
                continue
            seen.add(pid)
            results.append(
                RawOffer(
                    club_id="yours",
                    external_id=pid,
                    title=title[:220],
                    description=title[:500],
                    raw_merchant_name=re.split(r"\s[-–:|]\s", title, 1)[0].strip()[:120],
                    category=category or None,
                    terms_raw=title[:700],
                    source_url=f"{YOURS_BASE}/product/{pid}",
                )
            )
        return results
