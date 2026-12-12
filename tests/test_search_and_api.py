from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from clubs_discount_tracking.config import Settings
from clubs_discount_tracking.db.connection import init_db
from clubs_discount_tracking.db.repository import Repository
from clubs_discount_tracking.models import RawInstrument, RawInstrumentMerchant, RawOffer
from clubs_discount_tracking.normalization.entity_resolver import EntityResolver
from clubs_discount_tracking.search.engine import SearchEngine
from clubs_discount_tracking.server.api import create_app
from clubs_discount_tracking.server.mcp_server import ServiceRuntime

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"


def _seed_test_db():
    conn = init_db(":memory:")
    repo = Repository(conn)
    repo.load_rules_dir(RULES_DIR)
    resolver = EntityResolver(conn)

    repo.upsert_offers(
        "isracard",
        [
            RawOffer(
                club_id="isracard",
                external_id="fox-10",
                title="10% הנחה בפוקס אונליין",
                description="הטבה ברשת פוקס באתר בלבד",
                raw_merchant_name="פוקס",
                category="fashion",
                terms_raw="10% הנחה באתר בלבד, ללא כפל מבצעים",
                source_url="https://benefits.isracard.co.il/fox",
            ),
            RawOffer(
                club_id="isracard",
                external_id="cinema-1plus1",
                title="כרטיס קולנוע 1+1 בסינמה סיטי",
                description="הטבת קולנוע בסניפי סינמה סיטי",
                raw_merchant_name="סינמה סיטי",
                category="cinema",
                cities=["תל אביב", "ראשון לציון"],
                terms_raw="1+1 מותנה בהוצאה חודשית של 1,500 ש\"ח",
                source_url="https://benefits.isracard.co.il/cinema",
            ),
        ],
        resolver,
    )
    repo.upsert_offers(
        "mami",
        [
            RawOffer(
                club_id="mami",
                external_id="fox-mami-12",
                title="12% הנחה ברשת פוקס לחברי מועדון מאמי",
                description="קוד קופון בלעדי בפוקס",
                raw_merchant_name="Fox",
                category="fashion",
                source_url="https://www.hi-mami.com/brands/fox",
            )
        ],
        resolver,
    )
    # Instrument acceptance is only ever created from an issuer-published list with a per-link source_url.
    repo.upsert_verified_instruments(
        [RawInstrument(instrument_id="behatsdaa_wallet_1", club_id="behatsdaa", discount_percent=20.0,
                       source_url="https://issuer.example/behatsdaa/info", name_he="ארנק רשתות 20%")]
    )
    for inst_id, url in (
        ("behatsdaa_wallet_1", "https://issuer.example/behatsdaa/chains"),
        ("mizrahi_executive_giftcard", "https://issuer.example/mizrahi/chains"),
    ):
        repo.upsert_instrument_merchants(
            inst_id,
            [RawInstrumentMerchant(instrument_id=inst_id, raw_merchant_name="פוקס", source_url=url)],
            resolver,
        )
    return conn, repo


def test_compare_merchant_ranks_two_hop_above_smaller_direct_coupon():
    conn, _ = _seed_test_db()
    engine = SearchEngine(conn, embedder=None)

    # User holds user-priority clubs: behatsdaa (20% giftcard), mizrahi_tefahot (15% giftcard), htzone (14%), mami (12%)
    res = engine.compare_merchant(
        "Fox",
        purchase_amount_nis=300.0,
        clubs=["behatsdaa", "mizrahi_tefahot", "htzone", "mami", "isracard"],
    )
    assert res["best_deal"] is not None
    assert res["best_deal"]["club_id"] == "behatsdaa"
    assert res["best_deal"]["kind"] == "multi_brand_instrument"
    assert res["best_deal"]["economics"]["estimated_savings_nis"] == 60.0
    assert res["best_deal"]["acceptance_source_url"] == "https://issuer.example/behatsdaa/chains"
    assert res["best_deal"]["is_estimate"] is False  # read from the issuer
    assert res["best_deal"]["discount_source_url"] == "https://issuer.example/behatsdaa/info"

    # Check Mizrahi Tefahot 15% Executive Gift Card beats Mami 12% and Isracard 10%
    club_order = [d["club_id"] for d in res["my_wallet_deals"]]
    assert club_order.index("behatsdaa") < club_order.index("mizrahi_tefahot") < club_order.index("mami")
    conn.close()


def test_hybrid_search_and_city_benefits_with_sqlite_vec():
    conn, repo = _seed_test_db()
    # Insert a synthetic 384-dim vector to test sqlite-vec query path offline
    offer_row = conn.execute("SELECT id FROM offers WHERE external_id = 'cinema-1plus1'").fetchone()
    unit_vec = [0.0] * 384
    unit_vec[0] = 1.0
    repo.upsert_embeddings([(offer_row["id"], unit_vec)])

    class _FakeEmbedder:
        enabled = True
        is_loaded = False

        def embed_query(self, q: str):
            return unit_vec

    engine = SearchEngine(conn, embedder=_FakeEmbedder())  # type: ignore[arg-type]
    hits = engine.search_benefits("קולנוע", limit=5)
    assert len(hits) >= 1
    assert hits[0].merchant_id == "cinema_city"

    city_hits = engine.find_city_benefits("תל אביב")
    assert any(h.merchant_id == "cinema_city" for h in city_hits)
    conn.close()


