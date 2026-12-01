from __future__ import annotations

import hashlib
import logging
import re
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)


class _CalWhiteLabelConnector(BaseConnector):
    """
    Shared Tier 2 connector for Cal's white-label Experience Store engine:
      - cal-store.co.il (Visa Cal)
      - diners-store.co.il (Diners Club Israel)
    """

    base_url: str = ""
    tier = 2
    requires_auth = False

    def fetch(self, *, max_pages: int = 25, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen_ext: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                home = client.get(self.base_url)
                home.raise_for_status()
                cat_links = list(
                    dict.fromkeys(
                        urljoin(self.base_url, href)
                        for href in re.findall(r'href=["\']([^"\']*productlist\.php\?cid=[^"\']+)["\']', home.text, re.I)
                    )
                )
                # Parse featured offers on homepage too
                for offer in self.parse_listing_html(home.text, self.club_id, self.base_url, category="featured"):
                    if offer.external_id not in seen_ext:
                        seen_ext.add(offer.external_id)
                        offers.append(offer)

                for cat_url in cat_links[:max_pages]:
                    try:
                        resp = client.get(cat_url)
                        if resp.status_code != 200:
                            continue
                        for offer in self.parse_listing_html(resp.text, self.club_id, self.base_url):
                            if offer.external_id not in seen_ext:
                                seen_ext.add(offer.external_id)
                                offers.append(offer)
                    except Exception as page_exc:
                        logger.debug("%s page %s error: %s", self.connector_id, cat_url, page_exc)
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("%s connector failed: %s", self.connector_id, exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_listing_html(
        html_text: str,
        club_id: str,
        base_url: str,
        category: str | None = None,
    ) -> list[RawOffer]:
        tree = LexborHTMLParser(html_text)
        if not category:
            h1 = tree.css_first("h1, .category-title, .page-title")
            category = h1.text(strip=True) if h1 else None

        results: list[RawOffer] = []
        seen: set[str] = set()

        # Match product links (product.php?pid=... or benefit/item cards)
        candidates = tree.css(
            'a[href*="product.php"], a[href*="deal"], .product-item, .product-box, .benefit-card, .card'
        )
        for node in candidates:
            href = node.attributes.get("href")
            if not href:
                a = node.css_first("a[href]")
                href = a.attributes.get("href") if a else None
            if not href or "productlist.php" in href or href.startswith("javascript:"):
                continue

            full_text = re.sub(r"\s+", " ", node.text(separator=" ", strip=True)).strip()
            if len(full_text) < 6:
                continue

            title_node = node.css_first("h2, h3, h4, .title, .product-title, .name")
            raw_title = title_node.text(separator=" ", strip=True) if title_node else full_text[:140]
            title = re.sub(r"\s+", " ", raw_title).strip()
            # Ensure clean spacing when price spans are adjacent to Hebrew text
            title = re.sub(r"([א-ת])(ב-?₪|החל\s*מ-?₪)", r"\1 \2", title)
            title = re.sub(r"(₪\s*\d+(?:\.\d+)?)(במקום)", r"\1 \2", title)
            title = re.sub(r"\s+", " ", title).strip()
            if len(title) < 3:
                continue

            m_pid = re.search(r"(?:pid|id)=([A-Za-z0-9_-]+)", href, re.I)
            ext_id = m_pid.group(1) if m_pid else hashlib.sha1(f"{href}|{title}".encode("utf-8")).hexdigest()[:16]
            if ext_id in seen:
                continue
            seen.add(ext_id)

            # Extract merchant name cleanly:
            # 1) Strip trailing price clause ("ב₪115 במקום ₪153" / "50 ₪ הנחה")
            clean_head = re.split(r"\s+(?:ב-?₪|החל\s*מ-?₪|\d+\s*(?:₪|ש\"ח|%))", title, maxsplit=1)[0].strip()
            # 2) Prefer explicit "ברשת <X>" / "לרשת <X>" / "מבית <X>" pattern common on Cal/Diners
            # Keep single apostrophe/geresh (e.g. פאפא ג'ונס, ג'פניקה, מקדונלד'ס) inside brand names!
            m_chain = re.search(r"(?:ברשת|לרשת|בסניפי|מבית)\s+[\"״]?([^\"״,\-–|]{2,45})", clean_head)
            if m_chain:
                merchant = m_chain.group(1).strip()
            else:
                merchant = re.split(r"\s[-–:|]\s", clean_head, maxsplit=1)[0].strip() or clean_head
            img = node.css_first("img")
            img_url = urljoin(base_url, img.attributes.get("src", "")) if img and img.attributes.get("src") else None

            clean_desc = re.sub(r"([א-ת])(ב-?₪|החל\s*מ-?₪)", r"\1 \2", full_text)
            clean_desc = re.sub(r"(₪\s*\d+(?:\.\d+)?)(במקום)", r"\1 \2", clean_desc)
            results.append(
                RawOffer(
                    club_id=club_id,
                    external_id=ext_id,
                    title=title[:220],
                    description=clean_desc[:500],
                    raw_merchant_name=merchant[:120],
                    category=category,
                    requires_monthly_card_spend_nis=1500.0,
                    terms_raw=clean_desc[:700],
                    source_url=urljoin(base_url, href),
                    image_url=img_url,
                )
            )
        return results


class CalStoreConnector(_CalWhiteLabelConnector):
    connector_id = "cal"
    club_id = "cal"
    base_url = "https://www.cal-store.co.il/"


class DinersStoreConnector(_CalWhiteLabelConnector):
    connector_id = "diners"
    club_id = "diners"
    base_url = "https://www.diners-store.co.il/"
