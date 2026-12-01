from __future__ import annotations

import json

import pytest

from clubs_discount_tracking.connectors import behatsdaa_catalog as bc
from clubs_discount_tracking.models import BenefitType, Channel


def _cat(**kw):
    base = {"categoryId": 60325, "categoryName": "קפה עלית - שוברי הנחה באתר", "categoryType": 3, "supplierName": "קפה עלית",
            "description": "החל מ-125 ₪ ", "shortDescription": "שוברי הנחה", "breadcrumbs": [{"id": 1, "name": "צרכנות"}],
            "locations": [{"cityName": "פתח תקווה"}, {"cityName": "פתח תקווה"}], "termsOfUse": "<div>תקף&nbsp;שנה</div>"}
    base.update(kw)
    return base


def test_variant_mapping_prices_dates_and_flags():
    offers = bc.map_category("behatsdaa", _cat(variants=[
        {"name": "שובר הנחה בשווי 150 ₪ למימוש חד פעמי באתר", "barCode": "B1", "price": 125, "kupaPrice": 150,
         "endDate": "2026-12-31T00:00:00", "expireDate": "2031-11-30T23:59:59", "isEmpty": False},
        {"name": "אזל", "barCode": "B2", "price": 10, "kupaPrice": 20, "isEmpty": True},
        {"name": "ללא הנחה", "barCode": "B3", "price": 50, "kupaPrice": 50, "endDate": "0001-01-01T00:00:00"},
    ]))
    assert [o.external_id for o in offers] == ["api::behatsdaa::60325::B1", "api::behatsdaa::60325::B3"]
    o = offers[0]
    assert (o.club_price_nis, o.original_price_nis, o.discount_percent, o.discount_amount_nis) == (125, 150, 16.7, 25)
    assert o.benefit_type == BenefitType.VOUCHER and o.channel == Channel.ONLINE
    assert o.expires_at == "2026-12-31T00:00:00" and o.category == "צרכנות" and o.raw_merchant_name == "קפה עלית"
    assert o.cities == ["פתח תקווה"] and "תקף שנה" in o.terms_raw
    assert o.source_url.endswith("/category/productPage/60325")
    flat = offers[1]  # no discount -> no original price / percent; invalid date dropped
    assert flat.club_price_nis == 50 and flat.original_price_nis is None and flat.discount_percent is None and flat.expires_at is None


def test_event_category_becomes_single_offer_with_price_from_text():
    offers = bc.map_category("behatsdaa", _cat(categoryId=107856, categoryName="אישתר אלבינה", categoryType=6, supplierName="איוונטים",
        description="החל מ-154 ₪ ", variants=[], events=[
            {"venueName": "UPTOWN", "eventDate": "2026-12-03T00:00:00"}, {"venueName": "UPTOWN", "eventDate": "2026-12-10T00:00:00"}]))
    assert len(offers) == 1
    assert offers[0].club_price_nis == 154 and offers[0].expires_at == "2026-12-10T00:00:00" and "UPTOWN" in offers[0].description


def test_non_catalog_and_empty_categories_yield_nothing():
    assert bc.map_category("behatsdaa", _cat(categoryType=102, variants=[{"name": "x", "price": 1}])) == []
    assert bc.map_category("behatsdaa", _cat(variants=[], events=[])) == []


class FakePage:
    """Serves canned API JSON through the same evaluate() contract the crawler uses."""

    def __init__(self, routes, user=True):
        self.routes, self.user, self.calls = routes, user, []

    def evaluate(self, _js, args):
        out = []
        for url in args[0]:
            path = url.split("/api/")[1]
            self.calls.append(path)
            if path == "users/getCurrentUser":
                out.append([200, json.dumps({"status": True, "data": {"id": "x"} if self.user else None})])
            elif path in self.routes:
                out.append([200, json.dumps({"status": True, "data": self.routes[path]})])
            else:
                out.append([500, "boom"])
        return out

    def wait_for_timeout(self, _ms):
        pass


def test_crawl_walks_tree_and_dedupes_shared_children():
    leaf = _cat(categoryId=3, categoryName="מוזיאון", variants=[{"name": "כרטיס", "barCode": "Z", "price": 35, "kupaPrice": 45}])
    routes = {
        "category/GetCategoryHeader": [{"categoryId": 1, "categoryName": "אטרקציות", "isLeaf": False},
                                       {"categoryId": 9, "categoryName": "כרטיס אשראי", "categoryType": 102, "isLeaf": True}],
        "category/GetCategoryById?categoryId=1": {"categoryId": 1, "subCategories": [
            {"categoryId": 2, "isLeaf": False}, {"categoryId": 3, "isLeaf": True}]},
        "category/GetCategoryById?categoryId=2": {"categoryId": 2, "subCategories": [{"categoryId": 3, "isLeaf": True}]},
        "category/GetCategoryProducts?categoryId=3": leaf,
    }
    page = FakePage(routes)
    offers = bc.crawl_catalog(page, "behatsdaa")
    assert [o.external_id for o in offers] == ["api::behatsdaa::3::Z"]
    assert offers[0].category == "אטרקציות"
    assert page.calls.count("category/GetCategoryProducts?categoryId=3") == 1  # shared child fetched once
    assert not any("categoryId=9" in c for c in page.calls)  # type-102 skipped


def test_crawl_requires_logged_in_member_and_honours_request_cap():
    with pytest.raises(bc.CatalogAuthError):
        bc.crawl_catalog(FakePage({}, user=False), "behatsdaa")
    routes = {"category/GetCategoryHeader": [{"categoryId": i, "categoryName": f"c{i}", "isLeaf": True} for i in range(1, 30)]}
    page = FakePage(routes)
    report: dict = {}
    bc.crawl_catalog(page, "behatsdaa", max_requests=8, concurrency=4, report=report)
    assert report["complete"] is False
    assert len([c for c in page.calls if c.startswith("category/GetCategoryProducts")]) == 8


def test_no_expiry_placeholder_is_dropped():
    assert bc._valid_date("2030-01-01T00:00:00") is None
    assert bc._valid_date("2026-12-31T00:00:00") == "2026-12-31T00:00:00"


def test_incremental_crawl_skips_known_leaves_and_reports_retired():
    routes = {"category/GetCategoryHeader": [{"categoryId": i, "categoryName": f"c{i}", "isLeaf": True} for i in range(1, 11)]}
    known = {i: float(i) for i in range(1, 9)} | {99: 1.0}  # 1..8 known, 99 vanished; 9, 10 new
    routes |= {f"category/GetCategoryProducts?categoryId={i}": {"categoryId": i, "categoryName": f"c{i}"} for i in range(1, 11)}
    page = FakePage(routes)
    report: dict = {}
    bc.crawl_catalog(page, "behatsdaa", known=known, refresh_days=4, report=report)
    fetched = {int(c.split("=")[1]) for c in page.calls if c.startswith("category/GetCategoryProducts")}
    assert fetched == {9, 10, 1, 2}  # 2 new leaves + stalest ceil(9/4)=3 known {1, 99, 2}; 99 left the tree
    assert report["complete"] is True and report["leaves_seen"] == set(range(1, 11))
    assert set(known) - report["leaves_seen"] == {99}
