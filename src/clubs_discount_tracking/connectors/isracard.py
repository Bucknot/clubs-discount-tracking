from __future__ import annotations

import hashlib
import json
import logging
import re
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)

ISRACARD_BASE = "https://benefits.isracard.co.il/"


class IsracardConnector(BaseConnector):
    """Tier 2 Public SSR + embedded JSON connector for benefits.isracard.co.il."""

    connector_id = "isracard"
    club_id = "isracard"
    tier = 2
    requires_auth = False

    def fetch(self, *, max_pages: int = 20, timeout: float = 25.0) -> ConnectorPayload:
        try:
            with self.make_http_client(timeout=timeout) as client:
                resp = client.get(ISRACARD_BASE)
                if resp.status_code == 403:
                    return ConnectorPayload(
                        status=SyncStatus.BLOCKED,
                        error_message="benefits.isracard.co.il returned HTTP 403 (WAF/bot gate); skipped cleanly.",
                    )
                resp.raise_for_status()
                offers = self.parse_html(resp.text)
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("isracard connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_html(html_text: str) -> list[RawOffer]:
        offers: list[RawOffer] = []
        seen: set[str] = set()

        # Strategy 1: Extract embedded JSON objects in script tags (Isracard embeds benefit arrays)
        for m in re.finditer(r'\{[^{}]{20,1200}"(?:Title|BenefitName|Name|SupplierName)"\s*:\s*"[^"]+"[^{}]{10,1200}\}', html_text):
            try:
                obj = json.loads(m.group(0))
            except json.JSONDecodeError:
                continue
            title = (obj.get("Title") or obj.get("BenefitName") or obj.get("Name") or "").strip()
            if not title or len(title) < 3:
                continue
            ext_id = str(obj.get("Id") or obj.get("BenefitId") or hashlib.sha1(title.encode("utf-8")).hexdigest()[:16])
            if ext_id in seen:
                continue
            seen.add(ext_id)
            supplier = (obj.get("SupplierName") or obj.get("MerchantName") or "").strip() or re.split(r"\s[-–:|]\s", title, 1)[0]
            desc = (obj.get("Description") or obj.get("SubTitle") or obj.get("ShortDescription") or "").strip()
            url_part = obj.get("Url") or obj.get("Link") or ""
            offers.append(
                RawOffer(
                    club_id="isracard",
                    external_id=ext_id,
                    title=title[:220],
                    description=desc[:500],
                    raw_merchant_name=supplier[:120],
                    category=(obj.get("CategoryName") or "").strip() or None,
                    requires_monthly_card_spend_nis=1500.0,
                    terms_raw=f"{title} {desc}"[:700],
                    source_url=urljoin(ISRACARD_BASE, url_part) if url_part else ISRACARD_BASE,
                )
            )

        # Strategy 2: Parse SSR DOM benefit cards
        tree = LexborHTMLParser(html_text)
        for card in tree.css('[class*="benefit"], [class*="Benefit"], [class*="cube"], [class*="card"], article'):
            a = card.css_first("a[href]")
            href = a.attributes.get("href") if a else None
            text = re.sub(r"\s+", " ", card.text(separator=" ", strip=True)).strip()
            if len(text) < 12 or len(text) > 900:
                continue
            if not any(kw in text for kw in ("₪", 'ש"ח', "%", "1+1", "הנחה", "הטבה", "שובר", "כרטיס")):
                continue
            heading = card.css_first("h2, h3, h4, .title, [class*='title'], [class*='name']")
            title = re.sub(r"\s+", " ", heading.text(strip=True)).strip() if heading else text[:100]
            if len(title) < 3:
                continue
            ext_id = hashlib.sha1(f"{href or ''}|{title}".encode("utf-8")).hexdigest()[:16]
            if ext_id in seen:
                continue
            seen.add(ext_id)
            merchant = re.split(r"\s[-–:|]\s", title, 1)[0].strip()
            offers.append(
                RawOffer(
                    club_id="isracard",
                    external_id=ext_id,
                    title=title[:220],
                    description=text[:500],
                    raw_merchant_name=merchant,
                    requires_monthly_card_spend_nis=1500.0,
                    terms_raw=text[:700],
                    source_url=urljoin(ISRACARD_BASE, href) if href else ISRACARD_BASE,
                )
            )
        return offers
