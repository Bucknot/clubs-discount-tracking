from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from clubs_discount_tracking.auth.vault import AuthVault
from clubs_discount_tracking.connectors.auth_clubs import BehatsdaaAuthConnector
from clubs_discount_tracking.connectors.baligam import BaligamConnector
from clubs_discount_tracking.connectors.cal_diners import CalStoreConnector
from clubs_discount_tracking.connectors.hvr_public import HvrPublicConnector
from clubs_discount_tracking.connectors.mami import MamiPublicConnector
from clubs_discount_tracking.connectors.myofer import MyOferConnector
from clubs_discount_tracking.connectors.paisplus import PaisPlusConnector
from clubs_discount_tracking.connectors.yoter import YoterConnector
from clubs_discount_tracking.connectors.yours import YoursConnector
from clubs_discount_tracking.models import SyncStatus


def test_vault_encryption_permissions_and_cookie_import(tmp_path: Path):
    vault = AuthVault(tmp_path / "vault.enc", tmp_path / "vault.key")
    vault.init()

    key_mode = stat.S_IMODE(os.stat(tmp_path / "vault.key").st_mode)
    vault_mode = stat.S_IMODE(os.stat(tmp_path / "vault.enc").st_mode)
    assert key_mode == 0o600
    assert vault_mode == 0o600

    vault.set_credentials("behatsdaa", id_number="123456789", password="super-secret-value")
    # Ensure plaintext secret is NOT present in encrypted file
    raw_bytes = (tmp_path / "vault.enc").read_bytes()
    assert b"super-secret-value" not in raw_bytes

    # Cookie-Editor JSON array import
    cookies_file = tmp_path / "cookies.json"
    cookies_file.write_text(
        json.dumps([{"name": "session_id", "value": "abc123", "domain": ".behatsdaa.org.il", "sameSite": "lax"}]),
        encoding="utf-8",
    )
    count = vault.import_cookies_file("behatsdaa", cookies_file)
    assert count == 1

    club_data = vault.get_club("behatsdaa")
    assert club_data is not None
    assert club_data["credentials"]["password"] == "super-secret-value"
    assert club_data["storage_state"]["cookies"][0]["name"] == "session_id"


def test_hvr_public_parsers():
    teamim = HvrPublicConnector.parse_teamim_branches(
        [
            {"name": "בנדיקט", "city": "תל אביב", "website": "www.benedict.co.il", "category": "מסעדה", "search_words": "benedict, ארוחת בוקר"},
            {"name": "בנדיקט", "city": "הרצליה", "website": "www.benedict.co.il", "category": "מסעדה"},
        ]
    )
    assert len(teamim) == 1
    assert teamim[0].branch_count == 2
    assert set(teamim[0].cities) == {"תל אביב", "הרצליה"}

    gifts = HvrPublicConnector.parse_giftcards(
        [{"company": "קסטרו", "website": "www.castro.com", "is_online": "1", "limitations": "עד 1,000 ש\"ח", "branch_qty": 80}]
    )
    assert len(gifts) == 1
    assert gifts[0].is_online is True
    assert gifts[0].branch_count == 80


def test_yoter_paisplus_cal_mami_parsers():
    yoter = YoterConnector.parse_items(
        [{"id": 42, "title": {"rendered": "לנובו - 20% הנחה לחיילים"}, "content": {"rendered": "<p>באתר בלבד</p>"}, "link": "https://yoter.co.il/sale/lenovo/"}]
    )
    assert len(yoter) == 1
    assert yoter[0].raw_merchant_name == "לנובו"

    pais = PaisPlusConnector.parse_category_html(
        '<html><body><h1>קולינריה</h1><div class="card"><a href="/product/99"><h3>פיצה משפחתית ב-49 ₪ במקום 79 ₪</h3></a></div></body></html>',
        "https://paisplus.co.il/category/1030",
    )
    assert len(pais) == 1
    assert pais[0].external_id == "99"

    cal = CalStoreConnector.parse_listing_html(
        '<html><body><h1>בילויים</h1><div class="product-item"><a href="/product.php?pid=AB12"><h3>סינמה סיטי 1+1</h3><span>35 ₪</span></a></div>'
        '<div class="product-item"><a href="/product.php?pid=PJ1"><h3>מגוון ארוחות ברשת פאפא ג\'ונס ב₪229 במקום ₪303.6</h3></a></div></body></html>',
        "cal",
        "https://www.cal-store.co.il/",
    )
    assert len(cal) == 2
    assert cal[0].external_id == "AB12"
    assert cal[1].raw_merchant_name == "פאפא ג'ונס"

    mami = MamiPublicConnector.parse_brand_html(
        '<html><head><title>וולט, קוד קופון הנחה - מה משתלם</title><meta name="description" content="משלוחים מהירים"/></head><body><h1>Wolt</h1></body></html>',
        "https://www.hi-mami.com/brands/wolt",
    )
    assert len(mami) == 1
    assert mami[0].raw_merchant_name == "וולט"
    assert "Wolt" in mami[0].search_words


