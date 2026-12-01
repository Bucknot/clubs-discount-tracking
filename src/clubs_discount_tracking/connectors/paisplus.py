"""Tier 1 public JSON API connector for PaisPlus (Mifal HaPayis — paisplus.co.il).

Runs on the same public `window.__PRELOADED_STATE__` + `POST /category/{cid}` JSON platform
as Leumi Bonus, Zman Harel, and Tov+ (zero login required).
"""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.connectors.leumi_goodys import LeumiGoodysConnector, _flatten_categories
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)

PAISPLUS_BASE = "https://paisplus.co.il"
_PRELOADED_RE = re.compile(r"window\.__PRELOADED_STATE__\s*=\s*(\{.*?\});?\s*</script>", re.S)
_CSRF_RE = re.compile(r'csrf-token"\s+content="([^"]+)"')


class PaisPlusConnector(BaseConnector):
    """Tier 1 Public JSON API connector for PaisPlus (Mifal HaPayis)."""

    connector_id = "paisplus"
    club_id = "paisplus"
    tier = 1
    requires_auth = False

    def fetch(self, *, max_pages: int = 10, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen_ids: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                home = client.get(PAISPLUS_BASE + "/")
                home.raise_for_status()
                html_text = home.text

                m_state = _PRELOADED_RE.search(html_text)
                if not m_state:
                    return ConnectorPayload(
                        status=SyncStatus.ERROR,
                        error_message="paisplus.co.il missing window.__PRELOADED_STATE__",
                    )
                state = json.loads(m_state.group(1))
                categories = _flatten_categories((state.get("config") or {}).get("categories"))

                m_csrf = _CSRF_RE.search(html_text)
                post_headers = {
                    "Accept": "application/json, text/plain, */*",
                    "X-Requested-With": "XMLHttpRequest",
                }
                if m_csrf:
                    post_headers["X-CSRF-TOKEN"] = m_csrf.group(1)

                for cid, cat_name in categories:
                    for page_num in range(1, max_pages + 1):
                        resp = client.post(
                            f"{PAISPLUS_BASE}/category/{cid}",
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
                        eff_cat = str(data.get("category_name") or cat_name or "").strip() or None
                        for prod in products:
                            offer = LeumiGoodysConnector.parse_product(
                                prod,
                                category=eff_cat,
                                club_id="paisplus",
                                base_url=PAISPLUS_BASE,
                            )
                            if offer and offer.external_id not in seen_ids:
                                seen_ids.add(offer.external_id)
                                offers.append(offer)
                        if data.get("has_more") != "Y":
                            break

            logger.info("[paisplus] fetched %d unique public offers across %d categories", len(offers), len(categories))
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("paisplus connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_category_html(html_text: str, page_url: str) -> list[RawOffer]:
        """Legacy SSR HTML fallback kept for unit tests."""
        tree = LexborHTMLParser(html_text)
        cat_node = tree.css_first("h1")
        category = cat_node.text(strip=True) if cat_node else ""
        results: list[RawOffer] = []
        seen: set[str] = set()

        for link in tree.css('a[href^="/product/"]'):
            href = (link.attributes.get("href") or "").strip()
            m = re.search(r"/product/(\d+)", href)
            if not m:
                continue
            pid = m.group(1)
            if pid in seen:
                continue
            heading = link.css_first("h2, h3, h4, .title, .name") or link
            title = re.sub(r"\s+", " ", heading.text(strip=True)).strip()
            if not title or len(title) < 3 or title == 'הטבות חו"ל':
                continue
            full_card_text = re.sub(r"\s+", " ", link.text(separator=" ", strip=True)).strip()
            desc = full_card_text.replace(title, "", 1).strip()[:500]
            seen.add(pid)
            results.append(
                RawOffer(
                    club_id="paisplus",
                    external_id=pid,
                    title=title[:220],
                    description=desc,
                    raw_merchant_name=re.split(r"\s[-–:|]\s", title, 1)[0].strip()[:120],
                    category=category or None,
                    terms_raw=full_card_text[:700],
                    source_url=urljoin(PAISPLUS_BASE, href),
                )
            )
        return results
