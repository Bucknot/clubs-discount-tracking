"""Tier 2 public SSR connector for PowerCard (powercard.co.il).

Crawls the paginated public catalog at `/product-category/כל-ההטבות/` (~78 live offers).
"""
from __future__ import annotations

import html
import logging
import re
from urllib.parse import unquote

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)

POWERCARD_ALL_URL = "https://www.powercard.co.il/product-category/%d7%9b%d7%9c-%d7%94%d7%94%d7%98%d7%91%d7%95%d7%aa/"
_NOISE_PREFIX_RE = re.compile(r"^בלעדי\s+ללקוחות\s+המועדון\s*")


def _clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    return re.sub(r"\s+", " ", html.unescape(raw)).strip()


class PowerCardConnector(BaseConnector):
    """Tier 2 Public SSR connector for PowerCard credit card club."""

    connector_id = "powercard"
    club_id = "powercard"
    tier = 2
    requires_auth = False

    def fetch(self, *, max_pages: int = 12, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen_ids: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                for page_num in range(1, max_pages + 1):
                    url = POWERCARD_ALL_URL if page_num == 1 else f"{POWERCARD_ALL_URL}page/{page_num}/"
                    resp = client.get(url)
                    if resp.status_code == 404:
                        break
                    resp.raise_for_status()
                    page_offers = self.parse_page_html(resp.text)
                    added_here = 0
                    for o in page_offers:
                        if o.external_id not in seen_ids:
                            seen_ids.add(o.external_id)
                            offers.append(o)
                            added_here += 1
                    if added_here == 0 or f"/page/{page_num + 1}/" not in resp.text:
                        break
            logger.info("[powercard] fetched %d public offers", len(offers))
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("powercard connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_page_html(html_text: str) -> list[RawOffer]:
        tree = LexborHTMLParser(html_text)
        offers: list[RawOffer] = []
        seen: set[str] = set()

        for item in tree.css(".e-loop-item, .jet-woo-products__item, li.product"):
            link = item.css_first('a[href*="/product/"]')
            if link is None:
                continue
            href = (link.attributes.get("href") or "").strip()
            parts = [p for p in unquote(href.split("?")[0]).split("/") if p]
            if not parts:
                continue
            slug = parts[-1]
            if slug in seen:
                continue

            # Extract distinct text segments inside the Elementor card
            raw_parts = [
                _clean_text(seg)
                for seg in item.text(separator="\n", strip=True).splitlines()
                if _clean_text(seg)
            ]
            # Deduplicate consecutive identical lines
            deduped: list[str] = []
            for p in raw_parts:
                if not deduped or deduped[-1] != p:
                    deduped.append(p)
            if not deduped:
                continue

            name = deduped[0]
            sub = " ".join(deduped[1:]) if len(deduped) > 1 else ""
            sub_clean = _NOISE_PREFIX_RE.sub("", sub).strip()
            title = f"{name} - {sub_clean}" if sub_clean else name
            merchant = re.split(r"\s[-–:|]\s", name, maxsplit=1)[0].strip()

            img = item.css_first("img")
            image_url = img.attributes.get("src") if img else None

            seen.add(slug)
            offers.append(
                RawOffer(
                    club_id="powercard",
                    external_id=slug[:120],
                    title=title[:220],
                    description=(sub or name)[:500],
                    raw_merchant_name=merchant[:120],
                    terms_raw=sub[:700],
                    source_url=href,
                    image_url=image_url,
                )
            )
        return offers
