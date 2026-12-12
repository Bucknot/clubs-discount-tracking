"""Behatsdaa catalog crawler over the site's own JSON API (back.behatsdaa.org.il).

Flow: GetCategoryHeader (top-level tree) -> GetCategoryById (children of branch categories)
-> GetCategoryProducts (priced `variants` / `events` of leaf categories).

Requests are issued with `fetch` from inside the logged-in page so they carry the browser's
cookies, TLS fingerprint and Imperva state. The SPA's two custom headers are required;
without them the backend answers HTTP 500.
"""
from __future__ import annotations

import html
import json
import logging
import math
import os
import random
import re
import time
from typing import Any

from clubs_discount_tracking.models import BenefitType, Channel, RawOffer

logger = logging.getLogger(__name__)

API_BASE = "https://back.behatsdaa.org.il/api/"
SITE_BASE = "https://www.behatsdaa.org.il"
API_HEADERS = {"organizationid": "20", "native": "true", "accept": "application/json, text/plain, */*"}

# Non-catalog categories (membership card / credit-card pages) carry no priced items.
SKIP_CATEGORY_TYPES = {102}

_PRICE_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:₪|ש\"ח)")

_FETCH_JS = """
async ([paths, headers]) => {
  return await Promise.all(paths.map(async (p) => {
    try {
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), 30000);
      try {
        const r = await fetch(p, {credentials: 'include', headers, signal: ctl.signal});
        return [r.status, await r.text()];
      } finally { clearTimeout(timer); }
    } catch (e) { return [0, String(e)]; }
  }));
}
"""


def _clean_html(raw: str | None, limit: int = 700) -> str:
    if not raw:
        return ""
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", raw, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()[:limit]


_NO_EXPIRY = "2030-01-01"  # the site's "never expires" placeholder (the API also uses 0001-01-01 as 'none')


def _valid_date(value: str | None) -> str | None:
    """ISO date string if it is a real calendar date and not a placeholder."""
    if not value or len(value) < 10:
        return None
    try:
        year = int(value[:4])
    except ValueError:
        return None
    return value if 2000 <= year <= 2100 and value[:10] != _NO_EXPIRY else None


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def _price_from_text(text: str | None) -> float | None:
    m = _PRICE_RE.search(text or "")
    return _num(m.group(1).replace(",", "")) if m else None


