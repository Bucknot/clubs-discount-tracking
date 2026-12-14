"""Mami (hi-mami.com) public member campaigns: brand pages + campaign pages (no login)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx

from clubs_discount_tracking.connectors import mami as mami_mod
from clubs_discount_tracking.connectors.mami import MamiPublicConnector, clean_brand_name
from clubs_discount_tracking.db.connection import init_db
from clubs_discount_tracking.db.repository import Repository
from clubs_discount_tracking.models import BenefitType, Channel, SyncStatus
from clubs_discount_tracking.normalization.entity_resolver import EntityResolver
from clubs_discount_tracking.search.engine import SearchEngine

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"
TODAY = date(2026, 12, 14)
CID = "415c419f-d3b4-4d20-b8d1-5b26425de35e"
BRAND_URL = "https://www.hi-mami.com/brands/Delta"
CAMP_URL = f"{BRAND_URL}?campaignId={CID}"

BRAND_HTML = (
    "<html><head><title>Delta אונליין - קוד קופון והנחה - מה משתלם</title></head><body><main>"
    "<h1>Delta אונליין</h1><p>דלתא היא אחד המותגים הכי אהובים בישראל!</p>"
    "<section><h2>ההטבות של המותג</h2><p></p><article>"
    f'<a href="/brands/Delta?campaignId={CID}"><h3>10% הנחה אקסטרה באתר</h3><p>Delta אונליין</p></a>'
    "<p>מסתיים ב-31.12</p><p>6% צבירה באשראי מאמי</p></article>"
    "<article>"
    '<a href="/brands/Delta?campaignId=expired-1"><h3>20% הנחה</h3><p>Delta אונליין</p></a><p>מסתיים ב-30.11</p></article>'
    "</section><section><h2>המוצרים של המותג</h2><article>"
    '<a href="/brands/Delta?productId=p1"><h3>חדש! דלתא הום ב-79.16 ₪</h3></a><p>מסתיים ב-31.12</p></article></section>'
    '<nav aria-label="breadcrumb"><ol><li>בית</li></ol></nav>'
    "<p>6% צבירת Mami Money</p><p>צבירה ברכישה באתר דלתא.\nבתוקף עד 31.12.26</p>"
    "</main></body></html>"
)
CAMP_HTML = (
    "<html><body><main><h1>10% הנחה אקסטרה באתר</h1><p>Delta אונליין</p>"
    "<section><h2>פרטי המוצר</h2><p>הלבשה תחתונה, פיג'מות. <strong>למימוש באתר בלבד</strong></p></section>"
    "<section><h3>תקנון ותנאים</h3><p>תקף באתר בלבד, ללא כפל קופונים, כולל כפל מבצעים על: 20% הנחה בקניית 2 פריטים, "
    "לא כולל מוצרים המסומנים בSALE ו OUTLET | בתוקף עד ה- 31.12.26 | ט.ל.ח</p><h3>אותיות קטנות</h3><p>x</p></section>"
    "</main></body></html>"
)
SITEMAP = (
    "<urlset><url><loc>https://www.hi-mami.com</loc></url>"
    "<url><loc>https://www.hi-mami.com/brands/Delta</loc></url>"
    f"<url><loc>{CAMP_URL}</loc></url>"
    "<url><loc>https://www.hi-mami.com/brands/delta</loc></url>"
    "<url><loc>https://www.hi-mami.com/categories/plus</loc></url></urlset>"
)


def test_clean_brand_name_and_sitemap_dedupe():
    assert clean_brand_name("Delta אונליין") == "Delta"
    assert clean_brand_name("פיצה עגבניה") == "פיצה עגבניה"
    assert MamiPublicConnector.brand_urls_from_sitemap(SITEMAP) == [BRAND_URL]


def test_brand_and_campaign_parsing_reads_issuer_values():
    brand = MamiPublicConnector.parse_brand_page(BRAND_HTML, BRAND_URL, today=TODAY)
    assert brand.name == "Delta"
    assert [c["id"] for c in brand.campaigns] == [CID, "expired-1"]  # products (productId) are not benefits
    assert len(brand.accrual_offers) == 1
    acc = brand.accrual_offers[0]
    assert acc.benefit_type == BenefitType.CASHBACK and acc.discount_percent == 6.0
    assert acc.expires_at == "2026-12-31" and acc.source_url == BRAND_URL and acc.channel == Channel.ONLINE

    main = MamiPublicConnector.build_campaign_offers(brand, brand.campaigns[0], CAMP_HTML, today=TODAY)
    assert len(main) == 1  # the 6% accrual is already represented by the brand-level block
    o = main[0]
    assert o.benefit_type == BenefitType.PERCENT_DISCOUNT and o.discount_percent == 10.0  # not the 20% in the terms
    assert o.channel == Channel.ONLINE and o.double_discount_allowed is False
    assert o.expires_at == "2026-12-31" and o.source_url == CAMP_URL
    assert "OUTLET" in o.terms_raw
    # expired campaign is dropped
    assert MamiPublicConnector.build_campaign_offers(brand, brand.campaigns[1], None, today=TODAY) == []


def test_generic_listing_fallback_kept_for_pages_without_campaigns():
    offers = MamiPublicConnector.parse_brand_html(
        '<html><head><title>וולט, קוד קופון הנחה - מה משתלם</title></head><body><h1>Wolt</h1></body></html>',
        "https://www.hi-mami.com/brands/wolt",
    )
    assert len(offers) == 1 and offers[0].raw_merchant_name == "וולט"
    assert MamiPublicConnector.parse_brand_html(
        "<html><body><h1>Wolt</h1></body></html>", "https://www.hi-mami.com/brands/wolt", include_generic=False
    ) == []


def _patched_client(monkeypatch, handler):
    def make(self, timeout: float = 20.0):
        return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)

    monkeypatch.setattr(MamiPublicConnector, "make_http_client", make)


def test_fetch_and_compare_merchant_returns_delta_benefit(monkeypatch):
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.endswith("sitemap.xml"):
            return httpx.Response(200, text=SITEMAP)
        if "campaignId=" + CID in url:
            return httpx.Response(200, text=CAMP_HTML)
        if url.rstrip("/").endswith("/brands/Delta"):
            return httpx.Response(200, text=BRAND_HTML)
        return httpx.Response(404)

    _patched_client(monkeypatch, handler)
    payload = MamiPublicConnector().fetch(today=TODAY)
    assert payload.status == SyncStatus.SUCCESS
    assert {o.external_id for o in payload.offers} == {f"campaign::{CID}", "accrual::delta::6"}

    conn = init_db(":memory:")
    repo = Repository(conn)
    repo.load_rules_dir(RULES_DIR)
    repo.upsert_offers("mami", payload.offers, EntityResolver(conn))
    res = SearchEngine(conn, embedder=None).compare_merchant("דלתא", clubs=["mami"])
    deals = res["my_wallet_deals"]
    assert res["total_wallet_deals"] == 2
    pcts = {d["benefit_type"]: d["discount_percent"] for d in deals}
    assert pcts.get("percent_discount") == 10.0 and pcts.get("cashback") == 6.0
    assert all(d["source_url"].startswith("https://www.hi-mami.com/brands/Delta") for d in deals)
    conn.close()


def test_fetch_errors_when_most_brand_pages_fail(monkeypatch):
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=SITEMAP) if str(req.url).endswith("sitemap.xml") else httpx.Response(404)

    _patched_client(monkeypatch, handler)
    monkeypatch.setattr(mami_mod.time, "sleep", lambda s: None)
    assert MamiPublicConnector().fetch(today=TODAY).status == SyncStatus.ERROR


def test_other_brands_campaigns_and_landing_pages_are_ignored():
    html = (
        "<html><body><main><h1>Delta אונליין</h1><section><article>"
        '<a href="/brands/gur?campaignId=zz"><h3>ביטוח רכב</h3></a><p>מסתיים ב-31.12</p></article>'
        '<article><a href="/brands/delta?campaignId=ok1"><h3>5% הנחה</h3></a><p>מסתיים מחר</p></article>'
        "</section></main></body></html>"
    )
    brand = MamiPublicConnector.parse_brand_page(html, BRAND_URL, today=TODAY)
    assert [c["id"] for c in brand.campaigns] == ["ok1"]
    assert brand.campaigns[0]["end"] == date(2026, 12, 15)
    landing = "<html><body><main><section><h2>טירוף נובמבר</h2><article>" + \
        '<a href="/brands/gur?campaignId=zz"><h3>x 10%</h3></a></article></section></main></body></html>'
    assert MamiPublicConnector.parse_brand_page(landing, "https://www.hi-mami.com/brands/Studiopasha", today=TODAY).campaigns == []
