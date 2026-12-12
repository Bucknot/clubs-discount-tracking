"""Tier 1 public JSON API connector for Max (max.co.il — Pinukim & Benefits).

Fetches the public benefits lobby (`/api/benefits/getLobby`) and paginates every
category in `navBarCategories` via `/api/benefits/getCategoriesLobby` (zero auth).
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)

MAX_BASE = "https://www.max.co.il"
MAX_LOBBY_API = f"{MAX_BASE}/api/benefits/getLobby"
MAX_CAT_API = f"{MAX_BASE}/api/benefits/getCategoriesLobby"
# www.max.co.il now sits behind a bot-challenge (302 to a challenge page), so the JSON API returns HTML.
# The older public Max benefits site (run for Max by Swish) serves the same public catalog as plain HTML.
LEGACY_BASE = "https://max-hatavot.co.il"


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
            logger.warning("max JSON API failed (%s); trying the public legacy site %s", exc, LEGACY_BASE)
            try:
                legacy = self.fetch_legacy()
            except Exception as exc2:  # noqa: BLE001
                legacy = []
                logger.error("max legacy site failed: %s", exc2)
            if legacy:
                return ConnectorPayload(offers=legacy)
            logger.error("max connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=f"max API: {exc}; legacy site gave no offers")

    def fetch_legacy(self) -> list[RawOffer]:
        offers: list[RawOffer] = []
        seen: set[str] = set()

        def add(cid: str, title: str, desc: str, category: str | None, image: str | None) -> None:
            title = re.sub(r"\s+", " ", title).strip()
            if not cid or not title or cid in seen:
                return
            seen.add(cid)
            desc = re.sub(r"\s+", " ", desc or "").strip()
            merchant = re.split(r"\s[-–:|]\s", title, maxsplit=1)[0].strip() or title
            offers.append(RawOffer(
                club_id="max", external_id=f"legacy::{cid}", title=title[:220], description=(desc or title)[:500],
                raw_merchant_name=merchant[:120], category=category,
                requires_monthly_card_spend_nis=2000.0 if "פינוק" in title + desc else None,
                terms_raw=f"{title} {desc}"[:700], source_url=f"{LEGACY_BASE}/Business.aspx?catnumber={cid}", image_url=image,
            ))

        def collect(html: str, category: str | None) -> None:
            tree = LexborHTMLParser(html)
            # Style A (home / CategoryDetailsStyle): span.catogoryName + span.catogoryDescription
            for name in tree.css("span.catogoryName"):
                node = name.parent
                cid = ""
                for _ in range(4):
                    if node is None:
                        break
                    blob = (node.attributes.get("onclick") or "") + " " + "".join(
                        (a.attributes.get("onclick") or "") for a in node.css("a[onclick]"))
                    m = re.search(r"catnumber=(\d+)", blob)
                    if m:
                        cid = m.group(1)
                        break
                    node = node.parent
                if not cid:
                    continue
                d = node.css_first("span.catogoryDescription") if node is not None else None
                img = node.css_first("img") if node is not None else None
                add(cid, name.text(strip=True), d.text(strip=True) if d else "", category,
                    img.attributes.get("src") if img else None)
            # Style B (CaregoryDetails): a#..._CategoryName href=Business.aspx?catnumber=N
            for a in tree.css('a[id$="_CategoryName"]'):
                m = re.search(r"catnumber=(\d+)", a.attributes.get("href") or "")
                if not m:
                    continue
                box = a.parent
                for _ in range(4):
                    if box is None or box.css_first('span[id$="_CategoryText"]'):
                        break
                    box = box.parent
                d = box.css_first('span[id$="_CategoryText"]') if box is not None else None
                img = box.css_first("img") if box is not None else None
                add(m.group(1), a.text(strip=True), d.text(strip=True) if d else "", category,
                    img.attributes.get("src") if img else None)

        with self.make_http_client(timeout=30.0) as client:
            home = client.get(f"{LEGACY_BASE}/HomePage.aspx")
            home.raise_for_status()
            collect(home.text, None)
            menu = re.findall(
                r'CategoryNumber" id="[^"]*" value="(\d+)".*?CategoryDesign" id="[^"]*" value="([^"]*)"', home.text, re.S)
            names = re.findall(r'class="MenuCategoryName"[^>]*>([^<]*)</a>', home.text)
            for idx, (cid, design) in enumerate(menu):
                if not design.endswith(".aspx"):
                    continue
                time.sleep(1.0)
                try:
                    r = client.get(f"{LEGACY_BASE}/{design}", params={"CatOrder": cid})
                    if r.status_code == 200:
                        collect(r.text, names[idx].strip() if idx < len(names) else None)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("max legacy category %s error: %s", cid, exc)
        logger.info("[max] legacy public site: %d offers", len(offers))
        return offers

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