def map_category(club_id: str, cat: dict[str, Any], top_name: str | None = None) -> list[RawOffer]:
    """Turn one GetCategoryProducts payload into offers (one per in-stock variant, or one per event page)."""
    cid = cat.get("categoryId")
    name = (cat.get("categoryName") or "").strip()
    if cid is None or not name or cat.get("categoryType") in SKIP_CATEGORY_TYPES:
        return []

    crumbs = cat.get("breadcrumbs") or []
    category = top_name or (crumbs[0].get("name") if crumbs and isinstance(crumbs[0], dict) else None)
    supplier = (cat.get("supplierName") or "").strip()
    if "לא פעיל" in supplier or "לא פעיל" in name:
        return []
    merchant = supplier or re.split(r"\s[-–:|]\s", name, maxsplit=1)[0].strip()
    base_desc = " ".join(
        p for p in (_clean_html(cat.get("shortDescription"), 300), _clean_html(cat.get("description"), 200)) if p
    )
    terms = " ".join(
        p for p in (_clean_html(cat.get("termsOfUse"), 400), _clean_html(cat.get("mustKnow"), 200), _clean_html(cat.get("remarks"), 200)) if p
    )[:700]
    cities = sorted({(loc.get("cityName") or "").strip() for loc in (cat.get("locations") or []) if isinstance(loc, dict)} - {""})[:12]
    source_url = f"{SITE_BASE}/category/productPage/{cid}"

    offers: list[RawOffer] = []
    seen: set[str] = set()
    for idx, var in enumerate(cat.get("variants") or []):
        if not isinstance(var, dict) or var.get("isEmpty"):
            continue
        price = _num(var.get("price"))
        face = _num(var.get("kupaPrice"))
        vname = (var.get("name") or "").strip()
        if price is None and face is None:
            continue
        discounted = price is not None and face is not None and face > price
        title = vname if (vname and name in vname) else f"{name} – {vname}" if vname else name
        ext = f"api::behatsdaa::{cid}::{var.get('barCode') or idx}"
        if ext in seen:
            continue
        seen.add(ext)
        low = f"{vname} {name}"
        offers.append(
            RawOffer(
                club_id=club_id,
                external_id=ext,
                title=title[:220],
                description=base_desc[:500],
                raw_merchant_name=merchant[:120],
                category=category,
                benefit_type=BenefitType.VOUCHER if "שובר" in low else (BenefitType.FIXED_PRICE if price is not None else None),
                original_price_nis=face if discounted else None,
                club_price_nis=price,
                discount_percent=round((face - price) / face * 100, 1) if discounted else None,
                discount_amount_nis=round(face - price, 2) if discounted else None,
                channel=Channel.ONLINE if "באתר" in low or "אונליין" in low else None,
                cities=cities,
                terms_raw=terms or title[:200],
                source_url=source_url,
                expires_at=_valid_date(var.get("endDate")) or _valid_date(var.get("expireDate")),
            )
        )

    events = [e for e in (cat.get("events") or []) if isinstance(e, dict)]
    if not offers and events:
        dates = sorted(d for d in (_valid_date(e.get("eventDate")) for e in events) if d)
        venues = sorted({(e.get("venueName") or "").strip() for e in events} - {""})
        desc = " ".join(p for p in (base_desc, f"אולמות: {', '.join(venues[:4])}" if venues else "") if p)
        offers.append(
            RawOffer(
                club_id=club_id,
                external_id=f"api::behatsdaa::{cid}",
                title=name[:220],
                description=desc[:500],
                raw_merchant_name=merchant[:120],
                category=category,
                club_price_nis=_price_from_text(cat.get("description")),
                cities=cities,
                terms_raw=terms or desc[:200],
                source_url=source_url,
                expires_at=dates[-1] if dates else None,
            )
        )
    return offers


class CatalogAuthError(Exception):
    """The session is no longer authenticated (or the API refused us)."""


def _call(page, paths: list[str]) -> list[tuple[int, Any]]:
    raw = page.evaluate(_FETCH_JS, [[API_BASE + p for p in paths], API_HEADERS])
    out: list[tuple[int, Any]] = []
    for status, text in raw:
        try:
            out.append((status, json.loads(text) if text[:1] in "{[" else None))
        except ValueError:
            out.append((status, None))
    return out


def _call_with_retry(page, paths: list[str]) -> list[tuple[int, Any]]:
    results = _call(page, paths)
    retry = [i for i, (st, _) in enumerate(results) if st in (0, 429, 502, 503)]
    if retry:
        page.wait_for_timeout(8000)
        for i, res in zip(retry, _call(page, [paths[i] for i in retry])):
            results[i] = res
    return results


