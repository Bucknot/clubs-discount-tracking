from __future__ import annotations

import hashlib
import logging
import re
from urllib.parse import urljoin, urlparse

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import Channel, RawOffer, SyncStatus

logger = logging.getLogger(__name__)

BALIGAM_BASE = "https://www.baligam.co.il/"


class BaligamConnector(BaseConnector):
    """
    Tier 2 Public SSR connector for Baligam / Israeli Coupon Center (baligam.co.il).
    Captures public retail promo codes and seasonal sales across major Israeli online
    and omnichannel chains (Terminal X, Super-Pharm, HaMashbir, Olam HaKolnoa, etc.).
    """

    connector_id = "baligam"
    club_id = "baligam"
    tier = 2
    requires_auth = False

    def fetch(self, *, max_pages: int = 20, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                home = client.get(BALIGAM_BASE)
                home.raise_for_status()
                for o in self.parse_html(home.text):
                    if o.external_id not in seen:
                        seen.add(o.external_id)
                        offers.append(o)

                # Follow category / store listing links if present
                tree = LexborHTMLParser(home.text)
                cat_urls = list(
                    dict.fromkeys(
                        urljoin(BALIGAM_BASE, a.attributes["href"])
                        for a in tree.css('a[href*="/category/"], a[href*="/stores/"]')
                        if a.attributes.get("href")
                    )
                )
                for url in cat_urls[: max(0, max_pages - 1)]:
                    try:
                        r = client.get(url)
                        if r.status_code != 200:
                            continue
                        for o in self.parse_html(r.text):
                            if o.external_id not in seen:
                                seen.add(o.external_id)
                                offers.append(o)
                    except Exception as page_exc:
                        logger.debug("baligam page %s error: %s", url, page_exc)
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("baligam connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_html(html_text: str) -> list[RawOffer]:
        tree = LexborHTMLParser(html_text)
        results: list[RawOffer] = []
        seen: set[str] = set()

        for a in tree.css('a[href*="/coupons/"]'):
            href = (a.attributes.get("href") or "").strip()
            if not href:
                continue
            full_url = urljoin(BALIGAM_BASE, href)
            parts = [p for p in urlparse(full_url).path.split("/") if p]
            if len(parts) < 2 or parts[0] != "coupons":
                continue

            brand_slug = parts[1].replace("-", " ").strip()
            title = re.sub(r"\s+", " ", a.text(separator=" ", strip=True)).strip()
            if len(title) < 6:
                continue

            ext_id = parts[-1] if parts[-1].isdigit() else hashlib.sha1(full_url.encode("utf-8")).hexdigest()[:16]
            if ext_id in seen:
                continue
            seen.add(ext_id)

            # Extract Hebrew brand name from prefix before ':' if present, else use brand_slug
            merchant = brand_slug
            m_brand = re.search(r"(?:ב-|בסל של |ברשת )([^:,]{2,30})", title)
            if m_brand:
                merchant = m_brand.group(1).strip()

            results.append(
                RawOffer(
                    club_id="baligam",
                    external_id=ext_id,
                    title=title[:220],
                    description=title[:500],
                    raw_merchant_name=merchant[:120],
                    channel=Channel.ONLINE,
                    search_words=[brand_slug],
                    terms_raw=title[:700],
                    source_url=full_url,
                )
            )
        return results
