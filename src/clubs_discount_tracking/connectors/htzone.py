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

HTZONE_BASE = "https://www.htzone.co.il/"


class HTZonePublicConnector(BaseConnector):
    """
    Tier 2 Public Next.js SSR connector for HTZone (htzone.co.il).
    Extracts public catalog deals from SSR HTML & Next.js RSC flight chunks.
    When the user also configures `htzone` in `cdt-auth`, `auth_htzone` layers
    member-exclusive prices on top.
    """

    connector_id = "htzone_public"
    club_id = "htzone"
    tier = 2
    requires_auth = False

    def fetch(self, *, max_pages: int = 20, timeout: float = 25.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                home = client.get(HTZONE_BASE)
                home.raise_for_status()
                for o in self.parse_html(home.text):
                    if o.external_id not in seen:
                        seen.add(o.external_id)
                        offers.append(o)

                # Follow discovered category/benefit section links
                tree = LexborHTMLParser(home.text)
                cat_urls = list(
                    dict.fromkeys(
                        urljoin(HTZONE_BASE, a.attributes["href"])
                        for a in tree.css("a[href]")
                        if a.attributes.get("href")
                        and any(
                            seg in a.attributes["href"].lower()
                            for seg in ("/benefits", "/category", "/categories", "/vouchers", "/dining", "/leisure", "/shopping", "/hatavot")
                        )
                    )
                )
                for url in cat_urls[:max_pages]:
                    try:
                        r = client.get(url)
                        if r.status_code != 200:
                            continue
                        for o in self.parse_html(r.text):
                            if o.external_id not in seen:
                                seen.add(o.external_id)
                                offers.append(o)
                    except Exception as page_exc:
                        logger.debug("htzone page %s error: %s", url, page_exc)
            from clubs_discount_tracking.connectors.htzone_catalog import fetch_htzone_voucher_zones

            try:
                inst_merchants = fetch_htzone_voucher_zones(timeout=timeout)
            except Exception as vz_exc:
                logger.warning("htzone_public voucher-zone fetch failed: %s", vz_exc)
                inst_merchants = {}
            from clubs_discount_tracking.connectors.htzone_catalog import derive_htzone_instrument_discounts

            return ConnectorPayload(
                offers=offers,
                instrument_merchants=inst_merchants,
                instruments=derive_htzone_instrument_discounts(offers),
            )
        except Exception as exc:
            logger.error("htzone_public failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_html(html_text: str) -> list[RawOffer]:
        offers: list[RawOffer] = []
        seen: set[str] = set()

        # 1. Next.js RSC / script embedded product objects (unescape \" inside __next_f.push)
        unescaped = html_text.replace('\\"', '"')
        for m in re.finditer(
            r'\{[^{}]{20,1600}"(?:title|name|productName|itemName)"\s*:\s*"([^"]{3,160})"[^{}]{10,1600}"(?:price|clubPrice|salePrice|memberPrice|discountPercent)"\s*:\s*([0-9.]+)[^{}]{0,600}\}',
            unescaped,
        ):
            try:
                obj = json.loads(m.group(0))
            except json.JSONDecodeError:
                title = m.group(1).strip()
                price = float(m.group(2))
                ext_id = hashlib.sha1(f"{title}|{price}".encode("utf-8")).hexdigest()[:16]
                if ext_id in seen or len(title) < 3:
                    continue
                seen.add(ext_id)
                offers.append(
                    RawOffer(
                        club_id="htzone",
                        external_id=ext_id,
                        title=title[:220],
                        raw_merchant_name=re.split(r"\s[-–:|]\s", title, 1)[0].strip(),
                        club_price_nis=price if price > 0 else None,
                        terms_raw=title,
                        source_url=HTZONE_BASE,
                    )
                )
                continue

            title = (obj.get("title") or obj.get("name") or obj.get("productName") or obj.get("itemName") or "").strip()
            if not title or len(title) < 3:
                continue
            ext_id = str(obj.get("id") or obj.get("itemId") or obj.get("sku") or hashlib.sha1(title.encode("utf-8")).hexdigest()[:16])
            if ext_id in seen:
                continue
            seen.add(ext_id)
            slug = obj.get("url") or obj.get("slug") or ""
            full_url = urljoin(HTZONE_BASE, f"/item/{slug}" if slug and not str(slug).startswith(("/", "http")) else str(slug)) if slug else HTZONE_BASE
            merchant = (obj.get("brand") or obj.get("supplier") or "").strip() or re.split(r"\s[-–:|]\s", title, 1)[0]
            offers.append(
                RawOffer(
                    club_id="htzone",
                    external_id=ext_id,
                    title=title[:220],
                    description=(obj.get("description") or obj.get("subtitle") or "")[:500],
                    raw_merchant_name=merchant[:120],
                    category=(obj.get("category") or obj.get("categoryName") or None),
                    original_price_nis=_safe_float(obj.get("originalPrice") or obj.get("regularPrice") or obj.get("listPrice")),
                    club_price_nis=_safe_float(obj.get("clubPrice") or obj.get("salePrice") or obj.get("memberPrice") or obj.get("price")),
                    discount_percent=_safe_float(obj.get("discountPercent")),
                    terms_raw=f"{title} {obj.get('description') or ''}"[:700],
                    source_url=full_url,
                )
            )

        # 2. SSR DOM cards fallback
        _NAV_BOILERPLATE = {"לכל השוברים", "לכל ההטבות", "לכל המבצעים", "לכל הקטגוריות", "עוד הטבות", "הצג הכל"}
        tree = LexborHTMLParser(html_text)
        for card in tree.css('[class*="card"], [class*="Card"], [class*="product"], [class*="item"], article'):
            text = re.sub(r"\s+", " ", card.text(separator=" ", strip=True)).strip()
            if len(text) < 12 or len(text) > 700 or text in _NAV_BOILERPLATE:
                continue
            if not any(kw in text for kw in ("₪", 'ש"ח', "%", "הנחה", "הטבה", "שובר", "1+1")):
                continue
            heading = card.css_first("h2, h3, h4, [class*='title'], [class*='name']")
            title = re.sub(r"\s+", " ", heading.text(separator=" ", strip=True)).strip() if heading else text[:110]
            if len(title) < 4 or title in _NAV_BOILERPLATE:
                continue
            a = card.css_first("a[href]")
            href = a.attributes.get("href") if a else None
            ext_id = hashlib.sha1(f"{href or ''}|{title}".encode("utf-8")).hexdigest()[:16]
            if ext_id in seen:
                continue
            seen.add(ext_id)
            offers.append(
                RawOffer(
                    club_id="htzone",
                    external_id=ext_id,
                    title=title[:220],
                    description=text[:500],
                    raw_merchant_name=re.split(r"\s[-–:|]\s", title, 1)[0].strip(),
                    terms_raw=text[:700],
                    source_url=urljoin(HTZONE_BASE, href) if href else HTZONE_BASE,
                )
            )
        return offers


def _safe_float(v) -> float | None:
    if v is None:
        return None
    try:
        f = float(str(v).replace(",", "").replace("₪", "").strip())
        return f if f > 0 else None
    except ValueError:
        return None
