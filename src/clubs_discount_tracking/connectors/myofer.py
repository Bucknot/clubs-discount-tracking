from __future__ import annotations

import logging
import re

from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import Channel, RawOffer, SyncStatus

logger = logging.getLogger(__name__)

MYOFER_SITEMAP = "https://www.myofer.co.il/sitemap.xml"


class MyOferConnector(BaseConnector):
    """
    Tier 2 Public Sitemap + SSR connector for My Ofer (Ofer Malls Club).
    Sorts `/deals/<id>` URLs by newest deal ID descending so each nightly sync
    captures the freshest in-mall coupons, dining deals, and store vouchers.
    """

    connector_id = "myofer"
    club_id = "myofer"
    tier = 2
    requires_auth = False

    def fetch(self, *, max_pages: int = 40, timeout: float = 20.0) -> ConnectorPayload:
        offers: list[RawOffer] = []
        try:
            with self.make_http_client(timeout=timeout) as client:
                sm = client.get(MYOFER_SITEMAP)
                sm.raise_for_status()
                deal_pairs: list[tuple[int, str]] = []
                for u in re.findall(r"<loc>(.*?)</loc>", sm.text):
                    m = re.search(r"/deals/(\d+)", u)
                    if m:
                        deal_pairs.append((int(m.group(1)), u))
                # Newest deal IDs first
                deal_pairs.sort(key=lambda x: x[0], reverse=True)

                for deal_id, url in deal_pairs[:max_pages]:
                    try:
                        r = client.get(url)
                        if r.status_code != 200:
                            continue
                        offer = self.parse_deal_html(r.text, str(deal_id), url)
                        if offer is not None:
                            offers.append(offer)
                    except Exception as page_exc:
                        logger.debug("myofer deal %s error: %s", url, page_exc)
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("myofer connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_deal_html(html_text: str, deal_id: str, url: str) -> RawOffer | None:
        tree = LexborHTMLParser(html_text)
        t_node = tree.css_first("title")
        title = re.sub(r"\s+", " ", t_node.text(strip=True)).strip() if t_node else ""
        # Drop generic site-level fallback titles
        if not title or len(title) < 5 or "MY OFER" in title.upper():
            return None

        meta = tree.css_first('meta[name="description"]')
        desc = re.sub(r"\s+", " ", (meta.attributes.get("content") or "")).strip() if meta else ""

        clean_head = re.split(r"\s+(?:ב-?₪|החל\s*מ-?₪|\d+\s*(?:₪|ש\"ח|%))", title, maxsplit=1)[0].strip()
        m_chain = re.search(r"(?:ברשת|בסניפי|ב-)\s*([^\-–|]{2,40})", clean_head)
        merchant = m_chain.group(1).strip() if m_chain else (re.split(r"\s[-–:|]\s", clean_head, 1)[0].strip() or clean_head)

        return RawOffer(
            club_id="myofer",
            external_id=deal_id,
            title=title[:220],
            description=desc[:500],
            raw_merchant_name=merchant[:120],
            channel=Channel.IN_STORE,
            terms_raw=f"הטבת מועדון קניוני עופר (My Ofer): {title} {desc}"[:700],
            source_url=url,
        )