def test_auth_connector_gate_detection_and_json_interception():
    conn = BehatsdaaAuthConnector()
    assert conn._detect_gate("https://www.behatsdaa.org.il/login", "<html></html>") == SyncStatus.AUTH_EXPIRED
    assert conn._detect_gate("https://www.behatsdaa.org.il/", "<html>cf-challenge recaptcha</html>") == SyncStatus.BLOCKED

    offers = conn.parse_intercepted_json(
        {"data": {"items": [{"id": "b1", "title": "שובר ארומה 100 ש\"ח ב-75 ש\"ח", "clubPrice": 75, "originalPrice": 100, "supplierName": "ארומה"}]}},
        "https://www.behatsdaa.org.il/api/vouchers",
    )
    assert len(offers) == 1
    assert offers[0].club_price_nis == 75.0
    assert offers[0].raw_merchant_name == "ארומה"


def test_new_public_connectors_yours_myofer_baligam():
    yours = YoursConnector.parse_page_html(
        '<html><body><h1>מסעדות</h1><div class="card"><a href="/product/23814"><h3>בנדיקט ארוחת בוקר ב-₪89 במקום ₪120</h3></a></div></body></html>'
    )
    assert len(yours) == 1
    assert yours[0].club_id == "yours"
    assert yours[0].external_id == "23814"

    myofer = MyOferConnector.parse_deal_html(
        '<html><head><title>ארוחת בוקר ישראלית ב-₪40 במקום ₪50</title><meta name="description" content="בקפה גרג קניוני עופר"/></head><body></body></html>',
        "2008304",
        "https://myofer.co.il/deals/2008304",
    )
    assert myofer is not None
    assert myofer.club_id == "myofer"
    assert myofer.external_id == "2008304"

    baligam = BaligamConnector.parse_html(
        '<html><body><article><a href="https://www.baligam.co.il/coupons/terminal-x/4928/">בסל של טרמינל איקס: 40% הנחה</a></article></body></html>'
    )
    assert len(baligam) == 1
    assert baligam[0].club_id == "baligam"
    assert baligam[0].raw_merchant_name == "טרמינל איקס"


def test_htzone_catalog_parser_ignores_model_numbers():
    from clubs_discount_tracking.connectors.htzone_catalog import parse_htzone_page

    html = (
        '<html><body>'
        '<a href="/item/121386"><h3>סיר טיגון באוויר חם - דגם AF143</h3><span>₪325</span></a>'
        '<a href="/item/88939/?sale_id=1147">שובר EatZone בשווי 100 ₪ למסעדות ובתי קפה 20% הנחה לבעלי סטטוס PRO² מחיר PRO ₪80</a>'
        '<a href="/item/167632"><h3>מטחנת תבלינים Sauter GS200</h3> ₪ 99 או ₪ 35 + 64 איך משיגים עוד Coinz?</a>'
        '<a href="/item/135667"><h3>מארז דאודורנט Gillette 6 יחידות</h3> ₪ 59 או ₪ 0 + 59 ₪ 14.05 מחיר ל-100 מ"ל</a>'
        '<a href="/item/99901"><h3>ספא 3030</h3> מחיר PRO מ - ₪ 435 ₪ 371 + 64 איך משיגים עוד Coinz?</a>'
        '</body></html>'
    )
    offers = parse_htzone_page(html, "https://www.htzone.co.il/sale/1147")
    assert len(offers) == 5
    by_id = {o.external_id: o for o in offers}
    af = by_id["api::htzone::121386"]
    assert af.club_price_nis == 325.0
    assert af.original_price_nis is None
    ez = by_id["api::htzone::88939"]
    assert ez.original_price_nis == 100.0
    assert ez.club_price_nis == 80.0
    assert ez.discount_percent == 20.0
    sauter = by_id["api::htzone::167632"]
    assert sauter.club_price_nis == 99.0
    assert sauter.original_price_nis is None
    assert sauter.discount_percent is None
    gillette = by_id["api::htzone::135667"]
    assert gillette.club_price_nis == 59.0
    assert gillette.original_price_nis is None
    spa = by_id["api::htzone::99901"]
    assert spa.club_price_nis == 435.0
    assert spa.original_price_nis is None


