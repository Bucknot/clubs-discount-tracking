from __future__ import annotations

import html
import logging
import re

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import RawOffer, SyncStatus

logger = logging.getLogger(__name__)

YOTER_API_URL = "https://yoter.co.il/wp-json/wp/v2/sale"


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = LexborHTMLParser(raw).text(separator=" ", strip=True)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


class YoterConnector(BaseConnector):
    """Tier 1 Public WordPress REST API connector for Moadon Yoter (IDF mandatory soldiers)."""

    connector_id = "yoter"
    club_id = "yoter"
    tier = 1
    requires_auth = False

    def fetch(self, *, max_pages: int = 10, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        try:
            with self.make_http_client(timeout=timeout) as client:
                page = 1
                while page <= max_pages:
                    resp = client.get(YOTER_API_URL, params={"per_page": 100, "page": page})
                    if resp.status_code == 400:
                        break
                    resp.raise_for_status()
                    items = resp.json()
                    if not isinstance(items, list) or not items:
                        break
                    offers.extend(self.parse_items(items))
                    total_pages = int(resp.headers.get("X-WP-TotalPages", "1"))
                    if page >= total_pages:
                        break
                    page += 1
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("yoter connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_items(items: list[dict]) -> list[RawOffer]:
        parsed: list[RawOffer] = []
        for item in items:
            ext_id = str(item.get("id", ""))
            title = _strip_html((item.get("title") or {}).get("rendered", ""))
            if not ext_id or not title:
                continue
            excerpt = _strip_html((item.get("excerpt") or {}).get("rendered", ""))
            content = _strip_html((item.get("content") or {}).get("rendered", ""))
            desc = excerpt or content[:400]
            link = item.get("link") or f"https://yoter.co.il/?p={ext_id}"
            # Heuristic merchant name: part before '-' or ':' if present
            merchant = re.split(r"\s[-–:|]\s", title, maxsplit=1)[0].strip()
            parsed.append(
                RawOffer(
                    club_id="yoter",
                    external_id=ext_id,
                    title=title,
                    description=desc[:600],
                    raw_merchant_name=merchant,
                    terms_raw=content[:800],
                    source_url=link,
                )
            )
        return parsed
