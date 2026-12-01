"""Tier 1 public JSON API connector for HOT Consumer Club (hot.co.il).

Uses HOT's open search API (`https://api.hot.co.il/search/api/search?type=benefits&page=N`)
which exposes ~7,200+ live structured offers with prices, discounts, double-discount flags,
and expiration dates — zero authentication required.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import html
import logging
import re
from typing import Any

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import BenefitType, Channel, RawOffer, SyncStatus

logger = logging.getLogger(__name__)

HOT_SEARCH_API = "https://api.hot.co.il/search/api/search"
HOT_SITE_BASE = "https://www.hot.co.il"
_PCT_RE = re.compile(r"(\d{1,2}(?:\.\d+)?)\s*%\s*הנחה")
_VOUCHER_MERCHANT_RE = re.compile(
    r"^(?:תו\s*קניי?ה|שובר(?:\s+כספי)?|כרטיס\s+נטען|הטבה)\s+(?:לרשת\s+|ברשת\s+|למסעדת\s+|במסעדת\s+|למותג\s+|ל|ב[-]?\s*)",
    re.I,
)


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        v = float(str(val).replace(",", "").replace("₪", "").strip())
        return v if v > 0 else None
    except ValueError:
        return None


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    if "<" in raw and ">" in raw:
        txt = LexborHTMLParser(raw).text(separator=" ", strip=True)
    else:
        txt = raw
    return re.sub(r"\s+", " ", html.unescape(txt)).strip()


def _extract_merchant(title: str) -> str:
    cleaned = _VOUCHER_MERCHANT_RE.sub("", title).strip()
    cleaned = re.sub(r"^רשת\s+", "", cleaned).strip()
    merchant = re.split(r"\s[-–:|]\s", cleaned, maxsplit=1)[0].strip()
    return (merchant or title)[:120]


class HotClubConnector(BaseConnector):
    """Tier 1 Public JSON Search API connector for HOT Consumer Club (hot.co.il)."""

    connector_id = "hot"
    club_id = "hot"
    tier = 1
    requires_auth = False

    def fetch(self, *, max_pages: int = 260, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen_ids: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                first = client.get(HOT_SEARCH_API, params={"page": 1, "type": "benefits"})
                first.raise_for_status()
                body = first.json() or {}
                ben_block = (body.get("data") or {}).get("benefits") or {}
                meta = ben_block.get("metadata") or {}
                page_cap = max(max_pages, 260) if max_pages > 5 else max_pages
                total_pages = min(int(meta.get("totalPages") or 1), page_cap)

                for rec in ben_block.get("records") or []:
                    offer = self.parse_record(rec)
                    if offer and offer.external_id not in seen_ids:
                        seen_ids.add(offer.external_id)
                        offers.append(offer)

                def _fetch_page(page_num: int) -> list[dict[str, Any]]:
                    r = client.get(HOT_SEARCH_API, params={"page": page_num, "type": "benefits"})
                    if r.status_code != 200:
                        return []
                    d = (r.json() or {}).get("data") or {}
                    return (d.get("benefits") or {}).get("records") or []

                if total_pages > 1:
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        futures = {pool.submit(_fetch_page, p): p for p in range(2, total_pages + 1)}
                        for fut in as_completed(futures):
                            try:
                                for rec in fut.result():
                                    offer = self.parse_record(rec)
                                    if offer and offer.external_id not in seen_ids:
                                        seen_ids.add(offer.external_id)
                                        offers.append(offer)
                            except Exception as exc:
                                logger.debug("hot page %d error: %s", futures[fut], exc)

            logger.info("[hot] fetched %d unique public offers across %d pages", len(offers), total_pages)
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("hot connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_record(rec: dict[str, Any]) -> RawOffer | None:
        if not isinstance(rec, dict):
            return None
        if rec.get("preview_mode") or rec.get("is_expired") or rec.get("active") is False:
            return None
        bid = rec.get("id")
        raw_title = _strip_html(str(rec.get("clean_title") or rec.get("title") or rec.get("benefit_name") or ""))
        if not bid or not raw_title or len(raw_title) < 2:
            return None

        value_text = _strip_html(str(rec.get("value") or ""))
        small_text = _strip_html(str(rec.get("small_text") or ""))
        desc_text = _strip_html(str(rec.get("description") or ""))

        title = f"{raw_title} - {value_text}" if (value_text and value_text not in raw_title) else raw_title
        summary = " | ".join(p for p in (value_text, small_text, desc_text[:250]) if p)

        orig_price = _to_float(rec.get("price_before_discount"))
        club_price = _to_float(rec.get("price_after_discount"))
        if orig_price is not None and club_price is not None and orig_price <= club_price:
            orig_price = None

        disc_amt: float | None = None
        disc_pct: float | None = None
        if orig_price is not None and club_price is not None and orig_price > club_price:
            disc_amt = round(orig_price - club_price, 2)
            disc_pct = round((disc_amt / orig_price) * 100.0, 1)
        else:
            raw_disc = _to_float(rec.get("discount"))
            if raw_disc is not None and raw_disc <= 95:
                disc_pct = raw_disc
            else:
                m_pct = _PCT_RE.search(f"{value_text} {raw_title}")
                if m_pct:
                    disc_pct = _to_float(m_pct.group(1))

        low = f"{raw_title} {value_text} {small_text}"
        if "תו קני" in low or "שובר" in low or "gift card" in low.lower():
            btype: BenefitType | None = BenefitType.VOUCHER
        elif club_price is not None:
            btype = BenefitType.FIXED_PRICE
        elif disc_pct is not None:
            btype = BenefitType.PERCENT_DISCOUNT
        else:
            btype = None

        dbl = True if "כולל כפל מבצעים" in low else (False if "ללא כפל מבצעים" in low else None)
        ch = Channel.ONLINE if ("באתר בלבד" in low or "אונליין בלבד" in low) else Channel.BOTH

        img_path = rec.get("imagePath") or rec.get("coverImagePath")
        image_url = f"https://api.hot.co.il{img_path}" if isinstance(img_path, str) and img_path.startswith("/") else None

        exp = rec.get("expiryDate")
        expires_at = str(exp) if isinstance(exp, str) and exp and not exp.startswith("0001-") else None

        return RawOffer(
            club_id="hot",
            external_id=str(bid),
            title=title[:220],
            description=(summary or raw_title)[:500],
            raw_merchant_name=_extract_merchant(raw_title),
            benefit_type=btype,
            original_price_nis=orig_price,
            club_price_nis=club_price,
            discount_percent=disc_pct,
            discount_amount_nis=disc_amt,
            double_discount_allowed=dbl,
            channel=ch,
            terms_raw=summary[:700],
            source_url=f"{HOT_SITE_BASE}/הטבה/{bid}",
            image_url=image_url,
            expires_at=expires_at,
        )
