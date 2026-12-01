"""Tier 1 public JSON connector for Zman Harel (hareltime.co.il).

Zman Harel runs on the same public JSON category API as Leumi Bonus (`POST /category/{id}`),
with its category IDs listed openly in `https://hareltime.co.il/sitemap.xml`.
"""
from __future__ import annotations

import logging
import re

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.connectors.leumi_goodys import LeumiGoodysConnector
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)

HAREL_TIME_BASE = "https://hareltime.co.il"
_CSRF_RE = re.compile(r'csrf-token"\s+content="([^"]+)"')
_SITEMAP_CAT_RE = re.compile(r"<loc>https?://(?:www\.)?hareltime\.co\.il/category/(\d+)([^<]*)</loc>")


class HarelTimeConnector(BaseConnector):
    """Tier 1 Public JSON API connector for Zman Harel (Harel Insurance Club)."""

    connector_id = "harel_time"
    club_id = "harel_time"
    tier = 1
    requires_auth = False

    def fetch(self, *, max_pages: int = 10, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen_ids: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                home = client.get(HAREL_TIME_BASE + "/")
                home.raise_for_status()
                m_csrf = _CSRF_RE.search(home.text)

                sm = client.get(HAREL_TIME_BASE + "/sitemap.xml")
                sm.raise_for_status()
                cat_ids = self.parse_sitemap_categories(sm.text)

                post_headers = {
                    "Accept": "application/json, text/plain, */*",
                    "X-Requested-With": "XMLHttpRequest",
                }
                if m_csrf:
                    post_headers["X-CSRF-TOKEN"] = m_csrf.group(1)

                for cid in cat_ids:
                    for page_num in range(1, max_pages + 1):
                        resp = client.post(
                            f"{HAREL_TIME_BASE}/category/{cid}",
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
                        cat_name = str(data.get("category_name") or "").strip() or None
                        for prod in products:
                            offer = LeumiGoodysConnector.parse_product(
                                prod,
                                category=cat_name,
                                club_id="harel_time",
                                base_url=HAREL_TIME_BASE,
                            )
                            if offer and offer.external_id not in seen_ids:
                                seen_ids.add(offer.external_id)
                                offers.append(offer)
                        if data.get("has_more") != "Y":
                            break

            logger.info("[harel_time] fetched %d unique public offers across %d categories", len(offers), len(cat_ids))
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("harel_time connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_sitemap_categories(xml_text: str) -> list[int]:
        seen: set[int] = set()
        out: list[int] = []
        for m in _SITEMAP_CAT_RE.finditer(xml_text):
            cid = int(m.group(1))
            if cid not in seen:
                seen.add(cid)
                out.append(cid)
        return out
