from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from pydantic import BaseModel, Field


class BenefitType(StrEnum):
    PERCENT_DISCOUNT = "percent_discount"
    FIXED_AMOUNT_OFF = "fixed_amount_off"
    FIXED_PRICE = "fixed_price"
    BOGO_1_PLUS_1 = "bogo_1_plus_1"
    GIFTCARD_LOAD_DISCOUNT = "giftcard_load_discount"
    CASHBACK = "cashback"
    STANDING_BILLING_DISCOUNT = "standing_billing_discount"
    VOUCHER = "voucher"
    FREE_PERK = "free_perk"


class Channel(StrEnum):
    IN_STORE = "in_store"
    ONLINE = "online"
    BOTH = "both"


class SyncStatus(StrEnum):
    SUCCESS = "success"
    QUARANTINED = "quarantined"
    AUTH_EXPIRED = "auth_expired"
    BLOCKED = "blocked"
    ERROR = "error"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RawOffer(BaseModel):
    club_id: str
    external_id: str
    title: str
    description: str = ""
    raw_merchant_name: str | None = None
    website_url: str | None = None
    category: str | None = None
    benefit_type: BenefitType | None = None
    original_price_nis: float | None = None
    club_price_nis: float | None = None
    discount_percent: float | None = None
    discount_amount_nis: float | None = None
    min_spend_nis: float | None = None
    max_discount_nis: float | None = None
    requires_monthly_card_spend_nis: float | None = None
    double_discount_allowed: bool | None = None
    channel: Channel | None = None
    cities: list[str] = Field(default_factory=list)
    search_words: list[str] = Field(default_factory=list)
    terms_raw: str = ""
    source_url: str
    image_url: str | None = None
    expires_at: str | None = None


class RawInstrumentMerchant(BaseModel):
    instrument_id: str
    raw_merchant_name: str
    website_url: str | None = None
    category: str | None = None
    description: str = ""
    limitations: str = ""
    is_online: bool = False
    online_limitations: str = ""
    cities: list[str] = Field(default_factory=list)
    search_words: list[str] = Field(default_factory=list)
    branch_count: int | None = None
    # URL of the issuer's own published list/page that names this merchant. Links without it are discarded.
    source_url: str | None = None


class RawInstrument(BaseModel):
    """A multi-brand instrument whose discount was READ from the issuer (page/API), not hand-entered."""

    instrument_id: str
    club_id: str
    discount_percent: float
    # URL/API the percent was read from (required: no source -> not verified)
    source_url: str
    name_he: str | None = None
    name_en: str | None = None
    monthly_load_cap_nis: float | None = None
    per_tx_cap_nis: float | None = None
    channel: str | None = None
    terms_summary: str | None = None
    note: str = ""


class EffectiveDealScore(BaseModel):
    eligible: bool = True
    ineligible_reason: str | None = None
    effective_discount_percent: float = 0.0
    estimated_savings_nis: float | None = None
    effective_final_price_nis: float | None = None
    rank_score: float = 0.0
    warnings: list[str] = Field(default_factory=list)
    explanation: str = ""


class DealResult(BaseModel):
    kind: str  # "direct_offer" | "multi_brand_instrument"
    id: str
    club_id: str
    club_name_en: str
    club_name_he: str
    title: str
    merchant_id: str | None = None
    merchant_name_he: str | None = None
    merchant_name_en: str | None = None
    benefit_type: str
    channel: str
    original_price_nis: float | None = None
    club_price_nis: float | None = None
    discount_percent: float | None = None
    discount_amount_nis: float | None = None
    min_spend_nis: float | None = None
    max_discount_nis: float | None = None
    double_discount_allowed: bool | None = None
    cities: list[str] = Field(default_factory=list)
    terms_summary: str = ""
    source_url: str
    last_seen_at: str
    is_stale: bool = False
    in_user_wallet: bool = True
    economics: EffectiveDealScore
    search_score: float = 0.0
    # Multi-brand instruments only: discount_percent is an estimate (not read live from the issuer)
    is_estimate: bool = False
    estimate_note: str = ""
    # Multi-brand instruments only: issuer page that lists this merchant as accepting the instrument
    acceptance_source_url: str = ""
    # Multi-brand instruments only: where the percent was read from + when (None -> hand-entered estimate)
    discount_source_url: str = ""
    discount_verified_at: str | None = None
    # Mami: offer is exclusive to Mami Plus members ("בלעדי למאמי plus"); hidden when the wallet's mami_tier is regular
    mami_plus_exclusive: bool = False
    # Mami: Mami Money accrual earned by paying with the Mami Card
    requires_mami_card: bool = False
