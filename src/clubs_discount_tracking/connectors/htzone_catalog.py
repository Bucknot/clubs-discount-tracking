"""HTZone catalog crawler over the logged-in Tailwind/Next.js site (htzone.co.il).

Extracts `/item/<id>` product and voucher tiles (including PRO/member pricing and % discounts)
from the logged-in homepage, discovered `/sale/<id>` hubs, and optional category pages.
"""
from __future__ import annotations

import logging
import re
from urllib.parse import unquote, urljoin

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.models import BenefitType, Channel, RawOffer

logger = logging.getLogger(__name__)

SITE_BASE = "https://www.htzone.co.il"

_ITEM_ID_RE = re.compile(r"/item/(\d+)")
# "מחיר PRO ₪80" / "מחיר PRO מ - ₪ 435" / "מחיר חבר ₪199"
_PRO_PRICE_RE = re.compile(
    r"(?:מחיר\s*(?:PRO²?|חבר|מועדון|מיוחד)\s*(?:מ\s*[-–]?\s*)?)₪\s*(\d[\d,]*(?:\.\d+)?)",
    re.I,
)
_FACE_VAL_RE = re.compile(r"(?:בשווי|בערך|במקום)\s*(?:₪\s*)?(\d[\d,]*(?:\.\d+)?)\s*(?:₪|ש\"ח)?", re.I)
_PCT_RE = re.compile(r"(\d{1,2}(?:\.\d+)?)\s*%\s*הנחה")
# Strip Coinz partial-redemption alternatives ("או ₪ 35 + 64", "₪ 1 + 4") and unit prices ("₪ 14.05 מחיר ל-100 מ\"ל")
_COINZ_SPLIT_RE = re.compile(r"(?:או\s*)?₪\s*\d[\d,]*(?:\.\d+)?\s*\+\s*\d[\d,]*(?:\.\d+)?")
_UNIT_PRICE_RE = re.compile(r"₪\s*\d[\d,]*(?:\.\d+)?\s*מחיר\s*ל-?\s*\d+")
# Match "₪325" (currency before number) cleanly, or standalone "325 ₪" (never mid-model-code like "AF143 ₪325")
_PREFIX_SHEKEL_RE = re.compile(r"₪\s*(\d[\d,]*(?:\.\d+)?)")
_SUFFIX_SHEKEL_RE = re.compile(r"(?<![A-Za-z0-9\-])(\d[\d,]*(?:\.\d+)?)\s*₪(?!\s*\d)")

_SKIP_TITLES = {
    "לכל השוברים",
    "לכל ההטבות",
    "לכל המבצעים",
    "הצג הכל",
    "רכבים חדשים בהנחה",
    "שוברים לרשתות שאוהבים",
}