def test_regression_quarantine_guard():
    conn, repo = _seed_test_db()
    resolver = EntityResolver(conn)
    # Seed 15 offers for 'yoter'
    repo.upsert_offers(
        "yoter",
        [
            RawOffer(
                club_id="yoter",
                external_id=f"y-{i}",
                title=f"הטבה {i} - 20% הנחה",
                raw_merchant_name=f"חנות {i}",
                source_url=f"https://yoter.co.il/sale/{i}",
            )
            for i in range(15)
        ],
        resolver,
    )
    ok, prev = repo.check_regression_guard("yoter", fetched_count=2, min_baseline=10, drop_threshold=0.4)
    assert prev == 15
    assert ok is False

    ok_force, _ = repo.check_regression_guard("yoter", fetched_count=2, min_baseline=10, drop_threshold=0.4, force=True)
    assert ok_force is True
    conn.close()


def test_fastapi_endpoints_and_bearer_auth():
    conn, _ = _seed_test_db()
    settings = Settings(rules_dir=RULES_DIR, enable_semantic_search=False, api_token="secret-token")
    runtime = ServiceRuntime(settings=settings, conn=conn)
    app = create_app(runtime=runtime)

    with TestClient(app) as client:
        # /healthz is open
        assert client.get("/healthz").status_code == 200
        # /v1/* requires bearer token when configured
        assert client.get("/v1/clubs").status_code == 401

        hdr = {"Authorization": "Bearer secret-token"}
        r_clubs = client.get("/v1/clubs", headers=hdr)
        assert r_clubs.status_code == 200
        assert any(c["id"] == "behatsdaa" for c in r_clubs.json())

        # Save user's priority wallet
        r_wal = client.put(
            "/v1/wallet",
            headers=hdr,
            json={"club_ids": ["behatsdaa", "htzone", "bituach_yashir", "mizrahi_tefahot", "mami"]},
        )
        assert r_wal.status_code == 200
        assert "mizrahi_tefahot" in r_wal.json()["club_ids"]

        # Compare merchant using saved default wallet
        r_cmp = client.get("/v1/compare", params={"merchant": "קסטרו", "amount": 200}, headers=hdr)
        assert r_cmp.status_code == 200
        body = r_cmp.json()
        # No issuer chain list was synced in this DB -> no instrument may be offered (no guessed acceptance).
        assert body["best_deal"] is None

        # Search endpoint
        r_srch = client.get("/v1/search", params={"q": "רולדין"}, headers=hdr)
        assert r_srch.status_code == 200
        assert any(d["club_id"] == "bituach_yashir" for d in r_srch.json())

        # MCP Streamable HTTP endpoint (/mcp) tools/list + tools/call
        mcp_hdr = {**hdr, "Accept": "application/json, text/event-stream"}
        r_list = client.post(
            "/mcp",
            headers=mcp_hdr,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert r_list.status_code == 200
        tool_names = [t["name"] for t in r_list.json()["result"]["tools"]]
        assert "compare_merchant" in tool_names
        assert "search_benefits" in tool_names

        r_call = client.post(
            "/mcp",
            headers=mcp_hdr,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "compare_merchant", "arguments": {"merchant_name": "Fox", "purchase_amount_nis": 300}},
            },
        )
        assert r_call.status_code == 200
        assert "behatsdaa" in str(r_call.json())
    conn.close()


def test_scoped_upsert_only_deactivates_inside_scope():
    conn = init_db(":memory:")
    repo = Repository(conn)
    repo.load_rules_dir(RULES_DIR)
    resolver = EntityResolver(conn)

    def offer(ext: str) -> RawOffer:
        return RawOffer(club_id="behatsdaa", external_id=ext, title=f"offer {ext}", raw_merchant_name="m", terms_raw="t", source_url="https://x/1")

    repo.upsert_offers("behatsdaa", [offer("api::behatsdaa::1::a"), offer("api::behatsdaa::1::b"), offer("api::behatsdaa::2::a"), offer("api::behatsdaa::3")], resolver)
    # category 1 was re-read and lost variant b; category 3 vanished from the tree; category 2 was not touched
    scope = lambda ext: ext.split("::")[2] in {"1", "3"}  # noqa: E731
    stats = repo.upsert_offers("behatsdaa", [offer("api::behatsdaa::1::a")], resolver, scope=scope)
    assert stats["deactivated"] == 2
    active = {r["external_id"] for r in conn.execute("SELECT external_id FROM offers WHERE is_active = 1 AND club_id = 'behatsdaa'")}
    assert active == {"api::behatsdaa::1::a", "api::behatsdaa::2::a"}
    # nothing returned but a retired category is still processed
    assert repo.upsert_offers("behatsdaa", [], resolver, scope=lambda e: e.endswith("::2::a"))["deactivated"] == 1