def test_behatsdaa_imperva_block_detection_and_stealth_context():
    conn = BehatsdaaAuthConnector()
    # Healthy page that merely carries Imperva's script must not be flagged.
    healthy = "<html><script src='/_Incapsula_Resource?x=1'></script><body>" + ("הטבות ושוברים " * 60) + "</body></html>"
    assert conn._detect_gate("https://www.behatsdaa.org.il/", healthy) is None
    # Tiny interstitial stub or explicit incident page is a block.
    stub = "<html><iframe src='/_Incapsula_Resource?SWJIYLWA=1'></iframe></html>"
    assert conn._detect_gate("https://www.behatsdaa.org.il/", stub) == SyncStatus.BLOCKED
    incident = "<html><body>Request unsuccessful. Incapsula incident ID: 123-456</body></html>"
    assert conn._detect_gate("https://www.behatsdaa.org.il/", incident) == SyncStatus.BLOCKED

    assert "--disable-blink-features=AutomationControlled" in conn._launch_args()
    kwargs = conn._context_kwargs()
    assert kwargs["extra_http_headers"]["sec-ch-ua-platform"] == '"macOS"'
    assert "HeadlessChrome" not in kwargs["user_agent"]


def test_leumi_goodys_public_parser():
    from clubs_discount_tracking.connectors.leumi_goodys import LeumiGoodysConnector

    voucher = LeumiGoodysConnector.parse_product(
        {
            "product_id": 19792,
            "name": "DREAM CARD - תו קנייה בשווי 200 ₪",
            "short_description": "<p>כולל כפל מבצעים והנחות</p>",
            "club_price": 130,
            "discounted_price": 158,
            "market_price": 200,
            "eligibilities_use": 1,
            "provider_name": 'פוקס ויזל בע"מ (שוברים כספיים)',
            "product_type_name": "תו כספי מנוהל",
            "out_of_stock": "N",
            "is_giveaway": "N",
        },
        category="כפל מבצעים",
    )
    assert voucher is not None
    assert voucher.club_id == "leumi_goodys"
    assert voucher.raw_merchant_name == "DREAM CARD"
    assert voucher.original_price_nis == 200.0
    assert voucher.club_price_nis == 130.0
    assert voucher.discount_percent == 35.0
    assert voucher.double_discount_allowed is True
    assert "158" in voucher.terms_raw

    oos = LeumiGoodysConnector.parse_product({"product_id": 1, "name": "Test", "out_of_stock": "Y"})
    assert oos is None

    disc = LeumiGoodysConnector.parse_discount_item(
        {"PRODUCT_ID": "27775", "PRODUCT_NAME": "INTERFASHION - 5% הנחה", "SHORT_DESCRIPTION": "<p>5% הנחה</p>"}
    )
    assert disc is not None
    assert disc.raw_merchant_name == "INTERFASHION"
    assert disc.discount_percent == 5.0


