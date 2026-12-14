from __future__ import annotations

import json
import re
import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from clubs_discount_tracking.db.repository import Repository, serialize_f32
from clubs_discount_tracking.models import BenefitType, DealResult
from clubs_discount_tracking.normalization.economics import compute_effective_savings
from clubs_discount_tracking.normalization.entity_resolver import EntityResolver
from clubs_discount_tracking.normalization.hebrew import expand_fts_tokens, normalize_text
from clubs_discount_tracking.observability import get_metrics, get_recent_error_logs
from clubs_discount_tracking.search.embedder import LazyLocalEmbedder

logger = logging.getLogger(__name__)


def _is_stale(last_seen_iso: str | None, stale_after_hours: int = 48) -> bool:
    if not last_seen_iso:
        return False
    try:
        # Handle date-only YYYY-MM-DD (curated rules) without flagging as stale
        if len(last_seen_iso) == 10:
            return False
        dt = datetime.fromisoformat(last_seen_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - dt > timedelta(hours=stale_after_hours)
    except ValueError:
        return False


def _build_fts_queries(raw_query: str) -> tuple[str, str]:
    """
    Return (strict_and_query, relaxed_or_query).
    For multi-word brand/product queries like 'פאפא גונס', AND runs first for high precision.
    """
    norm_tokens = [t for t in normalize_text(raw_query).split() if len(t) >= 2]
    if not norm_tokens:
        return "", ""
    and_q = " AND ".join(f'"{tok}"*' for tok in norm_tokens[:6]) if len(norm_tokens) >= 2 else f'"{norm_tokens[0]}"*'
    exp_tokens = [t for t in expand_fts_tokens(raw_query).split() if len(t) >= 2]
    or_q = " OR ".join(f'"{tok}"*' for tok in exp_tokens[:10])
    return and_q, or_q


PLUS_EXCLUSIVE_MARK = "בלעדי לחברות מאמי plus"
_MAMI_PLUS_TEXT_RE = re.compile(r"בלעדי\s+(?:ל|לחברות\s+|ללקוחות\s+|למנויות\s+)?מאמי\s*(?:plus|פלוס)", re.IGNORECASE)


def is_mami_plus_exclusive(club_id: str | None, external_id: str | None, title: str | None, terms: str | None, description: str | None = None) -> bool:
    """A Mami offer that only Mami Plus members can use.

    Mami Money accrual offers (external_id 'accrual::...') are for Mami Card holders and are never treated as
    Plus-exclusive, even though their terms cite the Mami Plus / Mami Card regulations.
    """
    if (club_id or "") != "mami":
        return False
    if (external_id or "").startswith("accrual::"):
        return False
    text = " ".join(x for x in (title, terms, description) if x)
    return PLUS_EXCLUSIVE_MARK in text or bool(_MAMI_PLUS_TEXT_RE.search(text))


def is_mami_card_accrual(club_id: str | None, external_id: str | None) -> bool:
    return (club_id or "") == "mami" and (external_id or "").startswith("accrual::")


class SearchEngine:
    def __init__(
        self,
        conn: sqlite3.Connection,
        embedder: LazyLocalEmbedder | None = None,
        stale_after_hours: int = 48,
    ) -> None:
        self.conn = conn
        self.repo = Repository(conn)
        self.resolver = EntityResolver(conn)
        self.embedder = embedder
        self.stale_after_hours = stale_after_hours
        self._db_lock = threading.RLock()

    def refresh_entity_cache(self) -> None:
        self.resolver.reload_cache()

    def _effective_wallet(self, clubs: list[str] | None) -> set[str]:
        if clubs is not None:
            return {c.strip().lower() for c in clubs if c.strip()}
        profile = self.repo.get_wallet_profile("default")
        return {c.lower() for c in profile.get("club_ids", [])}

    def _mami_settings(self) -> dict[str, Any]:
        """Household Mami settings from the saved wallet: tier ('regular' | 'plus') and whether a Mami Card is held."""
        profile = self.repo.get_wallet_profile("default")
        settings = profile.get("settings") or {}
        tier = str(settings.get("mami_tier") or "regular").lower()
        return {"mami_tier": "plus" if tier == "plus" else "regular", "mami_card": bool(settings.get("mami_card", True))}

    def _hide_plus(self) -> bool:
        return self._mami_settings()["mami_tier"] != "plus"

    def _drop_plus_exclusive(self, deals: list[DealResult]) -> list[DealResult]:
        if not self._hide_plus():
            return deals
        return [d for d in deals if not d.mami_plus_exclusive]

    def _offer_row_to_deal(
        self,
        row: sqlite3.Row,
        *,
        purchase_amount_nis: float | None,
        wallet: set[str],
        search_score: float = 0.0,
    ) -> DealResult:
        cities = json.loads(row["cities_json"]) if row["cities_json"] else []
        stale = _is_stale(row["last_seen_at"], self.stale_after_hours)
        in_wallet = (not wallet) or (row["club_id"] in wallet)
        dbl = None if row["double_discount_allowed"] is None else bool(row["double_discount_allowed"])
        econ = compute_effective_savings(
            benefit_type=row["benefit_type"],
            discount_percent=row["discount_percent"],
            discount_amount_nis=row["discount_amount_nis"],
            original_price_nis=row["original_price_nis"],
            club_price_nis=row["club_price_nis"],
            min_spend_nis=row["min_spend_nis"],
            max_discount_nis=row["max_discount_nis"],
            requires_monthly_card_spend_nis=row["requires_monthly_card_spend_nis"],
            double_discount_allowed=dbl,
            purchase_amount_nis=purchase_amount_nis,
            is_stale=stale,
            in_user_wallet=in_wallet,
        )
        return DealResult(
            kind="direct_offer",
            id=row["id"],
            club_id=row["club_id"],
            club_name_en=row["club_name_en"],
            club_name_he=row["club_name_he"],
            title=row["title"],
            merchant_id=row["merchant_id"],
            merchant_name_he=row["canonical_name_he"] or row["raw_merchant_name"],
            merchant_name_en=row["canonical_name_en"],
            benefit_type=row["benefit_type"],
            channel=row["channel"] or "both",
            original_price_nis=row["original_price_nis"],
            club_price_nis=row["club_price_nis"],
            discount_percent=row["discount_percent"],
            discount_amount_nis=row["discount_amount_nis"],
            min_spend_nis=row["min_spend_nis"],
            max_discount_nis=row["max_discount_nis"],
            double_discount_allowed=dbl,
            cities=cities,
            terms_summary=(row["terms_raw"] or row["description"] or "")[:400],
            source_url=row["source_url"],
            last_seen_at=row["last_seen_at"],
            is_stale=stale,
            in_user_wallet=in_wallet,
            economics=econ,
            search_score=round(search_score, 4),
            mami_plus_exclusive=is_mami_plus_exclusive(
                row["club_id"], row["external_id"], row["title"], row["terms_raw"], row["description"]
            ),
            requires_mami_card=is_mami_card_accrual(row["club_id"], row["external_id"]),
        )

    def _instrument_row_to_deal(
        self,
        row: sqlite3.Row,
        *,
        purchase_amount_nis: float | None,
        wallet: set[str],
        search_score: float = 0.0,
    ) -> DealResult:
        cities = json.loads(row["cities_json"]) if row["cities_json"] else []
        stale = _is_stale(row["last_seen_at"], self.stale_after_hours)
        in_wallet = (not wallet) or (row["club_id"] in wallet)
        dbl = None if row["double_discount_allowed"] is None else bool(row["double_discount_allowed"])
        channel = "both" if row["is_online"] else (row["inst_channel"] or "in_store")
        econ = compute_effective_savings(
            benefit_type=BenefitType.GIFTCARD_LOAD_DISCOUNT.value,
            discount_percent=row["discount_percent"],
            monthly_cap_nis=row["monthly_load_cap_nis"],
            max_discount_nis=row["per_tx_cap_nis"],
            double_discount_allowed=dbl,
            purchase_amount_nis=purchase_amount_nis,
            is_stale=stale,
            in_user_wallet=in_wallet,
        )
        lim = row["limitations"] or ""
        verified_at = row["discount_verified_at"]
        is_est = bool(row["discount_is_estimate"]) or not verified_at
        est_note = row["estimate_note"] or ""
        if not is_est and _is_stale(verified_at, 24 * 7):
            # A percent read from the issuer more than a week ago is shown as an estimate until re-read.
            is_est = True
            est_note = f"Discount percent last read from the issuer on {str(verified_at)[:10]} (stale). {est_note}".strip()
        elif is_est and not est_note:
            est_note = "Discount percent is an estimate, not read live from the issuer."
        if not is_est:
            est_note = ""  # verified: the read-from note lives in discount_source_url / terms
        link_src = (row["link_source_url"] or "").strip()
        terms = " | ".join(p for p in (row["terms_summary"] or "", lim, row["online_limitations"] or "") if p)
        if is_est:
            terms = f"[ESTIMATE - percent not verified] {terms}"
        return DealResult(
            kind="multi_brand_instrument",
            id=f"inst::{row['instrument_id']}::{row['merchant_id']}",
            club_id=row["club_id"],
            club_name_en=row["club_name_en"],
            club_name_he=row["club_name_he"],
            title=f"{row['inst_name_he']} @ {row['canonical_name_he']}",
            merchant_id=row["merchant_id"],
            merchant_name_he=row["canonical_name_he"],
            merchant_name_en=row["canonical_name_en"],
            benefit_type=BenefitType.GIFTCARD_LOAD_DISCOUNT.value,
            channel=channel,
            discount_percent=row["discount_percent"],
            max_discount_nis=row["monthly_load_cap_nis"],
            double_discount_allowed=dbl,
            cities=cities[:20],
            terms_summary=terms[:400],
            source_url=link_src or row["source_url"] or "",
            last_seen_at=row["last_seen_at"],
            is_stale=stale,
            in_user_wallet=in_wallet,
            economics=econ,
            search_score=round(search_score, 4),
            is_estimate=is_est,
            estimate_note=est_note,
            acceptance_source_url=link_src,
            discount_source_url=(row["discount_source_url"] or "") if verified_at else "",
            discount_verified_at=verified_at,
        )

    def _mami_card_recommendation(
        self,
        my_deals: list[DealResult],
        purchase_amount_nis: float | None,
        settings: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Recommend paying with the Mami Card when the merchant accrues Mami Money.

        The accrual is stacked on top of the best non-Plus Mami discount / price deal that allows combining
        (a deal whose terms say 'ללא כפל' is not stacked). Plus-exclusive offers are already removed for a
        regular-tier wallet before this runs.
        """
        if not settings.get("mami_card", True):
            return None
        accruals = [d for d in my_deals if d.requires_mami_card and d.discount_percent]
        if not accruals:
            return None
        acc = max(accruals, key=lambda d: d.discount_percent or 0.0)
        pct = float(acc.discount_percent or 0.0)

        candidates = [
            d
            for d in my_deals
            if d.club_id == "mami"
            and not d.requires_mami_card
            and not d.mami_plus_exclusive
            and d.economics.eligible
            and (d.economics.effective_discount_percent or 0.0) > 0
            and not d.id.startswith("standing")
        ]
        base = max(candidates, key=lambda d: d.economics.effective_discount_percent, default=None)
        base_blocks_stack = False
        if base is not None:
            base_blocks_stack = base.double_discount_allowed is False and not re.search(
                r"ללא כפל קופונים|ללא כפל מבצעים|ללא כפל הנחות", base.terms_summary or ""
            ) or (
                base.double_discount_allowed is False
                and bool(re.search(r"לא כולל צבירה|ללא צבירה|לא ניתן לשלב.*צביר", base.terms_summary or ""))
            )
        # 'ללא כפל קופונים' restricts coupons, not card accrual: Mami lists the accrual on the same campaign card.
        stacked = base is not None and not base_blocks_stack
        base_pct = float(base.economics.effective_discount_percent) if (stacked and base is not None) else 0.0

        combined_pct = round(100.0 - (100.0 - base_pct) * (1.0 - pct / 100.0), 2)
        caveat = None
        for d in [acc] + ([base] if base is not None else []):
            if "תהליך הטמעה" in (d.terms_summary or ""):
                caveat = "מנגנון התגמול במותג זה נמצא בתהליך הטמעה ויהיה זמין בהמשך (לפי עמוד ההטבה במאמי) - ייתכן שהצבירה עדיין לא פעילה."
                break

        out: dict[str, Any] = {
            "pay_with": "Mami Card",
            "recommend": True,
            "accrual_percent": pct,
            "accrual_benefit_id": acc.id,
            "accrual_source_url": acc.source_url,
            "stacked_with_discount": None,
            "combined_effective_percent": combined_pct,
            "estimated_accrual_nis": None,
            "estimated_total_benefit_nis": None,
            "caveat": caveat,
        }
        if stacked and base is not None:
            out["stacked_with_discount"] = {
                "benefit_id": base.id,
                "title": base.title,
                "effective_discount_percent": round(base_pct, 2),
                "double_discount_allowed": base.double_discount_allowed,
                "source_url": base.source_url,
            }
        elif base is not None:
            out["not_stacked_reason"] = f"'{base.title}' does not allow combining with other benefits"

        if purchase_amount_nis is not None and purchase_amount_nis > 0:
            paid = purchase_amount_nis * (1.0 - base_pct / 100.0)
            accrual_nis = round(paid * pct / 100.0, 2)
            out["estimated_accrual_nis"] = accrual_nis
            out["estimated_total_benefit_nis"] = round(purchase_amount_nis - paid + accrual_nis, 2)
            out["purchase_amount_nis"] = purchase_amount_nis

        merchant = acc.merchant_name_he or acc.merchant_name_en or ""
        msg = f"כדאי לשלם עם כרטיס Mami Card: צבירה של {pct:g}% Mami Money ב-{merchant}."
        if stacked and base is not None:
            msg += f" משתלב עם '{base.title}' ({base_pct:g}%); הטבה אפקטיבית משולבת כ-{combined_pct:g}%."
        if out["estimated_accrual_nis"] is not None:
            msg += f" צבירה משוערת: {out['estimated_accrual_nis']:g} ₪ (סה\"כ הטבה כ-{out['estimated_total_benefit_nis']:g} ₪)."
        msg += " הצבירה היא Mami Money למימוש בחנות מאמי, לא הנחה מיידית בקופה."
        if caveat:
            msg += " " + caveat
        out["message_he"] = msg
        return out

    def _fetch_merchant_deals(
        self,
        merchant_ids: list[str],
        *,
        purchase_amount_nis: float | None,
        wallet: set[str],
        channel: str = "any",
        include_giftcards: bool = True,
        city: str | None = None,
    ) -> list[DealResult]:
        if not merchant_ids:
            return []
        placeholders = ",".join("?" for _ in merchant_ids)

        # Also include sibling group deals if applicable (e.g. DreamCard / Fox Group)
        deals: list[DealResult] = []
        offer_rows = self.conn.execute(
            f"""
            SELECT o.*, c.name_en AS club_name_en, c.name_he AS club_name_he,
                   m.canonical_name_he, m.canonical_name_en
            FROM offers o
            JOIN clubs c ON c.id = o.club_id
            LEFT JOIN merchants m ON m.id = o.merchant_id
            WHERE o.is_active = 1 AND o.merchant_id IN ({placeholders})
            """,
            merchant_ids,
        ).fetchall()

        norm_city = normalize_text(city) if city else ""
        for r in offer_rows:
            if channel != "any" and r["channel"] not in ("both", channel):
                continue
            if norm_city and r["cities_json"]:
                if norm_city not in normalize_text(r["cities_json"]):
                    continue
            deals.append(
                self._offer_row_to_deal(
                    r, purchase_amount_nis=purchase_amount_nis, wallet=wallet, search_score=1.0
                )
            )

        if include_giftcards:
            inst_rows = self.conn.execute(
                f"""
                SELECT im.instrument_id, im.merchant_id, im.limitations, im.is_online,
                       im.online_limitations, im.cities_json, im.last_seen_at,
                       i.club_id, i.name_he AS inst_name_he, i.name_en AS inst_name_en,
                       i.discount_percent, i.monthly_load_cap_nis, i.per_tx_cap_nis,
                       i.double_discount_allowed, i.channel AS inst_channel,
                       i.terms_summary, i.source_url, im.source_url AS link_source_url,
                       i.discount_is_estimate, i.estimate_note, i.discount_verified_at, i.discount_source_url,
                       c.name_en AS club_name_en, c.name_he AS club_name_he,
                       m.canonical_name_he, m.canonical_name_en
                FROM instrument_merchants im
                JOIN multi_brand_instruments i ON i.id = im.instrument_id
                JOIN clubs c ON c.id = i.club_id
                JOIN merchants m ON m.id = im.merchant_id
                WHERE im.merchant_id IN ({placeholders})
                  AND im.source_url IS NOT NULL AND TRIM(im.source_url) != ''
                """,
                merchant_ids,
            ).fetchall()
            for r in inst_rows:
                eff_ch = "both" if r["is_online"] else (r["inst_channel"] or "in_store")
                if channel == "online" and eff_ch == "in_store":
                    continue
                if channel == "in_store" and eff_ch == "online":
                    continue
                if norm_city and r["cities_json"]:
                    if norm_city not in normalize_text(r["cities_json"]):
                        continue
                deals.append(
                    self._instrument_row_to_deal(
                        r, purchase_amount_nis=purchase_amount_nis, wallet=wallet, search_score=1.0
                    )
                )

        return self._drop_plus_exclusive(deals)

    # ------------------------------------------------------------------
    # Public API / MCP Queries
    # ------------------------------------------------------------------
    def compare_merchant(
        self,
        merchant_query: str,
        *,
        purchase_amount_nis: float | None = None,
        clubs: list[str] | None = None,
        channel: str = "any",
        include_other_clubs: bool = False,
        limit: int = 25,
        debug: bool = False,
    ) -> dict[str, Any]:
        """
        Core comparison: find the single best deal for a merchant across direct
        offers, standing credit card discounts, and two-hop multi-brand gift cards.
        Zero ONNX overhead when merchant resolves deterministically!
        """
        t0 = time.perf_counter()
        metrics = get_metrics()
        with self._db_lock:
            return self._compare_merchant_locked(
                merchant_query,
                t0=t0,
                metrics=metrics,
                purchase_amount_nis=purchase_amount_nis,
                clubs=clubs,
                channel=channel,
                include_other_clubs=include_other_clubs,
                limit=limit,
                debug=debug,
            )

    def _compare_merchant_locked(
        self,
        merchant_query: str,
        *,
        t0: float,
        metrics: Any,
        purchase_amount_nis: float | None = None,
        clubs: list[str] | None = None,
        channel: str = "any",
        include_other_clubs: bool = False,
        limit: int = 25,
        debug: bool = False,
    ) -> dict[str, Any]:
        wallet = self._effective_wallet(clubs)
        candidates = self.resolver.resolve_query(merchant_query)
        matched_ids = [mid for mid, conf in candidates if conf >= 0.84][:3]
        t_resolve = (time.perf_counter() - t0) * 1000.0

        deals = self._fetch_merchant_deals(
            matched_ids,
            purchase_amount_nis=purchase_amount_nis,
            wallet=wallet,
            channel=channel,
            include_giftcards=True,
        )

        # Defense in depth: an instrument is never a deal without confirmed acceptance (issuer-published link).
        deals = [d for d in deals if d.kind != "multi_brand_instrument" or d.acceptance_source_url]

        used_fallback = False
        # Fallback to strict lexical-verified search if merchant wasn't in canonical table yet.
        # Reject unrelated semantic-only hits whose title/merchant do not contain the query tokens!
        if not deals:
            used_fallback = True
            fallback = self.search_benefits(
                merchant_query,
                clubs=list(wallet) if wallet and not include_other_clubs else None,
                purchase_amount_nis=purchase_amount_nis,
                include_giftcards=True,
                limit=max(1, min(limit, 100)),
            )
            q_tokens = [t for t in normalize_text(merchant_query).split() if len(t) >= 2]
            if q_tokens:
                strict_fallback: list[DealResult] = []
                for d in fallback:
                    hay = normalize_text(f"{d.title} {d.merchant_name_he or ''} {d.merchant_name_en or ''}")
                    if all(tok in hay for tok in q_tokens):
                        strict_fallback.append(d)
                deals = strict_fallback
            else:
                deals = fallback
            deals = [d for d in deals if d.kind != "multi_brand_instrument" or d.acceptance_source_url]
        else:
            deals.sort(key=lambda d: (d.economics.eligible, d.economics.rank_score), reverse=True)

        my_deals = [d for d in deals if d.in_user_wallet]
        other_deals = [d for d in deals if not d.in_user_wallet]

        resolved_merchants = []
        if matched_ids:
            ph = ",".join("?" for _ in matched_ids)
            for r in self.conn.execute(
                f"SELECT id, canonical_name_he, canonical_name_en, website_domain, primary_category FROM merchants WHERE id IN ({ph})",
                matched_ids,
            ):
                resolved_merchants.append(dict(r))

        total_ms = (time.perf_counter() - t0) * 1000.0
        metrics.inc("cdt_queries_total", op="compare_merchant")
        metrics.observe_latency("compare_merchant", total_ms)
        if not my_deals and not other_deals:
            metrics.inc("cdt_zero_result_queries_total", op="compare_merchant")
            metrics.record_zero_result("compare_merchant", merchant_query)
        logger.info(
            "compare_merchant query=%r amount=%s matched=%s deals=%d fallback=%s ms=%.1f",
            merchant_query,
            purchase_amount_nis,
            matched_ids,
            len(my_deals),
            used_fallback,
            total_ms,
        )

        capped = max(1, min(limit, 100))
        mami_settings = self._mami_settings()
        card_rec = self._mami_card_recommendation(my_deals, purchase_amount_nis, mami_settings)
        result: dict[str, Any] = {
            "query": merchant_query,
            "purchase_amount_nis": purchase_amount_nis,
            "channel": channel,
            "wallet_clubs": sorted(wallet),
            "mami_tier": mami_settings["mami_tier"],
            "mami_card": mami_settings["mami_card"],
            "mami_card_recommendation": card_rec,
            "resolved_merchants": resolved_merchants,
            "best_deal": my_deals[0].model_dump() if my_deals else None,
            "total_wallet_deals": len(my_deals),
            "my_wallet_deals": [d.model_dump() for d in my_deals[:capped]],
            "total_other_club_deals": len(other_deals),
            "other_club_deals": [d.model_dump() for d in other_deals[:capped]] if include_other_clubs else [],
        }
        if debug:
            result["debug_trace"] = {
                "normalized_query": normalize_text(merchant_query),
                "candidate_merchants": [{"merchant_id": m, "confidence": c} for m, c in candidates[:5]],
                "used_hybrid_fallback": used_fallback,
                "resolve_ms": round(t_resolve, 2),
                "total_ms": round(total_ms, 2),
            }
        return result

    def search_benefits(
        self,
        query: str,
        *,
        clubs: list[str] | None = None,
        category: str | None = None,
        city: str | None = None,
        purchase_amount_nis: float | None = None,
        include_giftcards: bool = True,
        limit: int = 10,
        debug_out: dict[str, Any] | None = None,
    ) -> list[DealResult]:
        """
        Hybrid RRF retrieval combining:
          Signal A: Exact/Alias/Fuzzy Merchant Resolution + Two-Hop Multi-Brand Cards
          Signal B: SQLite FTS5 BM25 (Hebrew prefix-expanded + English)
          Signal C: Local INT8 ONNX semantic vector search (sqlite-vec cosine)
        """
        t0 = time.perf_counter()
        metrics = get_metrics()
        with self._db_lock:
            return self._search_benefits_locked(
                query,
                t0=t0,
                metrics=metrics,
                clubs=clubs,
                category=category,
                city=city,
                purchase_amount_nis=purchase_amount_nis,
                include_giftcards=include_giftcards,
                limit=limit,
                debug_out=debug_out,
            )

    def _search_benefits_locked(
        self,
        query: str,
        *,
        t0: float,
        metrics: Any,
        clubs: list[str] | None = None,
        category: str | None = None,
        city: str | None = None,
        purchase_amount_nis: float | None = None,
        include_giftcards: bool = True,
        limit: int = 10,
        debug_out: dict[str, Any] | None = None,
    ) -> list[DealResult]:
        wallet = self._effective_wallet(clubs)
        filter_clubs = {c.strip().lower() for c in clubs if c.strip()} if clubs else None
        norm_city = normalize_text(city) if city else ""
        norm_cat = normalize_text(category) if category else ""

        rrf_k = 60.0
        offer_rrf: dict[str, float] = {}
        instrument_deals: dict[str, DealResult] = {}

        # --- Signal A: Merchant resolution + Two-Hop Instruments ---
        resolved = self.resolver.resolve_query(query)
        exact_merchant_match = bool(resolved and resolved[0][1] >= 0.95)
        top_merchant_ids = [mid for mid, conf in resolved if conf >= 0.85][:3]
        if top_merchant_ids:
            m_deals = self._fetch_merchant_deals(
                top_merchant_ids,
                purchase_amount_nis=purchase_amount_nis,
                wallet=wallet,
                include_giftcards=include_giftcards,
                city=city,
            )
            for idx, d in enumerate(m_deals):
                if filter_clubs and d.club_id not in filter_clubs:
                    continue
                rrf_score = 1.6 / (rrf_k + idx + 1)
                if d.kind == "direct_offer":
                    offer_rrf[d.id] = offer_rrf.get(d.id, 0.0) + rrf_score
                else:
                    d.search_score = round(rrf_score, 4)
                    instrument_deals[d.id] = d

        # --- Signal B: SQLite FTS5 BM25 (AND first for precision, OR fallback if 0) ---
        t_fts0 = time.perf_counter()
        and_q, or_q = _build_fts_queries(query)
        fts_q = and_q
        fts_hits = 0
        if and_q:
            try:
                fts_rows = self.conn.execute(
                    """
                    SELECT offer_id, bm25(offers_fts, 4.0, 3.0, 1.5, 1.0, 1.0) AS score
                    FROM offers_fts
                    WHERE offers_fts MATCH ?
                    ORDER BY score
                    LIMIT 60
                    """,
                    (and_q,),
                ).fetchall()
                if not fts_rows and or_q and or_q != and_q and not exact_merchant_match:
                    # Only relax to OR for conceptual queries (skip if single-token or exact brand matched)
                    if len(normalize_text(query).split()) >= 3:
                        fts_q = or_q
                        fts_rows = self.conn.execute(
                            """
                            SELECT offer_id, bm25(offers_fts, 4.0, 3.0, 1.5, 1.0, 1.0) AS score
                            FROM offers_fts
                            WHERE offers_fts MATCH ?
                            ORDER BY score
                            LIMIT 60
                            """,
                            (or_q,),
                        ).fetchall()
                fts_hits = len(fts_rows)
                for rank_idx, r in enumerate(fts_rows):
                    oid = r["offer_id"]
                    offer_rrf[oid] = offer_rrf.get(oid, 0.0) + (1.2 / (rrf_k + rank_idx + 1))
            except sqlite3.OperationalError as exc:
                logger.warning("FTS5 query failed for %r: %s", fts_q, exc)
        fts_ms = (time.perf_counter() - t_fts0) * 1000.0

        # --- Signal C: Local ONNX Semantic Vector Search (strict cosine <= 0.42; skipped on exact brand hit) ---
        t_vec0 = time.perf_counter()
        vec_hits = 0
        if self.embedder and self.embedder.enabled and not exact_merchant_match:
            q_vec = self.embedder.embed_query(query)
            if q_vec is not None:
                try:
                    vec_rows = self.conn.execute(
                        """
                        SELECT offer_id, distance
                        FROM offers_vec
                        WHERE embedding MATCH ? AND k = 40
                        ORDER BY distance
                        """,
                        (serialize_f32(q_vec),),
                    ).fetchall()
                    filtered_vec = [r for r in vec_rows if r["distance"] <= 0.42]
                    vec_hits = len(filtered_vec)
                    for rank_idx, r in enumerate(filtered_vec):
                        oid = r["offer_id"]
                        prox_boost = max(0.0, 1.0 - float(r["distance"]))
                        offer_rrf[oid] = offer_rrf.get(oid, 0.0) + ((1.0 + prox_boost) / (rrf_k + rank_idx + 1))
                except sqlite3.OperationalError as exc:
                    logger.warning("sqlite-vec query failed: %s", exc)
        vec_ms = (time.perf_counter() - t_vec0) * 1000.0

        # Materialize candidate direct offers
        results: list[DealResult] = list(instrument_deals.values())
        if offer_rrf:
            oids = list(offer_rrf.keys())
            ph = ",".join("?" for _ in oids)
            rows = self.conn.execute(
                f"""
                SELECT o.*, c.name_en AS club_name_en, c.name_he AS club_name_he,
                       m.canonical_name_he, m.canonical_name_en
                FROM offers o
                JOIN clubs c ON c.id = o.club_id
                LEFT JOIN merchants m ON m.id = o.merchant_id
                WHERE o.is_active = 1 AND o.id IN ({ph})
                """,
                oids,
            ).fetchall()
            for r in rows:
                if filter_clubs and r["club_id"] not in filter_clubs:
                    continue
                if norm_cat and norm_cat not in normalize_text(r["category"] or ""):
                    continue
                if norm_city:
                    hay = normalize_text(f"{r['cities_json'] or ''} {r['title']} {r['description'] or ''}")
                    if norm_city not in hay:
                        continue
                results.append(
                    self._offer_row_to_deal(
                        r,
                        purchase_amount_nis=purchase_amount_nis,
                        wallet=wallet,
                        search_score=offer_rrf.get(r["id"], 0.0),
                    )
                )

        # Relevance-first sort with gentle capped economics tie-breaker (max +0.20)
        # so high-discount unrelated offers never swamp a top semantic/lexical match.
        results.sort(
            key=lambda d: (
                d.in_user_wallet,
                round(
                    d.search_score * 100.0
                    + (min(max(d.economics.rank_score, 0.0), 50.0) * 0.004 if d.economics.eligible else -1.0),
                    4,
                ),
            ),
            reverse=True,
        )
        final = self._drop_plus_exclusive(results)[:limit]
        total_ms = (time.perf_counter() - t0) * 1000.0
        metrics.inc("cdt_queries_total", op="search_benefits")
        metrics.observe_latency("search_benefits", total_ms)
        if not final:
            metrics.inc("cdt_zero_result_queries_total", op="search_benefits")
            metrics.record_zero_result("search_benefits", query)
        logger.info(
            "search_benefits q=%r merchants=%s fts_hits=%d vec_hits=%d returned=%d ms=%.1f",
            query,
            top_merchant_ids,
            fts_hits,
            vec_hits,
            len(final),
            total_ms,
        )
        if debug_out is not None:
            debug_out.update(
                {
                    "normalized_query": normalize_text(query),
                    "resolved_merchants": top_merchant_ids,
                    "fts_query": fts_q,
                    "fts_hits": fts_hits,
                    "vec_hits": vec_hits,
                    "fts_ms": round(fts_ms, 2),
                    "vec_ms": round(vec_ms, 2),
                    "total_ms": round(total_ms, 2),
                }
            )
        return final

    def find_city_benefits(
        self,
        city: str,
        *,
        category: str | None = None,
        clubs: list[str] | None = None,
        limit: int = 15,
    ) -> list[DealResult]:
        with self._db_lock:
            return self._find_city_benefits_locked(city, category=category, clubs=clubs, limit=limit)

    def _find_city_benefits_locked(
        self,
        city: str,
        *,
        category: str | None = None,
        clubs: list[str] | None = None,
        limit: int = 15,
    ) -> list[DealResult]:
        wallet = self._effective_wallet(clubs)
        filter_clubs = {c.strip().lower() for c in clubs if c.strip()} if clubs else None
        norm_city = normalize_text(city)
        norm_cat = normalize_text(category) if category else ""
        deals: list[DealResult] = []

        # 1. Direct offers with matching city
        rows = self.conn.execute(
            """
            SELECT o.*, c.name_en AS club_name_en, c.name_he AS club_name_he,
                   m.canonical_name_he, m.canonical_name_en
            FROM offers o
            JOIN clubs c ON c.id = o.club_id
            LEFT JOIN merchants m ON m.id = o.merchant_id
            WHERE o.is_active = 1 AND o.cities_json IS NOT NULL
            """
        ).fetchall()
        for r in rows:
            if filter_clubs and r["club_id"] not in filter_clubs:
                continue
            if norm_city not in normalize_text(r["cities_json"] or ""):
                continue
            if norm_cat and norm_cat not in normalize_text(r["category"] or ""):
                continue
            deals.append(self._offer_row_to_deal(r, purchase_amount_nis=None, wallet=wallet, search_score=1.0))

        # 2. Multi-brand instruments with geolocated branch cities (e.g. Hever Teamim)
        inst_rows = self.conn.execute(
            """
            SELECT im.instrument_id, im.merchant_id, im.limitations, im.is_online,
                   im.online_limitations, im.cities_json, im.last_seen_at,
                   i.club_id, i.name_he AS inst_name_he, i.name_en AS inst_name_en,
                   i.discount_percent, i.monthly_load_cap_nis, i.per_tx_cap_nis,
                   i.double_discount_allowed, i.channel AS inst_channel,
                   i.terms_summary, i.source_url, im.source_url AS link_source_url,
                       i.discount_is_estimate, i.estimate_note, i.discount_verified_at, i.discount_source_url,
                   c.name_en AS club_name_en, c.name_he AS club_name_he,
                   m.canonical_name_he, m.canonical_name_en, m.primary_category
            FROM instrument_merchants im
            JOIN multi_brand_instruments i ON i.id = im.instrument_id
            JOIN clubs c ON c.id = i.club_id
            JOIN merchants m ON m.id = im.merchant_id
            WHERE im.cities_json IS NOT NULL
              AND im.source_url IS NOT NULL AND TRIM(im.source_url) != ''
            """
        ).fetchall()
        for r in inst_rows:
            if filter_clubs and r["club_id"] not in filter_clubs:
                continue
            if norm_city not in normalize_text(r["cities_json"] or ""):
                continue
            if norm_cat and norm_cat not in normalize_text(r["primary_category"] or ""):
                continue
            deals.append(self._instrument_row_to_deal(r, purchase_amount_nis=None, wallet=wallet, search_score=1.0))

        deals.sort(key=lambda d: (d.in_user_wallet, d.economics.rank_score), reverse=True)
        return self._drop_plus_exclusive(deals)[:limit]

    def get_benefit_details(self, benefit_id: str) -> dict[str, Any] | None:
        with self._db_lock:
            return self._get_benefit_details_locked(benefit_id)

    def _get_benefit_details_locked(self, benefit_id: str) -> dict[str, Any] | None:
        if benefit_id.startswith("inst::"):
            parts = benefit_id.split("::", 2)
            if len(parts) != 3:
                return None
            _, inst_id, merch_id = parts
            row = self.conn.execute(
                """
                SELECT im.*, i.club_id, i.name_he AS inst_name_he, i.name_en AS inst_name_en,
                       i.discount_percent, i.monthly_load_cap_nis, i.per_tx_cap_nis,
                       i.double_discount_allowed, i.channel AS inst_channel,
                       i.terms_summary, i.source_url AS instrument_source_url,
                       i.discount_is_estimate, i.estimate_note, i.discount_verified_at, i.discount_source_url,
                       c.name_en AS club_name_en, c.name_he AS club_name_he,
                       m.canonical_name_he, m.canonical_name_en, m.website_domain
                FROM instrument_merchants im
                JOIN multi_brand_instruments i ON i.id = im.instrument_id
                JOIN clubs c ON c.id = i.club_id
                JOIN merchants m ON m.id = im.merchant_id
                WHERE im.instrument_id = ? AND im.merchant_id = ?
                  AND im.source_url IS NOT NULL AND TRIM(im.source_url) != ''
                """,
                (inst_id, merch_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["cities"] = json.loads(d.pop("cities_json")) if d.get("cities_json") else []
            return d

        row = self.conn.execute(
            """
            SELECT o.*, c.name_en AS club_name_en, c.name_he AS club_name_he,
                   m.canonical_name_he, m.canonical_name_en, m.website_domain
            FROM offers o
            JOIN clubs c ON c.id = o.club_id
            LEFT JOIN merchants m ON m.id = o.merchant_id
            WHERE o.id = ?
            """,
            (benefit_id,),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["cities"] = json.loads(d.pop("cities_json")) if d.get("cities_json") else []
        return d

    def list_clubs(self, include_stats: bool = True) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM clubs ORDER BY id").fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            if include_stats:
                cid = r["id"]
                item["active_offers"] = self.conn.execute(
                    "SELECT COUNT(*) FROM offers WHERE club_id = ? AND is_active = 1", (cid,)
                ).fetchone()[0]
                item["instrument_merchants"] = self.conn.execute(
                    """
                    SELECT COUNT(*) FROM instrument_merchants im
                    JOIN multi_brand_instruments i ON i.id = im.instrument_id
                    WHERE i.club_id = ? AND im.source_url IS NOT NULL AND TRIM(im.source_url) != ''
                    """,
                    (cid,),
                ).fetchone()[0]
                last_run = self.conn.execute(
                    "SELECT status, finished_at, fetched_count, error_message FROM sync_runs WHERE club_id = ? ORDER BY id DESC LIMIT 1",
                    (cid,),
                ).fetchone()
                item["last_sync"] = dict(last_run) if last_run else None
            out.append(item)
        return out

    def get_sync_health(self) -> dict[str, Any]:
        clubs = self.list_clubs(include_stats=True)
        alerts: list[dict[str, Any]] = []
        for c in clubs:
            ls = c.get("last_sync")
            if ls and ls["status"] in ("quarantined", "auth_expired", "blocked", "error"):
                alerts.append(
                    {
                        "club_id": c["id"],
                        "status": ls["status"],
                        "finished_at": ls["finished_at"],
                        "error_message": ls["error_message"],
                    }
                )
        total_offers = self.conn.execute("SELECT COUNT(*) FROM offers WHERE is_active = 1").fetchone()[0]
        total_merchants = self.conn.execute("SELECT COUNT(*) FROM merchants").fetchone()[0]
        total_inst_links = self.conn.execute(
            "SELECT COUNT(*) FROM instrument_merchants WHERE source_url IS NOT NULL AND TRIM(source_url) != ''"
        ).fetchone()[0]
        total_embedded = self.conn.execute("SELECT COUNT(*) FROM offers_vec").fetchone()[0]
        return {
            "summary": {
                "active_offers": total_offers,
                "canonical_merchants": total_merchants,
                "two_hop_instrument_links": total_inst_links,
                "embedded_offers": total_embedded,
                "alerts_count": len(alerts),
            },
            "alerts": alerts,
            "clubs": clubs,
        }

    def get_diagnostics(self, db_path: Path | None = None, log_file: Path | None = None) -> dict[str, Any]:
        health = self.get_sync_health()
        recent_runs = [
            dict(r)
            for r in self.conn.execute(
                """
                SELECT id, club_id, started_at, finished_at, status, fetched_count,
                       prev_active_count, added_count, updated_count, deactivated_count,
                       duration_ms, diagnostics_json, error_message
                FROM sync_runs
                ORDER BY id DESC
                LIMIT 20
                """
            ).fetchall()
        ]
        db_size_mb = 0.0
        wal_size_mb = 0.0
        if db_path and db_path.exists():
            db_size_mb = round(db_path.stat().st_size / (1024 * 1024), 3)
            wal = Path(f"{db_path}-wal")
            if wal.exists():
                wal_size_mb = round(wal.stat().st_size / (1024 * 1024), 3)

        return {
            "runtime": get_metrics().snapshot(),
            "embedder": {
                "enabled": bool(self.embedder and self.embedder.enabled),
                "loaded": bool(self.embedder and self.embedder.is_loaded),
                "model": self.embedder.model_name if self.embedder else None,
            },
            "storage": {
                "db_path": str(db_path) if db_path else ":memory:",
                "db_size_mb": db_size_mb,
                "wal_size_mb": wal_size_mb,
                "log_file": str(log_file) if log_file else None,
            },
            "catalog_summary": health["summary"],
            "alerts": health["alerts"],
            "recent_sync_runs": recent_runs,
            "recent_warning_error_logs": get_recent_error_logs(limit=20),
        }
