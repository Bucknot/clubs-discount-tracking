from __future__ import annotations

from clubs_discount_tracking.models import BenefitType, Channel
from clubs_discount_tracking.normalization.hebrew import (
    expand_fts_tokens,
    extract_root_domain,
    normalize_merchant_key,
    normalize_text,
)
from clubs_discount_tracking.normalization.terms_parser import parse_hebrew_terms


def test_hebrew_normalization_variants():
    assert normalize_text("מקדונלד'ס") == "מקדונלדס"
    assert normalize_text("סופר-פארם") == "סופר פארם"
    assert normalize_text("McDonald's") == "mcdonalds"
    assert normalize_text("שָׁלוֹם") == "שלום"
    assert normalize_merchant_key("קסטרו ישראל בע\"מ") == "קסטרו"


def test_fts_prefix_expansion():
    expanded = expand_fts_tokens("בקסטרו")
    assert "בקסטרו" in expanded
    assert "קסטרו" in expanded


def test_extract_root_domain():
    assert extract_root_domain("https://www.castro.com/he/women") == "castro.com"
    assert extract_root_domain("shop.foxhome.co.il/deals") == "foxhome.co.il"
    assert extract_root_domain("https://www.facebook.com/castro") is None
    assert extract_root_domain("https://www.hvr.co.il/item") is None


def test_terms_parser_voucher_pair():
    p = parse_hebrew_terms(
        'שובר בשווי 100 ש"ח ב-79 ש"ח בלבד',
        'מימוש בסניפים בלבד, ללא כפל מבצעים, בתוקף עד 31.12.2026',
    )
    assert p.benefit_type == BenefitType.VOUCHER
    assert p.original_price_nis == 100.0
    assert p.club_price_nis == 79.0
    assert p.discount_amount_nis == 21.0
    assert p.discount_percent == 21.0
    assert p.channel == Channel.IN_STORE
    assert p.double_discount_allowed is False
    assert p.expires_at == "2026-12-31"


def test_terms_parser_reverse_voucher_pair():
    p = parse_hebrew_terms("רק 155 ₪ במקום 200 ₪ ברשת פוקס", "באתר בלבד, כולל כפל מבצעים")
    assert p.original_price_nis == 200.0
    assert p.club_price_nis == 155.0
    assert p.discount_percent == 22.5
    assert p.channel == Channel.ONLINE
    assert p.double_discount_allowed is True


def test_terms_parser_cal_glued_shekel_before_number():
    p = parse_hebrew_terms("פיצה האט - 3 פיצות משפחתיותב₪159במקום₪240.2")
    assert p.original_price_nis == 240.2
    assert p.club_price_nis == 159.0
    assert p.discount_amount_nis == 81.2
    assert p.discount_percent == 33.81

    p2 = parse_hebrew_terms("תו קנייה לרשת פאפא ג'ונסב₪84במקום₪100")
    assert p2.original_price_nis == 100.0
    assert p2.club_price_nis == 84.0
    assert p2.discount_percent == 16.0


def test_terms_parser_fixed_off_with_min_spend_and_card_threshold():
    p = parse_hebrew_terms(
        '30 ש"ח הנחה בקנייה מעל 150 ש"ח',
        'מותנה בהוצאה חודשית של 1,500 ש"ח בכרטיס',
    )
    assert p.benefit_type == BenefitType.FIXED_AMOUNT_OFF
    assert p.discount_amount_nis == 30.0
    assert p.min_spend_nis == 150.0
    assert p.requires_monthly_card_spend_nis == 1500.0


def test_terms_parser_bogo_and_standing():
    bogo = parse_hebrew_terms("כרטיס קולנוע 1+1 בסינמה סיטי")
    assert bogo.benefit_type == BenefitType.BOGO_1_PLUS_1
    assert bogo.discount_percent == 50.0

    standing = parse_hebrew_terms("7% הנחה במעמד החיוב למחזיקי הכרטיס")
    assert standing.benefit_type == BenefitType.STANDING_BILLING_DISCOUNT
    assert standing.discount_percent == 7.0


def test_terms_parser_ignores_shipping_and_cancellation_boilerplate():
    # Free shipping must NOT become free_perk
    free_ship = parse_hebrew_terms(
        "יחידת אחסון מודולארית דגם 8M מבית Neat",
        "",
        "משלוח עד בית הלקוח - חינם. זמן אספקה: 5 ימי עסקים.",
    )
    assert free_ship.benefit_type != BenefitType.FREE_PERK
    assert free_ship.discount_percent is None

    # 5% cancellation fee must NOT become 5% discount
    cancel_fee = parse_hebrew_terms(
        "מקרן קול עם סאבוופר LG S65TR",
        "",
        "החזרת מוצרים אפשרית בכפוף לחוק הגנת הצרכן (בניכוי דמי ביטול 5% או 100 ₪ - הנמוך מבניהם)",
    )
    assert cancel_fee.discount_percent is None

    # 2% color/size variance + return policy must NOT become 2% cashback
    variance = parse_hebrew_terms(
        "ספה מעוצבת דגם מדריד",
        "",
        "הערה: תיתכן סטייה של עד 2% בצבע ומידות. מדיניות החזרה לפי חוק.",
    )
    assert variance.benefit_type != BenefitType.CASHBACK
    assert variance.discount_percent is None