def test_mizrahi_tefahot_public_parser():
    from clubs_discount_tracking.connectors.mizrahi_tefahot import MizrahiTefahotConnector

    html = (
        '<html><body>'
        '<a href="/hacartis/katom-isracard/katom-isracard-wolt-1226/">'
        '<div class="data-section"><h4 class="name">הטבת PREMIUM ב-Wolt</h4>'
        '<div class="desc">שובר קנייה ב-25 ₪ בשווי 100 ₪</div></div></a>'
        '<a href="/hacartis/fashion/mastrercard-november-hot-1126/">'
        '<div class="data-section"><h4 class="name">מאסטרקארד</h4>'
        '<div class="desc">15% החזר כספי על כל ההזמנות באונליין מאתרים בינלאומיים</div></div></a>'
        '<a href="/hacartis/fashion/terminal-x-hot-1126/">'
        '<div class="data-section"><h4 class="name">TERMINAL X</h4>'
        '<div class="desc">50 ₪ הטבה לרכישה באתר הרשת</div></div></a>'
        '</body></html>'
    )
    offers = MizrahiTefahotConnector.parse_html(html)
    assert len(offers) == 3
    by_id = {o.external_id: o for o in offers}
    wolt = by_id["katom-isracard::katom-isracard-wolt-1226"]
    assert wolt.raw_merchant_name == "Wolt"
    assert wolt.club_id == "mizrahi_tefahot"
    mc = by_id["fashion::mastrercard-november-hot-1126"]
    assert mc.benefit_type.value == "cashback"
    assert mc.discount_percent == 15.0
    tx = by_id["fashion::terminal-x-hot-1126"]
    assert tx.raw_merchant_name == "TERMINAL X"
    assert tx.channel.value == "online"


def test_entity_resolver_handles_concurrent_merchant_insert(tmp_path):
    from clubs_discount_tracking.db.connection import connect, init_db
    from clubs_discount_tracking.normalization.entity_resolver import EntityResolver

    conn1 = init_db(tmp_path / "test.db")
    conn2 = connect(tmp_path / "test.db")
    try:
        resolver1 = EntityResolver(conn1)
        # Simulate another sync process inserting a merchant after resolver1 loaded its cache
        conn2.execute(
            "INSERT INTO merchants (id, canonical_name_he, normalized_key) VALUES (?, ?, ?)",
            ("custom_brand_id", "חנות טסט", "חנות טסט"),
        )
        conn2.commit()

        # resolver1 has stale in-memory cache; must adopt existing DB row instead of creating a phantom FK id
        mid = resolver1.resolve_or_create("חנות טסט", source="club:behatsdaa")
        assert mid == "custom_brand_id"
    finally:
        conn1.close()
        conn2.close()


def test_harel_powercard_poalim_public_parsers():
    from clubs_discount_tracking.connectors.harel_time import HarelTimeConnector
    from clubs_discount_tracking.connectors.leumi_goodys import LeumiGoodysConnector
    from clubs_discount_tracking.connectors.poalim_wonder import PoalimWonderPublicConnector
    from clubs_discount_tracking.connectors.powercard import PowerCardConnector

    cats = HarelTimeConnector.parse_sitemap_categories(
        '<urlset><url><loc>https://hareltime.co.il/category/1197">תרבות</loc></url>'
        '<url><loc>https://hareltime.co.il/category/1199">קולנוע</loc></url></urlset>'
    )
    assert cats == [1197, 1199]
    harel_offer = LeumiGoodysConnector.parse_product(
        {
            "product_id": 34246,
            "name": "סינמה סיטי - כרטיס יחיד לסרט",
            "short_description": "<p>פריסה ארצית</p>",
            "club_price": 19,
            "market_price": 49.9,
            "out_of_stock": "N",
        },
        club_id="harel_time",
        base_url="https://hareltime.co.il",
    )
    assert harel_offer is not None
    assert harel_offer.club_id == "harel_time"
    assert harel_offer.source_url == "https://hareltime.co.il/product/34246"
    assert harel_offer.club_price_nis == 19.0

    pc = PowerCardConnector.parse_page_html(
        '<html><body><div class="e-loop-item">'
        '<a href="https://www.powercard.co.il/product/gordon-fight-night/">'
        '<h3>GORDON FIGHT NIGHT</h3><div>בלעדי ללקוחות המועדון 60 ₪ הנחה לכרטיס</div></a>'
        '</div></body></html>'
    )
    assert len(pc) == 1
    assert pc[0].club_id == "powercard"
    assert pc[0].raw_merchant_name == "GORDON FIGHT NIGHT"
    assert "60 ₪ הנחה" in pc[0].title

    pw = PoalimWonderPublicConnector.parse_html(
        '<html><body>'
        '<div class="IconImageCard"><h3>Wonder בחופשה</h3><h4>עד 20% הנחה</h4></div>'
        '<div class="IconImageCard"><h3>WOLT</h3><h4>שובר בשווי 100 ₪ תמורת 80 ₪ +25 נקודות</h4></div>'
        '<div class="IconImageCard"><h3>רשת פלאנט</h3><h4>זוג כרטיסים לסרט תמורת 48.00 ₪ + 25 נקודות</h4></div>'
        '<div class="IconImageCard"><h3>מוזיאון האשליות</h3><h4>50 ₪ הנחה לכרטיס יחיד תמורת 100 נקודות</h4></div>'
        '</body></html>'
    )
    assert len(pw) == 3
    by_m = {o.raw_merchant_name: o for o in pw}
    assert by_m["WOLT"].original_price_nis == 100.0
    assert by_m["WOLT"].club_price_nis == 80.0
    assert by_m["WOLT"].discount_percent == 20.0
    assert by_m["פלאנט"].club_price_nis == 48.0
    assert by_m["מוזיאון האשליות"].discount_amount_nis == 50.0


