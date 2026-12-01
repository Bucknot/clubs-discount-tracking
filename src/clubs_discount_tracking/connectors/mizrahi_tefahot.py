"""Tier 2 public SSR connector for Mizrahi Tefahot — HaKartis / Katom.

All active bank cardholder benefits are publicly rendered at
https://www.mizrahi-tefahot.co.il/hacartis/all/ with zero login required.
"""
from __future__ import annotations

import html
import logging
import re
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import BenefitType, Channel, RawOffer, SyncStatus

logger = logging.getLogger(__name__)

MIZRAHI_BASE = "https://www.mizrahi-tefahot.co.il"
MIZRAHI_ALL_URL = f"{MIZRAHI_BASE}/hacartis/all/"

_CATEGORY_MAP = {
    "tourism": 'תיירות וחו"ל',
    "fashion": "אופנה ואופטיקה",
    "culture": "תרבות ופנאי",
    "restautants": "מסעדות ובתי קפה",
    "restaurants": "מסעדות ובתי קפה",
    "home-garden": "לבית ולגן",
    "elctricity": "חשמל ותקשורת",
    "electricity": "חשמל ותקשורת",
    "insurance": "ביטוח",
    "katom-isracard": "כתום ישראכרט",
    "katom-max": "כתום MAX",
    "hot-deals": "מבצעים חמים",
}

_PREMIUM_PREFIX_RE = re.compile(r"^(?:הטבת\s+PREMIUM|הטבת\s+פרימיום|הטבה\s+מיוחדת|הטבה)\s+ב[-]?\s*", re.I)
_CASHBACK_RE = re.compile(r"(\d{1,2}(?:\.\d+)?)\s*%\s*החזר\s*כספי")


def _clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    return re.sub(r"\s+", " ", html.unescape(raw)).strip()


def _extract_merchant(name: str) -> str:
    cleaned = _PREMIUM_PREFIX_RE.sub("", name).strip()
    return cleaned or name


class MizrahiTefahotConnector(BaseConnector):
    """Tier 2 Public SSR connector for Mizrahi Tefahot — HaKartis / Katom."""

    connector_id = "mizrahi_tefahot"
    club_id = "mizrahi_tefahot"
    tier = 2
    requires_auth = False

    def fetch(self, *, max_pages: int = 1, timeout: float = 20.0) -> ConnectorPayload:
        try:
            with self.make_http_client(timeout=timeout) as client:
                resp = client.get(MIZRAHI_ALL_URL)
                resp.raise_for_status()
                offers = self.parse_html(resp.text)
            logger.info("[mizrahi_tefahot] fetched %d public offers from /hacartis/all/", len(offers))
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("mizrahi_tefahot connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_html(html_text: str) -> list[RawOffer]:
        tree = LexborHTMLParser(html_text)
        offers: list[RawOffer] = []
        seen_ids: set[str] = set()

        for link in tree.css('a[href*="/hacartis/"]'):
            ds = link.css_first(".data-section")
            if ds is None:
                continue
            href = (link.attributes.get("href") or "").strip()
            parts = [p for p in href.split("?")[0].split("/") if p]
            if len(parts) < 3 or parts[0] != "hacartis":
                continue

            cat_slug = parts[1].lower()
            slug = parts[-1].lower()
            ext_id = f"{cat_slug}::{slug}"
            if ext_id in seen_ids:
                continue

            name_el = ds.css_first(".name")
            desc_el = ds.css_first(".desc")
            name = _clean_text(name_el.text(separator=" ", strip=True) if name_el else "")
            desc = _clean_text(desc_el.text(separator=" ", strip=True) if desc_el else "")
            if not name:
                continue

            # Skip pure site-announcement promo banner ("אתר חדש של הטבות")
            if desc in ("אתר חדש של הטבות", "") and "אתר חדש" in desc:
                continue

            title = f"{name} - {desc}" if desc else name
            merchant = _extract_merchant(name)
            category = _CATEGORY_MAP.get(cat_slug, cat_slug)
            full_text = f"{name} {desc}"

            btype: BenefitType | None = None
            disc_pct: float | None = None
            m_cb = _CASHBACK_RE.search(full_text)
            if m_cb:
                btype = BenefitType.CASHBACK
                disc_pct = float(m_cb.group(1))
            elif "שובר" in full_text or "תו קני" in full_text:
                btype = BenefitType.VOUCHER

            if "באתר ובחנויות" in full_text or "בסניפים ובאתר" in full_text:
                channel = Channel.BOTH
            elif "באתר הרשת" in full_text or "באונליין" in full_text or "באתר בלבד" in full_text:
                channel = Channel.ONLINE
            else:
                channel = Channel.BOTH

            img = link.css_first("img")
            img_src = img.attributes.get("src") if img else None
            image_url = urljoin(MIZRAHI_BASE, img_src) if img_src else None

            seen_ids.add(ext_id)
            offers.append(
                RawOffer(
                    club_id="mizrahi_tefahot",
                    external_id=ext_id,
                    title=title[:220],
                    description=desc[:500],
                    raw_merchant_name=merchant[:120],
                    category=category,
                    benefit_type=btype,
                    discount_percent=disc_pct,
                    channel=channel,
                    terms_raw=desc[:700],
                    source_url=urljoin(MIZRAHI_BASE, href),
                    image_url=image_url,
                )
            )
        return offers
