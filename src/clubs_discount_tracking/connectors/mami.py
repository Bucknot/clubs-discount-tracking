from __future__ import annotations

import hashlib
import logging
import re
from urllib.parse import urlparse

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import BenefitType, RawOffer, SyncStatus

logger = logging.getLogger(__name__)

MAMI_BASE = "https://www.hi-mami.com"
MAMI_SITEMAP = f"{MAMI_BASE}/sitemap.xml"


class MamiPublicConnector(BaseConnector):
    """
    Priority Club — Mami Club (hi-mami.com) public catalog connector.
    Discovers all brand pages via sitemap.xml (/brands/<slug>) and extracts brand
    coupon / discount metadata. Can be enriched further with Mami Plus member deals
    via `auth_mami`.
    """

    connector_id = "mami_public"
    club_id = "mami"
    tier = 2
    requires_auth = False

    def fetch(self, *, max_pages: int = 80, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        try:
            with self.make_http_client(timeout=timeout) as client:
                sm = client.get(MAMI_SITEMAP)
                sm.raise_for_status()
                brand_urls = [
                    u for u in re.findall(r"<loc>(.*?)</loc>", sm.text)
                    if "/brands/" in u
                ]
                for url in brand_urls[:max_pages]:
                    try:
                        resp = client.get(url)
                        if resp.status_code != 200:
                            continue
                        offers.extend(self.parse_brand_html(resp.text, url))
                    except Exception as page_exc:
                        logger.debug("mami brand page %s error: %s", url, page_exc)
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("mami_public connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_brand_html(html_text: str, page_url: str) -> list[RawOffer]:
        tree = LexborHTMLParser(html_text)
        slug = urlparse(page_url).path.rstrip("/").split("/")[-1]
        if not slug:
            return []

        h1 = tree.css_first("h1")
        brand_en_or_he = h1.text(strip=True) if h1 else slug.replace("-", " ").title()

        title_tag = tree.css_first("title")
        page_title = title_tag.text(strip=True) if title_tag else brand_en_or_he
        # Extract Hebrew brand name before first comma in "<brand>, קוד קופון הנחה..."
        he_brand = page_title.split(",")[0].strip() if "," in page_title else brand_en_or_he

        meta_desc = tree.css_first('meta[name="description"]')
        desc = (meta_desc.attributes.get("content") or "").strip() if meta_desc else ""
        desc = re.sub(r"\s+", " ", desc)

        results: list[RawOffer] = []
        seen: set[str] = set()

        # Check for specific coupon/offer cards inside the page
        for card in tree.css('[class*="coupon"], [class*="offer"], [class*="deal"], [class*="benefit"], [class*="card"]'):
            txt = re.sub(r"\s+", " ", card.text(separator=" ", strip=True)).strip()
            if len(txt) < 10 or len(txt) > 500:
                continue
            if not any(kw in txt for kw in ("%", "₪", 'ש"ח', "1+1", "הנחה", "קופון", "מתנה", "שובר")):
                continue
            ext_id = f"{slug}::{hashlib.sha1(txt[:100].encode('utf-8')).hexdigest()[:10]}"
            if ext_id in seen:
                continue
            seen.add(ext_id)
            results.append(
                RawOffer(
                    club_id="mami",
                    external_id=ext_id,
                    title=f"{he_brand} ({brand_en_or_he}) - {txt[:120]}",
                    description=desc[:400],
                    raw_merchant_name=he_brand,
                    search_words=[brand_en_or_he, slug.replace("-", " ")],
                    terms_raw=txt[:600],
                    source_url=page_url,
                )
            )

        # Always emit the brand-level Mami Club listing if no discrete card HTML was server-rendered
        if not results:
            results.append(
                RawOffer(
                    club_id="mami",
                    external_id=f"brand::{slug}",
                    title=f"הטבות וקופונים ב-{he_brand} ({brand_en_or_he}) דרך מועדון מאמי",
                    description=desc[:500],
                    raw_merchant_name=he_brand,
                    benefit_type=BenefitType.VOUCHER,
                    search_words=[brand_en_or_he, slug.replace("-", " ")],
                    terms_raw=f"קוד קופון / הטבת מועדון מאמי ב-{he_brand}. {desc}"[:600],
                    source_url=page_url,
                )
            )
        return results