def test_max_hot_yours_upgraded_json_parsers():
    from clubs_discount_tracking.connectors.hot_club import HotClubConnector
    from clubs_discount_tracking.connectors.max_hatavot import MaxHatavotConnector
    from clubs_discount_tracking.connectors.yours import YoursConnector

    max_offer = MaxHatavotConnector.parse_benefit(
        {
            "id": 69672,
            "title": "מארק אליהו",
            "subTitle": "50 ₪ הנחה תמורת פינוק",
            "urlName": "musicshows/markEliyahu27",
            "isOutOfStock": False,
            "publishingExpirationDate": "0001-01-01T00:00:00",
        },
        category="הופעות חיות",
    )
    assert max_offer is not None
    assert max_offer.club_id == "max"
    assert max_offer.external_id == "69672"
    assert max_offer.requires_monthly_card_spend_nis == 2000.0
    assert max_offer.expires_at is None
    assert MaxHatavotConnector.parse_benefit({"id": 1, "title": "X", "isOutOfStock": True}) is None

    hot_offer = HotClubConnector.parse_record(
        {
            "id": 59115,
            "active": True,
            "is_expired": False,
            "preview_mode": False,
            "clean_title": "תו קניה למסעדת פאסטל",
            "value": "15% הנחה",
            "small_text": "כולל כפל מבצעים",
            "price_before_discount": "500",
            "price_after_discount": "425",
            "expiryDate": "2026-12-31T22:00:00",
        }
    )
    assert hot_offer is not None
    assert hot_offer.club_id == "hot"
    assert hot_offer.raw_merchant_name == "פאסטל"
    assert hot_offer.original_price_nis == 500.0
    assert hot_offer.club_price_nis == 425.0
    assert hot_offer.discount_percent == 15.0
    assert hot_offer.double_discount_allowed is True

    yours_html = (
        '<script>window.__PRELOADED_STATE__ = {"config":{"category":{"category_name":"צרכנות",'
        '"products":[{"product_id":36707,"name":"NV GIFT CARD - תו קנייה בשווי 800 ₪",'
        '"club_price":630,"market_price":800,"out_of_stock":"N"}]}}};</script>'
    )
    yours_offers = YoursConnector.parse_category_state(yours_html)
    assert len(yours_offers) == 1
    assert yours_offers[0].club_id == "yours"
    assert yours_offers[0].club_price_nis == 630.0
    assert yours_offers[0].original_price_nis == 800.0

    # Regression: uncomma'd 4-digit prices ("1759", "2000") must not truncate to 3 digits ("175")
    from clubs_discount_tracking.normalization.terms_parser import parse_hebrew_terms

    parsed = parse_hebrew_terms("פתאל- שובר כספי בשווי 2,000 ₪ ב ₪ 1759 במקום ₪2000")
    assert parsed.original_price_nis == 2000.0
    assert parsed.club_price_nis == 1759.0
    assert round(parsed.discount_percent or 0, 1) == 12.1


