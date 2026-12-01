"""Tier 1 public JSON connector for Tov+ (Israeli Civil Servants Club — tovplus.org.il).

Runs on the same public `window.__PRELOADED_STATE__` + `POST /category/{cid}` JSON platform
as Leumi Bonus and Zman Harel (88 public categories, zero login required).
"""
from __future__ import annotations

import json
import logging
import re

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.connectors.leumi_goodys import LeumiGoodysConnector, _flatten_categories
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)

TOVPLUS_BASE = "https://www.tovplus.org.il"
_PRELOADED_RE = re.compile(r"window\.__PRELOADED_STATE__\s*=\s*(\{.*?\});?\s*</script>", re.S)
_CSRF_RE = re.compile(r'csrf-token"\s+content="([^"]+)"')


class TovPlusConnector(BaseConnector):
    """Tier 1 Public JSON API connector for Tov+ (Israeli Civil Servants Club)."""

    connector_id = "tovplus"
    club_id = "tovplus"
    tier = 1
    requires_auth = False

    def fetch(self, *, max_pages: int = 10, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        seen_ids: set[str] = set()
        try:
            with self.make_http_client(timeout=timeout) as client:
                home = client.get(TOVPLUS_BASE + "/")
                home.raise_for_status()
                html_text = home.text

                m_state = _PRELOADED_RE.search(html_text)
                if not m_state:
                    return ConnectorPayload(
                        status=SyncStatus.ERROR,
                        error_message="tovplus.org.il missing window.__PRELOADED_STATE__",
                    )
                state = json.loads(m_state.group(1))
                config = state.get("config") or {}
                categories = _flatten_categories(config.get("categories"))

                m_csrf = _CSRF_RE.search(html_text)
                post_headers = {
                    "Accept": "application/json, text/plain, */*",
                    "X-Requested-With": "XMLHttpRequest",
                }
                if m_csrf:
                    post_headers["X-CSRF-TOKEN"] = m_csrf.group(1)

                for cid, cat_name in categories:
                    for page_num in range(1, max_pages + 1):
                        resp = client.post(
                            f"{TOVPLUS_BASE}/category/{cid}",
                            json={"page": page_num},
                            headers=post_headers,
                        )
                        if resp.status_code >= 400:
                            break
                        try:
                            data = resp.json()
                        except ValueError:
                            break
                        if not isinstance(data, dict) or data.get("status_code") != 0:
                            break
                        products = data.get("products") or data.get("items") or []
                        if not products:
                            break
                        eff_cat = str(data.get("category_name") or cat_name or "").strip() or None
                        for prod in products:
                            offer = LeumiGoodysConnector.parse_product(
                                prod,
                                category=eff_cat,
                                club_id="tovplus",
                                base_url=TOVPLUS_BASE,
                            )
                            if offer and offer.external_id not in seen_ids:
                                seen_ids.add(offer.external_id)
                                offers.append(offer)
                        if data.get("has_more") != "Y":
                            break

            logger.info("[tovplus] fetched %d unique public offers across %d categories", len(offers), len(categories))
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("tovplus connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))
