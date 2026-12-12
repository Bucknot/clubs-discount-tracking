from __future__ import annotations

import json
import logging
from collections import defaultdict

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import RawInstrumentMerchant, SyncStatus

logger = logging.getLogger(__name__)

HVR_TEAMIM_URL = "https://www.hvr.co.il/bs2/datasets/teamimcard_branches.json"
HVR_GIFTCARD_URL = "https://www.hvr.co.il/bs2/datasets/giftcard.json"


class HvrPublicConnector(BaseConnector):
    """
    Tier 1 Public JSON connector for Hever (hvr.co.il):
      - Hever Teamim (Blue card, ~30% off across 1,600+ restaurant branches)
      - Hever Giftcard (Yellow card, ~20-30% off across 340+ retail brands)
    Also seeds rich `website` domains and `search_words` into the global merchant graph.
    """

    connector_id = "hvr_public"
    club_id = "hvr"
    tier = 1
    requires_auth = False

    def fetch(self, *, max_pages: int = 60, timeout: float = 20.0) -> ConnectorPayload:
        payload = ConnectorPayload()
        try:
            with self.make_http_client(timeout=timeout) as client:
                # 1. Hever Teamim (Blue Card - Restaurants/Cafes)
                r_teamim = client.get(HVR_TEAMIM_URL)
                r_teamim.raise_for_status()
                teamim_data = json.loads(r_teamim.text.lstrip("\ufeff"))
                branches = teamim_data.get("branch", []) if isinstance(teamim_data, dict) else []
                payload.instrument_merchants["hvr_teamim_blue"] = self.parse_teamim_branches(branches)

                # 2. Hever Giftcard (Yellow Card - Retail Brands)
                r_gift = client.get(HVR_GIFTCARD_URL)
                r_gift.raise_for_status()
                gift_data = json.loads(r_gift.text.lstrip("\ufeff"))
                if isinstance(gift_data, list):
                    payload.instrument_merchants["hvr_giftcard_yellow"] = self.parse_giftcards(gift_data)

            return payload
        except Exception as exc:
            logger.error("hvr_public failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def parse_teamim_branches(branches: list[dict]) -> list[RawInstrumentMerchant]:
        grouped: dict[str, dict] = defaultdict(
            lambda: {
                "name": "",
                "website": None,
                "category": None,
                "desc": "",
                "limitations": set(),
                "cities": set(),
                "search_words": set(),
                "count": 0,
                "delivery": False,
            }
        )
        for b in branches:
            name = (b.get("name") or "").strip()
            if not name:
                continue
            key = name.lower()
            entry = grouped[key]
            entry["name"] = entry["name"] or name
            entry["count"] += 1
            if b.get("website") and not entry["website"]:
                entry["website"] = str(b["website"]).strip()
            if b.get("category") and not entry["category"]:
                entry["category"] = str(b["category"]).strip()
            if b.get("desc") and not entry["desc"]:
                entry["desc"] = str(b["desc"]).strip()
            if b.get("city"):
                entry["cities"].add(str(b["city"]).strip())
            if b.get("limitations"):
                entry["limitations"].add(str(b["limitations"]).strip())
            if b.get("search_words"):
                entry["search_words"].add(str(b["search_words"]).strip())
            if str(b.get("delivery", "")).strip() in ("1", "true", "True", "כן"):
                entry["delivery"] = True

        results: list[RawInstrumentMerchant] = []
        for entry in grouped.values():
            results.append(
                RawInstrumentMerchant(
                    instrument_id="hvr_teamim_blue",
                    source_url=HVR_TEAMIM_URL,
                    raw_merchant_name=entry["name"],
                    website_url=entry["website"],
                    category=entry["category"] or "dining",
                    description=entry["desc"],
                    limitations=" ; ".join(sorted(entry["limitations"]))[:300],
                    is_online=entry["delivery"],
                    cities=sorted(entry["cities"]),
                    search_words=sorted(entry["search_words"]),
                    branch_count=entry["count"],
                )
            )
        return results

    @staticmethod
    def parse_giftcards(items: list[dict]) -> list[RawInstrumentMerchant]:
        results: list[RawInstrumentMerchant] = []
        for item in items:
            name = (item.get("company") or "").strip()
            if not name:
                continue
            is_online = str(item.get("is_online", "")).strip() in ("1", "true", "True", "כן", "Y")
            sw = [str(item["search_words"]).strip()] if item.get("search_words") else []
            branch_qty = None
            if item.get("branch_qty") is not None:
                try:
                    branch_qty = int(item["branch_qty"])
                except (ValueError, TypeError):
                    pass
            results.append(
                RawInstrumentMerchant(
                    instrument_id="hvr_giftcard_yellow",
                    source_url=HVR_GIFTCARD_URL,
                    raw_merchant_name=name,
                    website_url=(item.get("website") or "").strip() or None,
                    category=(item.get("company_category") or "").strip() or None,
                    description=(item.get("company_desc") or "").strip(),
                    limitations=(item.get("limitations") or "").strip(),
                    is_online=is_online,
                    online_limitations=(item.get("online_limitations") or "").strip(),
                    search_words=sw,
                    branch_count=branch_qty,
                )
            )
        return results
