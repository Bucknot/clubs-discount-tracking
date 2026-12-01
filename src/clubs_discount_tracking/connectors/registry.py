from __future__ import annotations

from clubs_discount_tracking.auth.vault import AuthVault
from clubs_discount_tracking.connectors.auth_base import BaseAuthenticatedConnector
from clubs_discount_tracking.connectors.auth_clubs import (
    AmexAuthConnector,
    AshmoretAuthConnector,
    BehatsdaaAuthConnector,
    BeyahadAuthConnector,
    BituachYashirAuthConnector,
    ExtraMembersAuthConnector,
    FibiBeyondAuthConnector,
    HTZoneAuthConnector,
    HvrAuthConnector,
    IStudentAuthConnector,
    KranotAuthConnector,
    MamiAuthConnector,
    MenoraPlusAuthConnector,
    PoalimWonderAuthConnector,
    TmuraAuthConnector,
    YachadAuthConnector,
)
from clubs_discount_tracking.connectors.baligam import BaligamConnector
from clubs_discount_tracking.connectors.base import BaseConnector
from clubs_discount_tracking.connectors.cal_diners import CalStoreConnector, DinersStoreConnector
from clubs_discount_tracking.connectors.harel_time import HarelTimeConnector
from clubs_discount_tracking.connectors.hot_club import HotClubConnector
from clubs_discount_tracking.connectors.htzone import HTZonePublicConnector
from clubs_discount_tracking.connectors.hvr_public import HvrPublicConnector
from clubs_discount_tracking.connectors.isracard import IsracardConnector
from clubs_discount_tracking.connectors.leumi_goodys import LeumiGoodysConnector
from clubs_discount_tracking.connectors.mami import MamiPublicConnector
from clubs_discount_tracking.connectors.max_hatavot import MaxHatavotConnector
from clubs_discount_tracking.connectors.mizrahi_tefahot import MizrahiTefahotConnector
from clubs_discount_tracking.connectors.myofer import MyOferConnector
from clubs_discount_tracking.connectors.paisplus import PaisPlusConnector
from clubs_discount_tracking.connectors.poalim_wonder import PoalimWonderPublicConnector
from clubs_discount_tracking.connectors.powercard import PowerCardConnector
from clubs_discount_tracking.connectors.tovplus import TovPlusConnector
from clubs_discount_tracking.connectors.yoter import YoterConnector
from clubs_discount_tracking.connectors.yours import YoursConnector

PUBLIC_CONNECTOR_CLASSES: list[type[BaseConnector]] = [
    # Tier 1: Direct Public JSON / REST APIs (also seeds merchant domains & search_words first!)
    HvrPublicConnector,
    YoterConnector,
    LeumiGoodysConnector,
    HarelTimeConnector,
    # Tier 2: Public Sitemap / SSR Portals
    MizrahiTefahotConnector,
    PowerCardConnector,
    PoalimWonderPublicConnector,
    MamiPublicConnector,
    PaisPlusConnector,
    YoursConnector,
    MyOferConnector,
    BaligamConnector,
    CalStoreConnector,
    DinersStoreConnector,
    IsracardConnector,
    MaxHatavotConnector,
    HotClubConnector,
    HTZonePublicConnector,
    TovPlusConnector,
]

AUTH_CONNECTOR_CLASSES: list[type[BaseAuthenticatedConnector]] = [
    # Priority user clubs first
    BehatsdaaAuthConnector,
    HTZoneAuthConnector,
    BituachYashirAuthConnector,
    MamiAuthConnector,
    # Israeli Banks & Amex
    PoalimWonderAuthConnector,
    FibiBeyondAuthConnector,
    AmexAuthConnector,
    # Additional closed union, student, military & insurance clubs
    BeyahadAuthConnector,
    HvrAuthConnector,
    AshmoretAuthConnector,
    KranotAuthConnector,
    ExtraMembersAuthConnector,
    YachadAuthConnector,
    TmuraAuthConnector,
    IStudentAuthConnector,
    MenoraPlusAuthConnector,
]


def get_auth_connector(club_id: str, vault: AuthVault) -> BaseAuthenticatedConnector | None:
    target = club_id.strip().lower()
    for cls in AUTH_CONNECTOR_CLASSES:
        if cls.club_id == target or cls.connector_id == target:
            return cls(vault=vault)
    return None


def build_connectors(
    vault: AuthVault | None = None,
    *,
    include_public: bool = True,
    include_auth: bool = True,
    only_configured_auth: bool = True,
    filter_ids: list[str] | None = None,
) -> list[BaseConnector]:
    selected: list[BaseConnector] = []
    wanted = {x.strip().lower() for x in filter_ids if x.strip()} if filter_ids else None

    configured_auth_clubs: set[str] = set()
    if include_auth and vault is not None:
        configured_auth_clubs = {r["club_id"] for r in vault.list_status()}

    if include_public:
        for cls in PUBLIC_CONNECTOR_CLASSES:
            if wanted and cls.connector_id not in wanted and cls.club_id not in wanted:
                continue
            # Skip htzone_public when htzone_auth is configured (prevents 8 homepage banners wiping auth offers)
            if cls.connector_id == "htzone_public" and "htzone" in configured_auth_clubs and (wanted is None or "htzone_public" not in wanted):
                continue
            selected.append(cls())

    if include_auth and vault is not None:
        configured_clubs = configured_auth_clubs if only_configured_auth else None
        for cls in AUTH_CONNECTOR_CLASSES:
            if wanted and cls.connector_id not in wanted and cls.club_id not in wanted:
                continue
            if configured_clubs is not None and cls.club_id not in configured_clubs and wanted is None:
                continue
            selected.append(cls(vault=vault))

    selected.sort(key=lambda c: c.tier)
    return selected
