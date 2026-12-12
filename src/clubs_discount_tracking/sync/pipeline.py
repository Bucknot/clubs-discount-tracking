from __future__ import annotations

import gc
import logging
import sqlite3
import time
from typing import Any

from clubs_discount_tracking.auth.vault import AuthVault
from clubs_discount_tracking.config import Settings
from clubs_discount_tracking.connectors.base import BaseConnector
from clubs_discount_tracking.connectors.registry import build_connectors
from clubs_discount_tracking.db.repository import Repository
from clubs_discount_tracking.models import SyncStatus, utc_now_iso
from clubs_discount_tracking.normalization.entity_resolver import EntityResolver
from clubs_discount_tracking.observability import get_metrics, get_process_rss_mb
from clubs_discount_tracking.search.embedder import LazyLocalEmbedder

logger = logging.getLogger(__name__)


def run_sync(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    connector_ids: list[str] | None = None,
    include_auth: bool = True,
    skip_embeddings: bool = False,
    force: bool = False,
    max_pages: int | None = None,
) -> dict[str, Any]:
    """
    Sequential, memory-disciplined nightly sync pipeline:
      1. Seed/refresh Tier 4 curated YAML rules (clubs, instruments, aliases, standing discounts)
      2. Execute connectors ONE AT A TIME (Tier 1 -> Tier 2 -> Tier 3)
      3. Enforce regression quarantine guard before replacing any club's snapshot
      4. Incrementally embed ONLY newly added/changed offers (diff-only ONNX pass)
      5. Unload ONNX model & GC cleanly
    """
    repo = Repository(conn)
    rules_counts = repo.load_rules_dir(settings.rules_dir)
    resolver = EntityResolver(conn)

    vault = AuthVault(settings.vault_path, settings.vault_key_path, env_key=settings.vault_key)
    connectors = build_connectors(
        vault=vault,
        include_public=True,
        include_auth=include_auth,
        only_configured_auth=True,
        filter_ids=connector_ids,
    )

    pages_limit = max_pages or settings.max_pages_per_club
    run_results: list[dict[str, Any]] = []

    for connector in connectors:
        result = _run_single_connector(
            connector=connector,
            repo=repo,
            resolver=resolver,
            settings=settings,
            max_pages=pages_limit,
            force=force,
        )
        run_results.append(result)
        gc.collect()

    # Incremental diff-only embedding pass (only embeds offers missing from offers_vec)
    embedded_total = 0
    if not skip_embeddings and settings.enable_semantic_search:
        embedded_total = embed_missing_offers(conn, settings)

    return {
        "rules_loaded": rules_counts,
        "connectors_run": len(run_results),
        "embedded_new_offers": embedded_total,
        "results": run_results,
    }