def crawl_catalog(
    page,
    club_id: str,
    *,
    max_requests: int = 15000,
    concurrency: int = 4,
    known: dict[int, float] | None = None,
    refresh_days: int = 7,
    report: dict | None = None,
) -> list[RawOffer]:
    """Walk the member catalog. Raises CatalogAuthError if the session is not logged in.

    Full mode (`known` is None): fetch every leaf category.
    Incremental mode (`known` = {leaf_id: last_fetched_epoch}): always walk the branch tree (cheap,
    finds new categories) but fetch only leaves not seen before plus the stalest 1/`refresh_days`
    of the known ones, so every leaf is refreshed about once per `refresh_days`.

    `report` is filled with: complete (False if the crawl stopped early), leaves_seen (all leaf ids
    found in the tree), fetched ({leaf_id: epoch} of leaves read this run).
    """
    if report is None:
        report = {}
    report.update(complete=True, leaves_seen=set(), fetched={})

    (status, me), = _call(page, ["users/getCurrentUser"])
    if status in (401, 403) or not (isinstance(me, dict) and me.get("data")):
        raise CatalogAuthError("getCurrentUser returned no logged-in member")

    (status, tree), = _call(page, ["category/GetCategoryHeader"])
    if status != 200 or not isinstance(tree, dict) or not tree.get("data"):
        raise CatalogAuthError(f"GetCategoryHeader failed (HTTP {status})")

    refresh: set[int] = set()
    if known is not None:
        stalest = sorted(known, key=known.get)
        refresh = set(stalest[: math.ceil(len(stalest) / max(refresh_days, 1))])
        # Leaves never read (timestamp 0) always go first; optional cap keeps one night's Behatsdaa part bounded.
        cap = int(os.environ.get("CDT_BEHATSDAA_MAX_LEAVES", "0") or 0)
        if cap > 0:
            refresh = set(stalest[:cap])

    # queue items: (category_id, known_leaf, top_level_name)
    deadline = time.time() + float(os.environ.get('CDT_BEHATSDAA_MAX_SECONDS', '0') or 0) if os.environ.get('CDT_BEHATSDAA_MAX_SECONDS') else None
    queue: list[tuple[int, bool, str]] = []
    queued: set[int] = set()
    for top in tree["data"]:
        if top.get("categoryType") in SKIP_CATEGORY_TYPES:
            continue
        cid = top["categoryId"]
        queued.add(cid)
        queue.append((cid, bool(top.get("isLeaf")), (top.get("categoryName") or "").strip()))

    offers: list[RawOffer] = []
    seen_ext: set[str] = set()
    requests_made = 0
    skipped_leaves = 0
    while queue and requests_made < max_requests:
        if deadline is not None and time.time() > deadline:
            logger.warning('[%s] time budget reached after %d requests; stopping crawl early (partial)', club_id, requests_made)
            break
        batch: list[tuple[int, bool, str]] = []
        while queue and len(batch) < concurrency:
            item = queue.pop(0)
            cid, leaf, _ = item
            if leaf:
                report["leaves_seen"].add(cid)
                if known is not None and cid in known and cid not in refresh:
                    skipped_leaves += 1
                    continue
            batch.append(item)
        if not batch:
            continue
        paths = [
            f"category/{'GetCategoryProducts' if leaf else 'GetCategoryById'}?categoryId={cid}" for cid, leaf, _ in batch
        ]
        requests_made += len(paths)
        for (cid, leaf, top_name), (status, body) in zip(batch, _call_with_retry(page, paths)):
            if status in (401, 403):
                if not offers and not report["fetched"]:
                    raise CatalogAuthError(f"HTTP {status} from catalog API")
                logger.warning("[%s] session expired mid-crawl; returning %d offers collected so far", club_id, len(offers))
                report["complete"] = False
                return offers
            data = body.get("data") if isinstance(body, dict) else None
            if status != 200 or not isinstance(data, dict):
                logger.debug("[%s] category %s skipped (HTTP %s)", club_id, cid, status)
                report["complete"] = False  # unread category: its offers must not be deactivated
                continue
            subs = data.get("subCategories") or []
            if subs and not leaf:
                for s in subs:
                    sid = s.get("categoryId")
                    if sid is None or sid in queued or s.get("categoryType") in SKIP_CATEGORY_TYPES:
                        continue
                    queued.add(sid)
                    queue.append((sid, bool(s.get("isLeaf")), top_name))
            elif not leaf:
                queue.append((cid, True, top_name))  # branch without children: treat as a product page
            if leaf:
                report["fetched"][cid] = time.time()
            for o in map_category(club_id, data, top_name):
                if o.external_id not in seen_ext:
                    seen_ext.add(o.external_id)
                    offers.append(o)
        if (requests_made // concurrency) % 25 == 0:
            logger.info("[%s] crawl progress: %d requests, %d queued, %d offers", club_id, requests_made, len(queue), len(offers))
        page.wait_for_timeout(int(random.uniform(250, 700)))

    if queue:
        report["complete"] = False
        logger.warning("[%s] request cap %d reached with %d categories unvisited", club_id, max_requests, len(queue))
    logger.info(
        "[%s] catalog crawl: %d requests, %d offers, %d leaves fetched, %d known leaves skipped",
        club_id, requests_made, len(offers), len(report["fetched"]), skipped_leaves,
    )
    return offers