def _to_float(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        v = float(raw.replace(",", "").strip())
        return v if v > 0 else None
    except ValueError:
        return None


def parse_htzone_page(html_text: str, page_url: str, category: str | None = None) -> list[RawOffer]:
    """Parse all `/item/<id>` product/voucher cards from a rendered HTZone page."""
    tree = LexborHTMLParser(html_text)
    if not category:
        h1 = tree.css_first("h1")
        if h1:
            category = re.sub(r"\s+", " ", h1.text(strip=True)).strip()[:60] or None

    offers: list[RawOffer] = []
    seen_ids: set[str] = set()

    for link in tree.css('a[href*="/item/"]'):
        href = (link.attributes.get("href") or "").strip()
        m_id = _ITEM_ID_RE.search(href)
        if not m_id:
            continue
        item_id = m_id.group(1)
        if item_id in seen_ids:
            continue

        # Grab card text (if the <a> wraps only an image/title, step up 1 container if small)
        card_text = re.sub(r"\s+", " ", link.text(separator=" ", strip=True)).strip()
        if len(card_text) < 8 and link.parent is not None:
            parent_text = re.sub(r"\s+", " ", link.parent.text(separator=" ", strip=True)).strip()
            if len(parent_text) <= 450:
                card_text = parent_text

        # Derive a clean title: prefer slug/heading over price-cluttered card text
        heading = link.css_first("h2, h3, h4, p")
        title = re.sub(r"\s+", " ", heading.text(separator=" ", strip=True)).strip() if heading else ""
        if len(title) < 4:
            # Strip trailing price/PRO badges from card_text
            title = re.split(r"\s+(?:\d{1,2}%\s*הנחה|מחיר\s*PRO|₪\s*\d|לבעלי\s*סטטוס)", card_text, maxsplit=1)[0].strip()
        if len(title) < 4:
            # Fallback to decoded URL slug (/item/167632/מטחנת-תבלינים-...)
            parts = [p for p in unquote(href.split("?")[0]).split("/") if p]
            if len(parts) >= 3:
                title = parts[2].replace("-", " ").replace("_", " ").strip()
        if len(title) < 4 or title in _SKIP_TITLES:
            continue

        # Strip Coinz partial-redemption alternatives & per-100ml unit prices before extracting cash prices
        price_text = _UNIT_PRICE_RE.sub(" ", _COINZ_SPLIT_RE.sub(" ", card_text))

        # Extract prices & discount %
        face = None
        m_face = _FACE_VAL_RE.search(price_text)
        if m_face:
            face = _to_float(m_face.group(1))

        club_price = None
        m_pro = _PRO_PRICE_RE.search(price_text)
        if m_pro:
            club_price = _to_float(m_pro.group(1))

        if club_price is None:
            nums = []
            for m_s in _PREFIX_SHEKEL_RE.finditer(price_text):
                val = _to_float(m_s.group(1))
                if val is not None and val < 500000:
                    nums.append(val)
            for m_s in _SUFFIX_SHEKEL_RE.finditer(price_text):
                val = _to_float(m_s.group(1))
                if val is not None and val < 500000:
                    nums.append(val)
            # Filter out face value if already captured
            other_nums = [n for n in nums if face is None or abs(n - face) > 0.01]
            if other_nums:
                # If two distinct prices appear (e.g. regular + member), lowest is club price
                if face is None and len(set(other_nums)) >= 2:
                    ordered = sorted(set(other_nums))
                    if ordered[-1] > ordered[0] and ordered[-1] / ordered[0] <= 5.0:
                        club_price, face = ordered[0], ordered[-1]
                    else:
                        club_price = ordered[0]
                else:
                    club_price = min(other_nums)

        disc_pct = None
        disc_amt = None
        if face is not None and club_price is not None and face > club_price > 0:
            disc_amt = round(face - club_price, 2)
            disc_pct = round((disc_amt / face) * 100.0, 1)
        else:
            m_pct = _PCT_RE.search(price_text)
            if m_pct:
                disc_pct = _to_float(m_pct.group(1))

        # Benefit type
        low = f"{title} {card_text}"
        if "שובר" in low or "תו " in low or "gift card" in low.lower() or "גיפט קארד" in low:
            btype = BenefitType.VOUCHER
        elif club_price is not None:
            btype = BenefitType.FIXED_PRICE
        elif disc_pct is not None:
            btype = BenefitType.PERCENT_DISCOUNT
        else:
            btype = BenefitType.VOUCHER

        dbl = True if "כולל כפל מבצעים" in card_text else (False if "ללא כפל מבצעים" in card_text else None)
        ch = Channel.ONLINE if ("אונליין" in low or "באתר בלבד" in low) else Channel.BOTH

        # Merchant heuristic: "מבית X" / "לרשת X" / before '-'
        m_brand = re.search(r"(?:מבית|לרשת|ברשת)\s+([^\-–|,₪]{2,35})", title)
        merchant = m_brand.group(1).strip() if m_brand else re.split(r"\s[-–:|]\s", title, maxsplit=1)[0].strip()

        clean_url = urljoin(SITE_BASE, f"/item/{item_id}")
        seen_ids.add(item_id)
        offers.append(
            RawOffer(
                club_id="htzone",
                external_id=f"api::htzone::{item_id}",
                title=title[:220],
                description=card_text[:500],
                raw_merchant_name=merchant[:120],
                category=category,
                benefit_type=btype,
                original_price_nis=face if (face and club_price and face > club_price) else None,
                club_price_nis=club_price,
                discount_percent=disc_pct,
                discount_amount_nis=disc_amt,
                double_discount_allowed=dbl,
                channel=ch,
                terms_raw=card_text[:700],
                source_url=clean_url,
            )
        )
    return offers


def crawl_htzone_catalog(page, *, max_pages: int = 25) -> list[RawOffer]:
    """
    Crawl HTZone from the logged-in Playwright page:
      1. Parse all `/item/<id>` tiles on the logged-in homepage (typically 150+ items).
      2. Discover `/sale/<id>` campaign/voucher hubs and navigate through them.
    """
    offers: list[RawOffer] = []
    seen_ext: set[str] = set()

    page.goto(SITE_BASE + "/", wait_until="domcontentloaded")
    page.wait_for_timeout(2000)
    home_html = page.content()

    for o in parse_htzone_page(home_html, SITE_BASE + "/", category="featured"):
        if o.external_id not in seen_ext:
            seen_ext.add(o.external_id)
            offers.append(o)

    # Discover all /sale/<id> hubs from homepage + always include core voucher hub /sale/1147
    tree = LexborHTMLParser(home_html)
    sale_paths: list[str] = ["/sale/1147"]
    for a in tree.css('a[href*="/sale/"]'):
        href = (a.attributes.get("href") or "").split("#")[0].strip()
        if href and href.startswith("/sale/") and href not in sale_paths:
            sale_paths.append(href)

    for path in sale_paths[: max(1, max_pages - 1)]:
        url = urljoin(SITE_BASE, path)
        try:
            resp = page.goto(url, wait_until="domcontentloaded")
            if resp is not None and resp.status >= 400:
                continue
            page.wait_for_timeout(1800)
            html_text = page.content()
            for o in parse_htzone_page(html_text, url):
                if o.external_id not in seen_ext:
                    seen_ext.add(o.external_id)
                    offers.append(o)
        except Exception as exc:
            logger.debug("[htzone] skipped %s: %s", url, exc)

    logger.info("[htzone] catalog crawl: %d pages visited, %d offers extracted", 1 + len(sale_paths[: max(1, max_pages - 1)]), len(offers))
    return offers
