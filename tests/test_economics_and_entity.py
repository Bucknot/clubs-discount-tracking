from __future__ import annotations

from pathlib import Path

from clubs_discount_tracking.db.connection import init_db
from clubs_discount_tracking.db.repository import Repository
from clubs_discount_tracking.models import BenefitType
from clubs_discount_tracking.normalization.economics import compute_effective_savings
from clubs_discount_tracking.normalization.entity_resolver import EntityResolver

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"


def test_economics_min_spend_and_effective_pct():
    below = compute_effective_savings(
        benefit_type=BenefitType.FIXED_AMOUNT_OFF.value,
        discount_amount_nis=30.0,
        min_spend_nis=150.0,
        purchase_amount_nis=100.0,
    )
    assert below.eligible is False
    assert below.estimated_savings_nis == 0.0

    above = compute_effective_savings(
        benefit_type=BenefitType.FIXED_AMOUNT_OFF.value,
        discount_amount_nis=30.0,
        min_spend_nis=150.0,
        purchase_amount_nis=200.0,
    )
    assert above.eligible is True
    assert above.estimated_savings_nis == 30.0
    assert above.effective_discount_percent == 15.0
    assert above.effective_final_price_nis == 170.0


def test_economics_giftcard_load_cap():
    score = compute_effective_savings(
        benefit_type=BenefitType.GIFTCARD_LOAD_DISCOUNT.value,
        discount_percent=30.0,
        monthly_cap_nis=1000.0,
        purchase_amount_nis=1500.0,
    )
    # 30% of 1000 cap = 300 NIS saved on a 1500 NIS basket => 20.0% effective
    assert score.estimated_savings_nis == 300.0
    assert score.effective_discount_percent == 20.0
    assert any("capped" in w.lower() for w in score.warnings)


def test_entity_resolver_domain_and_bilingual_aliases():
    conn = init_db(":memory:")
    repo = Repository(conn)
    repo.load_rules_dir(RULES_DIR)
    resolver = EntityResolver(conn)

    # Curated bilingual lookup
    assert resolver.resolve_query("Castro")[0][0] == "castro"
    assert resolver.resolve_query("קסטרו")[0][0] == "castro"
    assert resolver.resolve_query("מקדונלד'ס")[0][0] == "mcdonalds"
    assert resolver.resolve_query("Super-Pharm")[0][0] == "super_pharm"

    # Domain join across different spellings
    mid = resolver.resolve_or_create(
        "רשת קסטרו אופנה החדשה",
        website_url="https://www.castro.com/sale",
        search_words=["קסטרו מן, castro men"],
    )
    assert mid == "castro"
    assert resolver.resolve_query("castro men")[0][0] == "castro"
    # Conceptual multi-word item queries must NOT false-match short brand names (e.g. 'coffee and pastry' -> 'golf')
    assert resolver.resolve_query("coffee and pastry") == []
    assert resolver.resolve_query("family pizza deal") == []
    conn.close()
