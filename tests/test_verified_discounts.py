"""Discount percents and chain lists read from the issuers (Behatsdaa wallets, HTZone vouchers, Cal/Diners vouchers)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from clubs_discount_tracking.connectors.behatsdaa_wallets import WALLET_PREFIX, parse_chains, parse_wallets
from clubs_discount_tracking.connectors.cal_diners import CalStoreConnector
from clubs_discount_tracking.connectors.htzone_catalog import derive_htzone_instrument_discounts
from clubs_discount_tracking.db.connection import init_db
from clubs_discount_tracking.db.repository import Repository
from clubs_discount_tracking.models import RawInstrument, RawInstrumentMerchant, RawOffer
from clubs_discount_tracking.normalization.entity_resolver import EntityResolver
from clubs_discount_tracking.search.engine import SearchEngine

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"

GENERAL_INFO = {
    "wallets": [
        {"walletName": " בהצדעה- ארנק רשתות 20%", "walletID": "2809", "discountRate": "20.0", "maxDepositForMonth": "500",
         "maxBalance": "500.0000", "walletDescription": "20% הנחה במגוון רשתות מכבדות", "isSpecialPaidWallet": "False"},
        {"walletName": "ארנק בתשלום עם כרטיס פייטר 15%", "walletID": "3336", "discountRate": "15.0",
         "maxDepositForMonth": "2500", "isSpecialPaidWallet": "True"},
        {"walletName": "no discount", "walletID": "1", "discountRate": "0", "isSpecialPaidWallet": "False"},
    ]
}
CHAINS = [
    {"tagName": "אופנה", "walletChainData": [
        {"chainID": "5", "chainName": "פוקס ", "webSite": "https://www.fox.co.il/", "isWebOnline": "True"},
        {"chainID": "6", "chainName": "קסטרו", "webSite": "None", "isWebOnline": "False"},
    ]},
    {"tagName": "רכישה אונליין", "walletChainData": [
        {"chainID": "5", "chainName": "פוקס", "webSite": "https://www.fox.co.il/", "isWebOnline": "True"},
    ]},
]


def test_behatsdaa_wallets_parse_real_rate_and_skip_paid_special():
    insts = parse_wallets(GENERAL_INFO)
    assert [i.instrument_id for i in insts] == [WALLET_PREFIX + "2809"]
    w = insts[0]
    assert w.discount_percent == 20.0 and w.monthly_load_cap_nis == 500.0 and w.source_url.startswith("https://")


def test_behatsdaa_chains_are_deduped_and_sourced():
    links = parse_chains("2809", CHAINS)
    assert {l.raw_merchant_name for l in links} == {"פוקס", "קסטרו"}
    assert all(l.source_url.endswith("GetWalletChain?walletId=2809") for l in links)
    fox = next(l for l in links if l.raw_merchant_name == "פוקס")
    assert fox.is_online and fox.website_url == "https://www.fox.co.il/"
    assert next(l for l in links if l.raw_merchant_name == "קסטרו").website_url is None


def test_delta_not_in_behatsdaa_wallet_and_percent_is_not_an_estimate():
    conn = init_db(":memory:")
    repo = Repository(conn)
    repo.load_rules_dir(RULES_DIR)
    resolver = EntityResolver(conn)
    repo.upsert_verified_instruments(parse_wallets(GENERAL_INFO), WALLET_PREFIX)
    repo.upsert_instrument_merchants(WALLET_PREFIX + "2809", parse_chains("2809", CHAINS), resolver)
    repo.upsert_offers("mami", [RawOffer(club_id="mami", external_id="d", title="הנחה בדלתא", raw_merchant_name="דלתא",
                                          source_url="https://example.test/d")], resolver)
    eng = SearchEngine(conn, embedder=None)
    delta = eng.compare_merchant("דלתא", clubs=["behatsdaa", "mami"])
    assert not [d for d in delta["my_wallet_deals"] + delta["other_club_deals"] if d["kind"] == "multi_brand_instrument"]
    fox = eng.compare_merchant("פוקס", clubs=["behatsdaa"])
    inst = [d for d in fox["my_wallet_deals"] if d["kind"] == "multi_brand_instrument"]
    assert inst and inst[0]["discount_percent"] == 20.0 and inst[0]["is_estimate"] is False
    assert inst[0]["discount_source_url"] and inst[0]["acceptance_source_url"].endswith("walletId=2809")
    conn.close()


def test_rules_reload_does_not_overwrite_verified_percent_and_retired_wallets_are_dropped():
    conn = init_db(":memory:")
    repo = Repository(conn)
    repo.load_rules_dir(RULES_DIR)
    repo.upsert_verified_instruments(
        [RawInstrument(instrument_id="htzone_giftzone", club_id="htzone", discount_percent=17.5, source_url="https://x/item/1")]
    )
    repo.load_rules_dir(RULES_DIR)  # nightly reload of the YAML estimates
    row = conn.execute("SELECT discount_percent, discount_is_estimate FROM multi_brand_instruments WHERE id='htzone_giftzone'").fetchone()
    assert row["discount_percent"] == 17.5 and row["discount_is_estimate"] == 0

    repo.upsert_verified_instruments(parse_wallets(GENERAL_INFO), WALLET_PREFIX)
    repo.upsert_verified_instruments(
        [RawInstrument(instrument_id=WALLET_PREFIX + "999", club_id="behatsdaa", discount_percent=7.0, source_url="https://x/info")],
        WALLET_PREFIX,
    )
    ids = {r[0] for r in conn.execute("SELECT id FROM multi_brand_instruments WHERE id LIKE ?", (WALLET_PREFIX + "%",))}
    assert ids == {WALLET_PREFIX + "999"}  # the wallet Behatsdaa no longer lists is retired
    conn.close()


def test_verified_percent_turns_into_estimate_when_stale():
    conn = init_db(":memory:")
    repo = Repository(conn)
    repo.load_rules_dir(RULES_DIR)
    resolver = EntityResolver(conn)
    repo.upsert_verified_instruments(
        [RawInstrument(instrument_id="htzone_giftzone", club_id="htzone", discount_percent=20.0, source_url="https://x/item/1")]
    )
    repo.upsert_instrument_merchants(
        "htzone_giftzone", [RawInstrumentMerchant(instrument_id="htzone_giftzone", raw_merchant_name="פוקס", source_url="https://x/vz")], resolver
    )
    eng = SearchEngine(conn, embedder=None)
    fresh = eng.compare_merchant("פוקס", clubs=["htzone"])["my_wallet_deals"][0]
    assert fresh["is_estimate"] is False
    old = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()
    conn.execute("UPDATE multi_brand_instruments SET discount_verified_at = ? WHERE id='htzone_giftzone'", (old,))
    conn.commit()
    stale = eng.compare_merchant("פוקס", clubs=["htzone"])["my_wallet_deals"][0]
    assert stale["is_estimate"] is True and "stale" in stale["estimate_note"]
    conn.close()


def _htz(item, title, face, price):
    return RawOffer(club_id="htzone", external_id=f"api::htzone::{item}", title=title,
                    description=f"{title} 20% הנחה לסטטוס PRO² מחיר PRO ₪{price:g} {face:g}",
                    original_price_nis=face, club_price_nis=price, source_url=f"https://www.htzone.co.il/item/{item}")


def test_htzone_voucher_discounts_from_item_prices():
    offers = [_htz(67601, "שובר GiftZone בשווי 100", 100, 80), _htz(105913, "שובר SuperZone בשווי 100", 100, 89),
              _htz(999, "other", 100, 50), _htz(88939, "no price", 100, 0)]
    got = {i.instrument_id: i for i in derive_htzone_instrument_discounts(offers)}
    assert set(got) == {"htzone_giftzone", "htzone_superzone"}
    assert got["htzone_giftzone"].discount_percent == 20.0 and got["htzone_superzone"].discount_percent == 11.0
    assert got["htzone_superzone"].source_url.endswith("/item/105913")


def test_cal_diners_voucher_discounts_from_listed_prices():
    offers = [
        RawOffer(club_id="cal", external_id="1", title="תווי קנייה לקבוצת DREAM CARD ב ₪ 245 במקום ₪300", source_url="https://www.cal-store.co.il/product.php?pid=1"),
        RawOffer(club_id="cal", external_id="2", title="DREAM CARD", description="DREAM CARD שובר כספי בשווי 200 ₪ רק ב-159 ₪",
                 source_url="https://www.cal-store.co.il/product.php?pid=2"),
        RawOffer(club_id="cal", external_id="3", title="מעצב שיער מבית DREAME", original_price_nis=1690, club_price_nis=1539,
                 source_url="https://www.cal-store.co.il/product.php?pid=3"),
    ]
    got = {i.instrument_id: i for i in CalStoreConnector.derive_voucher_discounts(offers, "cal")}
    assert set(got) == {"cal_dreamcard"}
    d = got["cal_dreamcard"]
    assert d.discount_percent == 20.5 and d.source_url.endswith("pid=2")
    assert "18.3%" in d.note and "20.5%" in d.note
