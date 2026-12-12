"""Regression: an instrument (gift card / voucher) is never offered at a merchant unless the issuer's own
published chain list names that merchant (per-link source_url). Reported bug: compare_merchant("דלתא")
returned Behatsdaa / Mizrahi Executive / HTZone gift cards although Delta is on none of their lists."""
from __future__ import annotations

from pathlib import Path

from clubs_discount_tracking.db.connection import init_db
from clubs_discount_tracking.db.repository import Repository
from clubs_discount_tracking.models import RawInstrumentMerchant, RawOffer
from clubs_discount_tracking.normalization.entity_resolver import EntityResolver
from clubs_discount_tracking.search.engine import SearchEngine

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"


def _db():
    conn = init_db(":memory:")
    repo = Repository(conn)
    repo.load_rules_dir(RULES_DIR)
    return conn, repo, EntityResolver(conn)


def _delta_offer(resolver, repo):
    repo.upsert_offers(
        "mami",
        [RawOffer(club_id="mami", external_id="delta-1", title="10% הנחה בדלתא", description="הטבה בדלתא",
                  raw_merchant_name="דלתא", category="fashion", source_url="https://example.test/delta")],
        resolver,
    )


def test_rules_never_create_instrument_links():
    conn, _, _ = _db()
    assert conn.execute("SELECT COUNT(*) FROM instrument_merchants").fetchone()[0] == 0
    # every instrument declares whether its percent is an estimate
    assert conn.execute("SELECT COUNT(*) FROM multi_brand_instruments WHERE discount_is_estimate IS NULL").fetchone()[0] == 0
    conn.close()


def test_delta_is_not_matched_by_unlisted_instruments():
    conn, repo, resolver = _db()
    _delta_offer(resolver, repo)
    res = SearchEngine(conn, embedder=None).compare_merchant(
        "דלתא", clubs=["behatsdaa", "mizrahi_tefahot", "htzone", "mami"]
    )
    kinds = {d["kind"] for d in res["my_wallet_deals"] + res["other_club_deals"]}
    assert "multi_brand_instrument" not in kinds
    assert res["best_deal"] is not None and res["best_deal"]["kind"] == "direct_offer"
    conn.close()


def test_links_without_source_url_are_rejected_and_sourced_ones_are_flagged():
    conn, repo, resolver = _db()
    _delta_offer(resolver, repo)
    repo.upsert_instrument_merchants(
        "mizrahi_executive_giftcard",
        [RawInstrumentMerchant(instrument_id="mizrahi_executive_giftcard", raw_merchant_name="דלתא")],  # no source_url
        resolver,
    )
    assert conn.execute("SELECT COUNT(*) FROM instrument_merchants").fetchone()[0] == 0

    repo.upsert_instrument_merchants(
        "tav_hazahav",
        [RawInstrumentMerchant(instrument_id="tav_hazahav", raw_merchant_name="דלתא", source_url="https://issuer.example/list")],
        resolver,
    )
    res = SearchEngine(conn, embedder=None).compare_merchant("דלתא", clubs=["shufersal_card", "mami"])
    inst = [d for d in res["my_wallet_deals"] + res["other_club_deals"] if d["kind"] == "multi_brand_instrument"]
    assert [d["id"].split("::")[1] for d in inst] == ["tav_hazahav"]
    assert inst[0]["acceptance_source_url"] == "https://issuer.example/list"
    assert inst[0]["is_estimate"] is True and "ESTIMATE" in inst[0]["terms_summary"]
    conn.close()


def test_issuer_list_refresh_drops_merchants_no_longer_listed():
    conn, repo, resolver = _db()
    mk = lambda n: RawInstrumentMerchant(instrument_id="htzone_all", raw_merchant_name=n, source_url="https://issuer.example/vz")
    repo.upsert_instrument_merchants("htzone_all", [mk("פוקס"), mk("קסטרו")], resolver)
    repo.upsert_instrument_merchants("htzone_all", [mk("פוקס")], resolver)
    assert conn.execute("SELECT COUNT(*) FROM instrument_merchants WHERE instrument_id='htzone_all'").fetchone()[0] == 1
    conn.close()


def test_migration_purges_legacy_unsourced_links(tmp_path):
    db = tmp_path / "legacy.db"
    conn, repo, resolver = None, None, None
    conn = init_db(db)
    repo = Repository(conn)
    repo.load_rules_dir(RULES_DIR)
    mid = EntityResolver(conn).resolve_or_create("דלתא", source="curated_instrument")
    conn.execute(
        "INSERT INTO instrument_merchants (instrument_id, merchant_id, last_seen_at, source_url) VALUES ('mizrahi_executive_giftcard', ?, 'x', NULL)",
        (mid,),
    )
    conn.commit()
    conn.close()
    conn = init_db(db)  # re-open runs the migration/purge
    assert conn.execute("SELECT COUNT(*) FROM instrument_merchants").fetchone()[0] == 0
    conn.close()
