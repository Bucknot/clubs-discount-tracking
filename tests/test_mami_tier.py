"""Mami membership tier (regular vs Plus) and the Mami Card accrual recommendation."""
from __future__ import annotations

from pathlib import Path

from clubs_discount_tracking.db.connection import init_db
from clubs_discount_tracking.db.repository import Repository
from clubs_discount_tracking.models import BenefitType, RawOffer
from clubs_discount_tracking.normalization.entity_resolver import EntityResolver
from clubs_discount_tracking.search.engine import SearchEngine, is_mami_plus_exclusive

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"
DELTA_TERMS = (
    "למימוש באתר בלבד | תקף באתר בלבד, ללא כפל קופונים, לא כולל מוצרים המסומנים בSALE ו OUTLET | "
    "בתוקף עד ה- 31.12.26 | מנגנון התגמול במותג זה נמצא בתהליך הטמעה ויהיה זמין בהמשך | צבירה: 6% צבירה באשראי מאמי"
)


def _db():
    conn = init_db(":memory:")
    repo = Repository(conn)
    repo.load_rules_dir(RULES_DIR)
    resolver = EntityResolver(conn)
    repo.upsert_offers(
        "mami",
        [
            RawOffer(club_id="mami", external_id="campaign::delta10", title="10% הנחה אקסטרה באתר - Delta",
                     raw_merchant_name="Delta", benefit_type=BenefitType.PERCENT_DISCOUNT, discount_percent=10.0,
                     double_discount_allowed=False, terms_raw=DELTA_TERMS,
                     source_url="https://www.hi-mami.com/brands/Delta?campaignId=x"),
            RawOffer(club_id="mami", external_id="accrual::delta::6",
                     title="6% צבירת Mami Money ב-Delta בתשלום בכרטיס Mami Card", raw_merchant_name="Delta",
                     benefit_type=BenefitType.CASHBACK, discount_percent=6.0,
                     terms_raw="צבירת Mami Money בשיעור 6% בתשלום בכרטיס Mami Card (חברות מאמי plus המחזיקות Mami Card בתוקף, לפי תקנון ...). צבירה ברכישה באתר דלתא.",
                     source_url="https://www.hi-mami.com/brands/Delta"),
            RawOffer(club_id="mami", external_id="campaign::promise50", title="שובר מתנה ₪50 למימוש באתר - PROMISE",
                     raw_merchant_name="PROMISE", terms_raw="בלעדי לחברות מאמי plus. | שובר מתנה בשווי ₪50",
                     cities=["תל אביב"], source_url="https://www.hi-mami.com/brands/promise?campaignId=y"),
            RawOffer(club_id="mami", external_id="campaign::promise10", title="10% הנחה אקסטרה על כל האתר - PROMISE",
                     raw_merchant_name="PROMISE", benefit_type=BenefitType.PERCENT_DISCOUNT, discount_percent=10.0,
                     cities=["תל אביב"], source_url="https://www.hi-mami.com/brands/promise?campaignId=z"),
        ],
        resolver,
    )
    repo.set_wallet_profile(["mami"])
    return conn, repo


def test_plus_detection_ignores_accrual_terms_that_mention_plus():
    assert is_mami_plus_exclusive("mami", "campaign::a", "x", "בלעדי לחברות מאמי plus. | ...")
    assert is_mami_plus_exclusive("mami", "campaign::b", "x", "בלעדי ללקוחות מאמי פלוס")
    assert not is_mami_plus_exclusive("mami", "accrual::delta::6", "6% צבירת Mami Money", "חברות מאמי plus המחזיקות Mami Card")
    assert not is_mami_plus_exclusive("mami", "campaign::c", "מארז 5 חבילות קפלוסות", "")
    assert not is_mami_plus_exclusive("cal", "x", "בלעדי למאמי plus", "")


def test_wallet_settings_default_regular_and_persist():
    conn, repo = _db()
    assert repo.get_wallet_profile()["settings"] == {"mami_tier": "regular", "mami_card": True}
    out = repo.set_wallet_profile(None, settings={"mami_tier": "plus"})
    assert out["club_ids"] == ["mami"] and out["settings"]["mami_tier"] == "plus"
    out = repo.set_wallet_profile(None, settings={"mami_card": False})
    assert out["settings"] == {"mami_tier": "plus", "mami_card": False}
    conn.close()


def test_regular_tier_hides_plus_exclusive_everywhere_but_keeps_them_stored():
    conn, repo = _db()
    eng = SearchEngine(conn, embedder=None)
    cmp_ = eng.compare_merchant("PROMISE")
    titles = [d["title"] for d in cmp_["my_wallet_deals"]]
    assert titles and not any("שובר מתנה" in t for t in titles)
    assert not any(d.mami_plus_exclusive for d in eng.search_benefits("PROMISE", limit=20))
    assert not any(d.mami_plus_exclusive for d in eng.find_city_benefits("תל אביב", limit=20))
    assert conn.execute("SELECT COUNT(*) FROM offers WHERE external_id='campaign::promise50' AND is_active=1").fetchone()[0] == 1

    repo.set_wallet_profile(None, settings={"mami_tier": "plus"})
    titles = [d["title"] for d in eng.compare_merchant("PROMISE")["my_wallet_deals"]]
    assert any("שובר מתנה" in t for t in titles)
    assert any(d.mami_plus_exclusive for d in eng.find_city_benefits("תל אביב", limit=20))
    conn.close()


def test_delta_recommends_mami_card_stacked_with_discount_and_caveat():
    conn, _ = _db()
    res = SearchEngine(conn, embedder=None).compare_merchant("דלתא", purchase_amount_nis=500)
    assert res["mami_tier"] == "regular"
    deals = res["my_wallet_deals"]
    assert {d["discount_percent"] for d in deals} == {10.0, 6.0}
    assert [d["requires_mami_card"] for d in deals if d["discount_percent"] == 6.0] == [True]
    rec = res["mami_card_recommendation"]
    assert rec["pay_with"] == "Mami Card" and rec["accrual_percent"] == 6.0
    assert rec["stacked_with_discount"]["effective_discount_percent"] == 10.0
    assert rec["combined_effective_percent"] == 15.4
    assert rec["estimated_accrual_nis"] == 27.0 and rec["estimated_total_benefit_nis"] == 77.0
    assert "בתהליך הטמעה" in rec["caveat"]
    assert "Mami Card" in rec["message_he"]
    conn.close()


def test_no_card_recommendation_when_card_not_held():
    conn, repo = _db()
    repo.set_wallet_profile(None, settings={"mami_card": False})
    res = SearchEngine(conn, embedder=None).compare_merchant("דלתא")
    assert res["mami_card_recommendation"] is None
    conn.close()