def _run_single_connector(
    *,
    connector: BaseConnector,
    repo: Repository,
    resolver: EntityResolver,
    settings: Settings,
    max_pages: int,
    force: bool,
) -> dict[str, Any]:
    started_at = utc_now_iso()
    t0 = time.perf_counter()
    metrics = get_metrics()
    logger.info("Running connector %s (club=%s, tier=%d)", connector.connector_id, connector.club_id, connector.tier)
    payload = connector.fetch(max_pages=max_pages, timeout=settings.http_timeout_seconds)
    fetch_ms = int((time.perf_counter() - t0) * 1000)

    if payload.status != SyncStatus.SUCCESS:
        metrics.inc("cdt_sync_runs_total", club=connector.club_id, status=payload.status.value)
        repo.record_sync_run(
            club_id=connector.club_id,
            started_at=started_at,
            status=payload.status,
            duration_ms=fetch_ms,
            diagnostics={"connector_id": connector.connector_id, "fetch_ms": fetch_ms, "rss_mb": get_process_rss_mb()},
            error_message=payload.error_message,
        )
        return {
            "connector_id": connector.connector_id,
            "club_id": connector.club_id,
            "status": payload.status.value,
            "duration_ms": fetch_ms,
            "error": payload.error_message,
        }

    t_up0 = time.perf_counter()
    # 1. Upsert multi-brand instrument merchants (e.g. Hever Teamim & Giftcard)
    inst_total = 0
    if payload.instruments:
        inst_stats = repo.upsert_verified_instruments(payload.instruments, payload.instrument_family_prefix)
        logger.info("[%s] verified instrument discounts: %s", connector.connector_id, inst_stats)
    for inst_id, items in payload.instrument_merchants.items():
        if items:
            inst_total += repo.upsert_instrument_merchants(inst_id, items, resolver)

    # 2. Check regression guard before upserting direct offers
    fetched_offers = len(payload.offers)
    ok_to_swap, prev_active = (True, repo.count_active_offers(connector.club_id)) if payload.partial else repo.check_regression_guard(
        connector.club_id,
        fetched_offers,
        min_baseline=settings.regression_min_baseline,
        drop_threshold=settings.regression_drop_threshold,
        force=force,
    )

    if not ok_to_swap and fetched_offers == 0 and inst_total > 0:
        # Connector is instrument-only (e.g. hvr_public); don't quarantine direct offers
        ok_to_swap = True

    if not ok_to_swap:
        total_ms = int((time.perf_counter() - t0) * 1000)
        msg = (
            f"Quarantined {connector.connector_id}: fetched {fetched_offers} offers vs "
            f"{prev_active} previously active (<{int(settings.regression_drop_threshold * 100)}% baseline). "
            "Preserving previous snapshot."
        )
        logger.warning(msg)
        metrics.inc("cdt_sync_runs_total", club=connector.club_id, status=SyncStatus.QUARANTINED.value)
        repo.record_sync_run(
            club_id=connector.club_id,
            started_at=started_at,
            status=SyncStatus.QUARANTINED,
            fetched_count=fetched_offers,
            prev_active_count=prev_active,
            duration_ms=total_ms,
            diagnostics={"connector_id": connector.connector_id, "fetch_ms": fetch_ms, "rss_mb": get_process_rss_mb()},
            error_message=msg,
        )
        return {
            "connector_id": connector.connector_id,
            "club_id": connector.club_id,
            "status": SyncStatus.QUARANTINED.value,
            "fetched_offers": fetched_offers,
            "prev_active": prev_active,
            "duration_ms": total_ms,
            "error": msg,
        }

    # Refresh merchant cache before upserting so long crawls see merchants added concurrently
    resolver.reload_cache()

    # Authenticated connectors on hybrid clubs layer on top of public offers
    deactivate_missing = not (connector.requires_auth and connector.club_id in ("htzone", "mami", "hvr", "poalim_wonder")) and (not payload.partial or payload.scope is not None)
    stats = (
        repo.upsert_offers(
            connector.club_id,
            payload.offers,
            resolver,
            deactivate_missing=deactivate_missing,
            scope=payload.scope,
        )
        if payload.offers or payload.scope is not None
        else {"added": 0, "updated": 0, "deactivated": 0}
    )
    connector.on_upsert_committed()
    upsert_ms = int((time.perf_counter() - t_up0) * 1000)
    total_ms = int((time.perf_counter() - t0) * 1000)
    metrics.inc("cdt_sync_runs_total", club=connector.club_id, status=SyncStatus.SUCCESS.value)
    metrics.observe_latency(f"sync_{connector.connector_id}", float(total_ms))

    repo.record_sync_run(
        club_id=connector.club_id,
        started_at=started_at,
        status=SyncStatus.SUCCESS,
        fetched_count=fetched_offers + inst_total,
        prev_active_count=prev_active,
        added_count=stats["added"],
        updated_count=stats["updated"],
        deactivated_count=stats["deactivated"],
        duration_ms=total_ms,
        diagnostics={
            "connector_id": connector.connector_id,
            "fetch_ms": fetch_ms,
            "upsert_ms": upsert_ms,
            "rss_mb": get_process_rss_mb(),
        },
    )
    logger.info(
        "Connector %s completed in %dms (fetch=%dms, upsert=%dms, offers=%d, inst=%d, rss=%.1fMB)",
        connector.connector_id,
        total_ms,
        fetch_ms,
        upsert_ms,
        fetched_offers,
        inst_total,
        get_process_rss_mb(),
    )
    return {
        "connector_id": connector.connector_id,
        "club_id": connector.club_id,
        "status": SyncStatus.SUCCESS.value,
        "fetched_offers": fetched_offers,
        "instrument_merchants": inst_total,
        "added": stats["added"],
        "updated": stats["updated"],
        "deactivated": stats["deactivated"],
        "duration_ms": total_ms,
    }


def embed_missing_offers(conn: sqlite3.Connection, settings: Settings, batch_size: int = 64) -> int:
    repo = Repository(conn)
    embedder = LazyLocalEmbedder(
        model_name=settings.embedding_model,
        threads=settings.onnx_threads,
        idle_unload_seconds=0,
        enabled=settings.enable_semantic_search,
    )
    total = 0
    try:
        while True:
            rows = repo.get_offers_missing_embeddings(limit=batch_size)
            if not rows:
                break
            passages = [
                " | ".join(
                    p
                    for p in (
                        r["canonical_name_he"] or r["raw_merchant_name"] or "",
                        r["canonical_name_en"] or "",
                        r["title"] or "",
                        r["category"] or "",
                        (r["description"] or "")[:240],
                    )
                    if p
                )
                for r in rows
            ]
            vectors = embedder.embed_passages(passages, batch_size=32)
            if not vectors:
                break
            pairs = [(r["id"], vec) for r, vec in zip(rows, vectors)]
            total += repo.upsert_embeddings(pairs)
    except Exception as exc:
        logger.warning("Local embedding pass skipped/incomplete: %s", exc)
    finally:
        embedder.unload()
        gc.collect()
    return total
