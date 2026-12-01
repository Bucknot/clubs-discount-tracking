"""Tier 2 public SSR connector for Bank Hapoalim — Poalim Wonder featured catalog.

Bank Hapoalim publicly renders featured Wonder deals (Wolt, McDonald's, KFC, EatZone,
Cinema City, Planet, Rav Hen, Carrefour, LOVE GIFT CARD, etc.) at
https://www.bankhapoalim.co.il/poalim-wonder.
"""
from __future__ import annotations

import hashlib
import html
import logging
import re

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import BenefitType, RawOffer, SyncStatus

logger = logging.getLogger(__name__)

POALIM_WONDER_URL = "https://www.bankhapoalim.co.il/poalim-wonder"
_FACE_VAL_RE = re.compile(r"(?:בשווי|על\s+סך)\s*(?:₪\s*)?(\d[\d,]*(?:\.\d+)?)\s*(?:₪|ש\"ח)?")
_FOR_PRICE_RE = re.compile(r"(?:תמורת|ב[-]?\s*)\s*(\d[\d,]*(?:\.\d+)?)\s*(?:₪|ש\"ח)")
_NO_FOR_PRICE_RE = re.compile(r"(?:בשווי|על\s+סך)\s*\d[\d,]*(?:\.\d+)?\s*(?:₪|ש\"ח)\s+(\d[\d,]*(?:\.\d+)?)\s*(?:₪|ש\"ח)")
_DISC_AMT_RE = re.compile(r"(?:הנחת\s+(\d[\d,]*(?:\.\d+)?)\s*(?:₪|ש\"ח)|(\d[\d,]*(?:\.\d+)?)\s*(?:₪|ש\"ח)\s*הנחה)")


def _clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    return re.sub(r"\s+", " ", html.unescape(raw)).strip()


def _to_float(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        v = float(raw.replace(",", "").strip())
        return v if v > 0 else None
    except ValueError:
        return None


class PoalimWonderPublicConnector(BaseConnector):
    """Tier 2 Public SSR connector for Bank Hapoalim Poalim Wonder featured offers."""

    connector_id = "poalim_wonder_public"
    club_id = "poalim_wonder"
    tier = 2
    requires_auth = False

    def fetch(self, *, max_pages: int = 1, timeout: float = 20.0) -> ConnectorPayload:
        try:
            with self.make_http_client(timeout=timeout) as client:
                resp = client.get(POALIM_WONDER_URL)
                resp.raise_for_status()
                offers = self.parse_html(resp.text)
            logger.info("[poalim_wonder] fetched %d public featured offers", len(offers))
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("poalim_wonder_public connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_html(html_text: str) -> list[RawOffer]:
        tree = LexborHTMLParser(html_text)
        offers: list[RawOffer] = []
        seen_ids: set[str] = set()

        for card in tree.css(".IconImageCard"):
            h3 = card.css_first("h3, .title")
            h4 = card.css_first("h4, .subtitle")
            name = _clean_text(h3.text(separator=" ", strip=True) if h3 else "")
            sub = _clean_text(h4.text(separator=" ", strip=True) if h4 else "")
            if not name or not sub or name == sub:
                continue
            # Skip generic program overview cards ("Wonder בחופשה", "Wonder בקניות", "Wonder בקהילה")
            if name.startswith("Wonder "):
                continue

            ext_id = "wonder::" + hashlib.sha1(f"{name}|{sub}".encode("utf-8")).hexdigest()[:12]
            if ext_id in seen_ids:
                continue

            face = _to_float(_FACE_VAL_RE.search(sub).group(1)) if _FACE_VAL_RE.search(sub) else None
            club_price: float | None = None
            disc_amt: float | None = None
            disc_pct: float | None = None

            m_disc = _DISC_AMT_RE.search(sub)
            if m_disc:
                disc_amt = _to_float(m_disc.group(1) or m_disc.group(2))
            else:
                m_for = _FOR_PRICE_RE.search(sub) or _NO_FOR_PRICE_RE.search(sub)
                if m_for:
                    club_price = _to_float(m_for.group(1))

            if face is not None and club_price is not None and face > club_price > 0:
                disc_amt = round(face - club_price, 2)
                disc_pct = round((disc_amt / face) * 100.0, 1)

            if "שובר" in sub or "כרטיס נטען" in sub:
                btype = BenefitType.VOUCHER
            elif disc_amt is not None and club_price is None:
                btype = BenefitType.FIXED_AMOUNT_OFF
            elif club_price is not None:
                btype = BenefitType.FIXED_PRICE
            else:
                btype = BenefitType.VOUCHER

            merchant = re.sub(r"^רשת\s+", "", name.split(":")[0]).strip()
            title = sub if sub.startswith(name) else f"{name} - {sub}"

            seen_ids.add(ext_id)
            offers.append(
                RawOffer(
                    club_id="poalim_wonder",
                    external_id=ext_id,
                    title=title[:220],
                    description=sub[:500],
                    raw_merchant_name=merchant[:120],
                    benefit_type=btype,
                    original_price_nis=face if (face and club_price and face > club_price) else None,
                    club_price_nis=club_price,
                    discount_percent=disc_pct,
                    discount_amount_nis=disc_amt,
                    terms_raw=sub[:700],
                    source_url=POALIM_WONDER_URL,
                )
            )
        return offers
