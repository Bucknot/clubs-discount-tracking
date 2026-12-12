from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
import httpx

from clubs_discount_tracking.models import RawInstrument, RawInstrumentMerchant, RawOffer, SyncStatus

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "he-IL,he;q=0.9,en-US;q=0.8,en;q=0.7",
}


@dataclass
class ConnectorPayload:
    offers: list[RawOffer] = field(default_factory=list)
    instrument_merchants: dict[str, list[RawInstrumentMerchant]] = field(default_factory=dict)
    # Instruments whose discount % was read from the issuer this run (created/updated as verified)
    instruments: list[RawInstrument] = field(default_factory=list)
    # If set, instruments with this id prefix that are absent from instruments were retired by the issuer
    instrument_family_prefix: str | None = None
    status: SyncStatus = SyncStatus.SUCCESS
    error_message: str | None = None
    partial: bool = False  # not a full snapshot: do not deactivate offers missing from it
    # For partial payloads: external_ids it is authoritative for; offers in scope but absent are deactivated.
    scope: Callable[[str], bool] | None = None


class BaseConnector(ABC):
    """Base contract for all club data connectors."""

    connector_id: str
    club_id: str
    tier: int = 2  # 1=JSON API, 2=SSR/Sitemap, 3=Authenticated Playwright
    requires_auth: bool = False

    def make_http_client(self, timeout: float = 20.0) -> httpx.Client:
        return httpx.Client(
            headers=DEFAULT_HEADERS,
            follow_redirects=True,
            timeout=timeout,
            http2=False,
        )

    @abstractmethod
    def fetch(self, *, max_pages: int = 60, timeout: float = 20.0) -> ConnectorPayload:
        """Fetch raw offers and/or multi-brand instrument merchants for this club."""
        raise NotImplementedError

    def on_upsert_committed(self) -> None:
        """Optional hook called only after fetched offers have been committed to SQLite."""
        return None