def test_htzone_voucher_zone_parser_and_merchant_cleanup():
    from clubs_discount_tracking.connectors.htzone_catalog import (
        parse_htzone_page,
        parse_voucher_zone_page,
    )

    vz_html = (
        '<html><body>'
        '<div class="business_item" data-testid="vz-business">'
        '<div class="business_item_content"><div class="business_item_name">נעלי נמרוד</div></div>'
        '<div class="business_data_drop_down"><div class="hidden-data">'
        '<div><a href="https://www.nimrod.co.il/" target="_blank">לאתר &gt;</a></div>'
        '<div class="business_terms">תקף בסניפים בלבד &nbsp;</div>'
        '</div></div></div>'
        '<div class="business_item" data-testid="vz-business">'
        '<div class="honor_online">מכובד באונליין</div>'
        '<div class="business_item_content"><div class="business_item_name">סוהו</div></div>'
        '<div class="business_data_drop_down"><div class="hidden-data">'
        '<div><a href="https://www.sohocenter.co.il/" target="_blank">לאתר &gt;</a></div>'
        '<div class="business_terms">למימוש בסניפים ובאונליין</div>'
        '</div></div></div>'
        '</body></html>'
    )
    items = parse_voucher_zone_page(vz_html, "htzone_all")
    assert len(items) == 2
    nimrod = items[0]
    assert nimrod.instrument_id == "htzone_all"
    assert nimrod.source_url is None  # only set when the caller passes the page URL
    assert parse_voucher_zone_page(vz_html, "htzone_all", source_url="https://www.htzone.co.il/voucher-zone/10")[0].source_url == "https://www.htzone.co.il/voucher-zone/10"
    assert nimrod.raw_merchant_name == "נעלי נמרוד"
    assert nimrod.website_url == "https://www.nimrod.co.il/"
    assert nimrod.is_online is False
    assert "תקף בסניפים בלבד" in nimrod.limitations
    soho = items[1]
    assert soho.raw_merchant_name == "סוהו"
    assert soho.is_online is True

    # Merchant name heuristic must strip trailing "בשווי 250" qualifier
    tile_html = (
        '<html><body>'
        '<a href="/item/112494">שובר לרשת נעלי נמרוד בשווי 250 ₪ כולל כפל מבצעים | '
        '14% הנחה לבעלי סטטוס PRO² מחיר PRO ₪215 ₪ 190 + 25</a>'
        '</body></html>'
    )
    offers = parse_htzone_page(tile_html, "https://www.htzone.co.il/sale/1147")
    assert len(offers) == 1
    assert offers[0].raw_merchant_name == "נעלי נמרוד"
    assert offers[0].original_price_nis == 250.0
    assert offers[0].club_price_nis == 215.0
    assert offers[0].discount_percent == 14.0


def test_cal_diners_multi_brand_voucher_expansion():
    from clubs_discount_tracking.connectors.cal_diners import CalStoreConnector
    from clubs_discount_tracking.models import RawOffer

    offers = [
        RawOffer(
            club_id="cal",
            external_id="1",
            title="DREAM CARD",
            description="DREAM CARD שובר כספי בשווי 200 ₪ רק ב-159 ₪",
            source_url="https://www.cal-store.co.il/product.php?pid=1",
        ),
        RawOffer(
            club_id="cal",
            external_id="2",
            title="תווי קנייה לקבוצת GOLF ב ₪ 155 במקום ₪200",
            description="תווי קנייה לקבוצת GOLF",
            source_url="https://www.cal-store.co.il/product.php?pid=2",
        ),
        RawOffer(
            club_id="cal",
            external_id="3",
            title="NV GIFT CARD - שש רשתות מובילות בתו קנייה אחד",
            description="ורדינון / נעמן / הום סטייל / בוניטה דה מאס / אפרודיטה / מגנוליה",
            source_url="https://www.cal-store.co.il/product.php?pid=3",
        ),
    ]
    inst = CalStoreConnector.extract_multi_brand_merchants(offers, "cal")
    # DREAM CARD / GOLF vouchers do not name their chains in text (only as an image) -> no links, never guessed.
    assert set(inst.keys()) == {"cal_nv_giftcard"}
    nv = inst["cal_nv_giftcard"]
    assert {m.raw_merchant_name for m in nv} == {"ורדינון", "נעמן", "הום סטייל", "בוניטה דה מאס", "אפרודיטה", "מגנוליה"}
    assert {m.source_url for m in nv} == {"https://www.cal-store.co.il/product.php?pid=3"}
