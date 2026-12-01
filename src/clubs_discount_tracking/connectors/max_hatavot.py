"""Tier 1 public JSON API connector for Max (max.co.il — Pinukim & Benefits).

Fetches the public benefits lobby (`/api/benefits/getLobby`) and paginates every
category in `navBarCategories` via `/api/benefits/getCategoriesLobby` (zero auth).
"""
from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urljoin

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)

MAX_BASE = "https://www.max.co.il"
MAX_LOBBY_API = f"{MAX_BASE}/api/benefits/getLobby"
MAX_CAT_API = f"{MAX_BASE}/api/benefits/getCategoriesLobby"


def _as_str(val: Any) -> str:
    if isinstance(val, dict):
        val = val.get("text") or val.get("url") or val.get("name") or ""
    return str(val).strip() if val is not None else ""


def _valid_date(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s or s.startswith("0001-") or s.startswith("1900-") or s.startswith("2099-"):
        return None
    return s


class MaxHatavotConnector(BaseConnector):
    """Tier 1 Public JSON API connector for Max (max.co.il benefits & Pinukim)."""

    connector_id = "max"
    club_id = "max"
    tier = 1
    requires_auth = False

    def fetch(self, *, max_pages: int = 25, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen_ids: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                lobby_resp = client.get(MAX_LOBBY_API)
                lobby_resp.raise_for_status()
                result = (lobby_resp.json() or {}).get("result") or {}

                # 1. Promoted + lobby category benefits
                for b in result.get("promotedBenefits") or []:
                    offer = self.parse_benefit(b, category="מומלצים")
                    if offer and offer.external_id not in seen_ids:
                        seen_ids.add(offer.external_id)
                        offers.append(offer)

                cat_slugs: list[tuple[str, str]] = []
                seen_slugs: set[str] = set()
                for cat in result.get("categories") or []:
                    cname = (cat.get("name") or "").strip() or None
                    slug = (cat.get("urlName") or "").strip()
                    if slug and slug not in seen_slugs:
                        seen_slugs.add(slug)
                        cat_slugs.append((slug, cname or slug))
                    for b in cat.get("benefits") or []:
                        offer = self.parse_benefit(b, category=cname)
                        if offer and offer.external_id not in seen_ids:
                            seen_ids.add(offer.external_id)
                            offers.append(offer)

                for nav in result.get("navBarCategories") or []:
                    slug = (nav.get("urlName") or "").strip()
                    cname = (nav.get("name") or "").strip() or slug
                    if slug and slug not in seen_slugs:
                        seen_slugs.add(slug)
                        cat_slugs.append((slug, cname))

                # 2. Paginate every category via getCategoriesLobby
                for slug, cname in cat_slugs:
                    for page_num in range(max_pages):
                        try:
                            resp = client.get(
                                MAX_CAT_API,
                                params={
                                    "isMobile": "false",
                                    "page": str(page_num),
                                    "loadLobby": "false",
                                    "category": slug,
                                    "club": "undefined",
                                    "region": "undefined",
                                },
                            )
                            if resp.status_code != 200:
                                break
                            cat_res = (resp.json() or {}).get("result") or {}
                            bens = cat_res.get("benefits") or []
                            if not bens:
                                break
                            for b in bens:
                                offer = self.parse_benefit(b, category=cname)
                                if offer and offer.external_id not in seen_ids:
                                    seen_ids.add(offer.external_id)
                                    offers.append(offer)
                            if cat_res.get("isLast"):
                                break
                        except Exception as page_exc:
                            logger.debug("max category %s page %d error: %s", slug, page_num, page_exc)
                            break

            logger.info("[max] fetched %d unique public offers across %d categories", len(offers), len(cat_slugs))
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("max connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_benefit(item: dict[str, Any], *, category: str | None = None) -> RawOffer | None:
        if not isinstance(item, dict):
            return None
        if item.get("isOutOfStock"):
            return None
        bid = item.get("id")
        title_part = _as_str(item.get("title") or item.get("name"))
        sub = _as_str(item.get("subTitle"))
        if not bid or not title_part:
            return None

        title = f"{title_part} - {sub}" if (sub and sub not in title_part) else title_part
        exclusive = _as_str(item.get("exclusiveText"))
        terms = " | ".join(p for p in (sub, exclusive) if p)

        action_url = _as_str(item.get("actionUrl"))
        url_name = _as_str(item.get("urlName"))
        if action_url.startswith("http"):
            source_url = action_url
        elif url_name:
            source_url = urljoin(MAX_BASE + "/benefits/", url_name.lstrip("/"))
        else:
            source_url = f"{MAX_BASE}/benefits/lobby"

        img = item.get("image")
        image_url = img.get("url") if isinstance(img, dict) and img.get("url") else None

        merchant = re.split(r"\s[-–:|]\s", title_part, maxsplit=1)[0].strip() or title_part
        req_spend = 2000.0 if ("פינוק" in title or "פינוק" in terms) else None

        return RawOffer(
            club_id="max",
            external_id=str(bid),
            title=title[:220],
            description=(sub or title_part)[:500],
            raw_merchant_name=merchant[:120],
            category=category[:80] if category else None,
            requires_monthly_card_spend_nis=req_spend,
            terms_raw=terms[:700],
            source_url=source_url,
            image_url=image_url,
            expires_at=_valid_date(item.get("publishingExpirationDate")),
        )
