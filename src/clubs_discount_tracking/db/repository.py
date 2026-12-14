from __future__ import annotations

import logging

import hashlib
import json
import sqlite3
import struct
from pathlib import Path
from typing import Any, Callable
import yaml

from clubs_discount_tracking.models import (
    BenefitType,
    Channel,
    RawInstrument,
    RawInstrumentMerchant,
    RawOffer,
    SyncStatus,
    utc_now_iso,
)
from clubs_discount_tracking.normalization.entity_resolver import EntityResolver
from clubs_discount_tracking.normalization.hebrew import expand_fts_tokens, normalize_merchant_key, normalize_text
from clubs_discount_tracking.normalization.terms_parser import parse_hebrew_terms


def serialize_f32(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def compute_offer_id(club_id: str, external_id: str) -> str:
    return hashlib.sha256(f"{club_id}::{external_id}".encode("utf-8")).hexdigest()[:24]


def compute_content_hash(
    title: str,
    description: str,
    terms_raw: str,
    merchant_id: str | None,
    discount_percent: float | None,
    club_price_nis: float | None,
) -> str:
    payload = "|".join(
        [
            title.strip(),
            description.strip(),
            terms_raw.strip(),
            merchant_id or "",
            str(discount_percent or ""),
            str(club_price_nis or ""),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


logger = logging.getLogger(__name__)


DEFAULT_WALLET_SETTINGS: dict[str, Any] = {"mami_tier": "regular", "mami_card": True}


def _merge_wallet_settings(raw: str | None) -> dict[str, Any]:
    out = dict(DEFAULT_WALLET_SETTINGS)
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                out.update({k: v for k, v in data.items() if v is not None})
        except ValueError:
            pass
    out["mami_tier"] = "plus" if str(out.get("mami_tier", "regular")).lower() == "plus" else "regular"
    out["mami_card"] = bool(out.get("mami_card", True))
    return out


class Repository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    # ------------------------------------------------------------------
    # Tier 4 Curated Rules Seeding (Clubs, Instruments, Aliases, Standing)
    # ------------------------------------------------------------------
    def load_rules_dir(self, rules_dir: Path) -> dict[str, int]:
        counts = {"clubs": 0, "groups": 0, "merchants": 0, "instruments": 0, "standing_offers": 0}

        clubs_file = rules_dir / "clubs.yaml"
        if clubs_file.exists():
            data = yaml.safe_load(clubs_file.read_text(encoding="utf-8")) or {}
            for club in data.get("clubs", []):
                self.conn.execute(
                    """
                    INSERT INTO clubs (id, name_en, name_he, category, auth_mode, website_url, monthly_spend_requirement_nis, notes)
                    VALUES (:id, :name_en, :name_he, :category, :auth_mode, :website_url, :monthly_spend_requirement_nis, :notes)
                    ON CONFLICT(id) DO UPDATE SET
                        name_en=excluded.name_en,
                        name_he=excluded.name_he,
                        category=excluded.category,
                        auth_mode=excluded.auth_mode,
                        website_url=excluded.website_url,
                        monthly_spend_requirement_nis=excluded.monthly_spend_requirement_nis,
                        notes=excluded.notes
                    """,
                    {
                        "id": club["id"],
                        "name_en": club["name_en"],
                        "name_he": club["name_he"],
                        "category": club["category"],
                        "auth_mode": club["auth_mode"],
                        "website_url": club.get("website_url"),
                        "monthly_spend_requirement_nis": club.get("monthly_spend_requirement_nis"),
                        "notes": club.get("notes"),
                    },
                )
                counts["clubs"] += 1

        aliases_file = rules_dir / "merchant_aliases.yaml"
        if aliases_file.exists():
            data = yaml.safe_load(aliases_file.read_text(encoding="utf-8")) or {}
            for grp in data.get("groups", []):
                self.conn.execute(
                    """
                    INSERT INTO merchant_groups (id, name_en, name_he)
                    VALUES (?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET name_en=excluded.name_en, name_he=excluded.name_he
                    """,
                    (grp["id"], grp["name_en"], grp["name_he"]),
                )
                counts["groups"] += 1

            for m in data.get("merchants", []):
                norm_key = normalize_merchant_key(m["name_he"])
                # Handle existing auto-created merchant matching normalized_key OR any alias cleanly
                existing_by_key = self.conn.execute(
                    "SELECT id FROM merchants WHERE normalized_key = ?", (norm_key,)
                ).fetchone()
                if not existing_by_key:
                    for al in m.get("aliases", []):
                        an = normalize_merchant_key(al)
                        if an:
                            existing_by_key = self.conn.execute(
                                "SELECT merchant_id AS id FROM merchant_aliases WHERE alias_normalized = ?", (an,)
                            ).fetchone()
                            if existing_by_key:
                                break
                target_id = existing_by_key["id"] if existing_by_key else m["id"]
                self.conn.execute(
                    """
                    INSERT INTO merchants (id, canonical_name_he, canonical_name_en, normalized_key, website_domain, group_id, primary_category, is_online_capable)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        canonical_name_he=excluded.canonical_name_he,
                        canonical_name_en=COALESCE(excluded.canonical_name_en, merchants.canonical_name_en),
                        website_domain=COALESCE(excluded.website_domain, merchants.website_domain),
                        group_id=COALESCE(excluded.group_id, merchants.group_id),
                        primary_category=COALESCE(excluded.primary_category, merchants.primary_category),
                        is_online_capable=MAX(merchants.is_online_capable, excluded.is_online_capable)
                    """,
                    (
                        target_id,
                        m["name_he"],
                        m.get("name_en"),
                        norm_key,
                        m.get("domain"),
                        m.get("group_id"),
                        m.get("category"),
                        int(m.get("is_online", False)),
                    ),
                )
                all_aliases = [m["name_he"]]
                if m.get("name_en"):
                    all_aliases.append(m["name_en"])
                all_aliases.extend(m.get("aliases", []))
                for alias in all_aliases:
                    anorm = normalize_merchant_key(alias)
                    if anorm:
                        self.conn.execute(
                            """
                            INSERT OR REPLACE INTO merchant_aliases (alias_normalized, raw_alias, merchant_id, source)
                            VALUES (?, ?, ?, 'curated')
                            """,
                            (anorm, alias, target_id),
                        )
                counts["merchants"] += 1

        instruments_file = rules_dir / "instruments.yaml"
        if instruments_file.exists():
            data = yaml.safe_load(instruments_file.read_text(encoding="utf-8")) or {}
            resolver = EntityResolver(self.conn)
            now = utc_now_iso()
            for inst in data.get("instruments", []):
                self.conn.execute(
                    """
                    INSERT INTO multi_brand_instruments
                        (id, club_id, name_he, name_en, discount_percent, monthly_load_cap_nis, per_tx_cap_nis,
                         double_discount_allowed, channel, terms_summary, source_url, last_verified_at,
                         discount_is_estimate, estimate_note)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        club_id=excluded.club_id,
                        name_he=excluded.name_he,
                        name_en=excluded.name_en,
                        discount_percent=CASE WHEN multi_brand_instruments.discount_verified_at IS NOT NULL
                            THEN multi_brand_instruments.discount_percent ELSE excluded.discount_percent END,
                        monthly_load_cap_nis=excluded.monthly_load_cap_nis,
                        per_tx_cap_nis=excluded.per_tx_cap_nis,
                        double_discount_allowed=excluded.double_discount_allowed,
                        channel=excluded.channel,
                        terms_summary=excluded.terms_summary,
                        source_url=excluded.source_url,
                        last_verified_at=excluded.last_verified_at,
                        discount_is_estimate=CASE WHEN multi_brand_instruments.discount_verified_at IS NOT NULL
                            THEN multi_brand_instruments.discount_is_estimate ELSE excluded.discount_is_estimate END,
                        estimate_note=CASE WHEN multi_brand_instruments.discount_verified_at IS NOT NULL
                            THEN multi_brand_instruments.estimate_note ELSE excluded.estimate_note END
                    """,
                    (
                        inst["id"],
                        inst["club_id"],
                        inst["name_he"],
                        inst["name_en"],
                        float(inst["discount_percent"]),
                        inst.get("monthly_load_cap_nis"),
                        inst.get("per_tx_cap_nis"),
                        None if inst.get("double_discount_allowed") is None else int(inst["double_discount_allowed"]),
                        inst.get("channel", "both"),
                        inst.get("terms_summary", ""),
                        inst.get("source_url", ""),
                        inst.get("last_verified_at", now),
                        int(bool(inst.get("discount_is_estimate", True))),
                        inst.get("estimate_note", ""),
                    ),
                )
                # NOTE: instrument->merchant links are NEVER created from YAML. A link means "the issuer's own
                # published chain list names this merchant" and must come from a connector with a per-link
                # source_url (see upsert_instrument_merchants). Legacy seed_merchants are ignored.
                if inst.get("seed_merchants"):
                    logger.warning("instrument %s: ignoring unsourced seed_merchants (not allowed)", inst["id"])
                counts["instruments"] += 1

        standing_file = rules_dir / "standing_discounts.yaml"
        if standing_file.exists():
            data = yaml.safe_load(standing_file.read_text(encoding="utf-8")) or {}
            resolver = EntityResolver(self.conn)
            by_club: dict[str, list[RawOffer]] = {}
            for item in data.get("standing_discounts", []):
                by_club.setdefault(item["club_id"], []).append(
                    RawOffer(
                        club_id=item["club_id"],
                        external_id=f"standing::{item['id']}",
                        title=item["title"],
                        description=item.get("description", ""),
                        raw_merchant_name=item.get("merchant"),
                        category=item.get("category"),
                        benefit_type=BenefitType(item.get("benefit_type", BenefitType.STANDING_BILLING_DISCOUNT)),
                        discount_percent=item.get("discount_percent"),
                        discount_amount_nis=item.get("discount_amount_nis"),
                        min_spend_nis=item.get("min_spend_nis"),
                        max_discount_nis=item.get("max_discount_nis"),
                        requires_monthly_card_spend_nis=item.get("requires_monthly_card_spend_nis"),
                        double_discount_allowed=item.get("double_discount_allowed"),
                        channel=Channel(item.get("channel", "both")),
                        terms_raw=item.get("terms", ""),
                        source_url=item.get("source_url", ""),
                    )
                )
            for club_id, offers in by_club.items():
                self.upsert_offers(club_id, offers, resolver, deactivate_missing=False)
                counts["standing_offers"] += len(offers)

        self.conn.commit()
        return counts

    # ------------------------------------------------------------------
    # Offer & Instrument Upsert with Regression Quarantine Guard
    # ------------------------------------------------------------------
    def count_active_offers(self, club_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS c FROM offers WHERE club_id = ? AND is_active = 1 AND external_id NOT LIKE 'standing::%'",
            (club_id,),
        ).fetchone()
        return int(row["c"]) if row else 0

    def check_regression_guard(
        self,
        club_id: str,
        fetched_count: int,
        *,
        min_baseline: int = 10,
        drop_threshold: float = 0.40,
        force: bool = False,
    ) -> tuple[bool, int]:
        prev = self.count_active_offers(club_id)
        if force or prev < min_baseline:
            return True, prev
        if fetched_count < prev * drop_threshold:
            return False, prev
        return True, prev

    def upsert_offers(
        self,
        club_id: str,
        raw_offers: list[RawOffer],
        resolver: EntityResolver,
        *,
        deactivate_missing: bool = True,
        scope: Callable[[str], bool] | None = None,
    ) -> dict[str, Any]:
        """`scope(external_id)` limits deactivation to offers the payload is authoritative for."""
        now = utc_now_iso()
        added = 0
        updated = 0
        deactivated = 0
        changed_offer_ids: list[str] = []
        seen_ids: set[str] = set()

        existing_hashes: dict[str, str] = {
            r["id"]: r["content_hash"]
            for r in self.conn.execute(
                "SELECT id, content_hash FROM offers WHERE club_id = ?", (club_id,)
            )
        }

        for raw in raw_offers:
            offer_id = compute_offer_id(club_id, raw.external_id)
            seen_ids.add(offer_id)

            parsed = parse_hebrew_terms(raw.title, raw.description, raw.terms_raw)
            benefit_type = (raw.benefit_type or parsed.benefit_type).value
            orig_price = raw.original_price_nis if raw.original_price_nis is not None else parsed.original_price_nis
            club_price = raw.club_price_nis if raw.club_price_nis is not None else parsed.club_price_nis
            if club_price is not None and club_price > 0 and benefit_type == BenefitType.FREE_PERK.value:
                benefit_type = BenefitType.FIXED_PRICE.value
            disc_pct = raw.discount_percent if raw.discount_percent is not None else parsed.discount_percent
            disc_amt = raw.discount_amount_nis if raw.discount_amount_nis is not None else parsed.discount_amount_nis
            min_spend = raw.min_spend_nis if raw.min_spend_nis is not None else parsed.min_spend_nis
            max_disc = raw.max_discount_nis if raw.max_discount_nis is not None else parsed.max_discount_nis
            req_monthly = (
                raw.requires_monthly_card_spend_nis
                if raw.requires_monthly_card_spend_nis is not None
                else parsed.requires_monthly_card_spend_nis
            )
            dbl = (
                raw.double_discount_allowed
                if raw.double_discount_allowed is not None
                else parsed.double_discount_allowed
            )
            channel = (raw.channel or parsed.channel).value
            expires = raw.expires_at or parsed.expires_at

            # Derive discount_percent if prices are given
            if disc_pct is None and orig_price and club_price is not None and orig_price > club_price >= 0:
                disc_pct = round(((orig_price - club_price) / orig_price) * 100.0, 2)
                if disc_amt is None:
                    disc_amt = round(orig_price - club_price, 2)

            merchant_name = raw.raw_merchant_name or raw.title
            merchant_id = resolver.resolve_or_create(
                merchant_name,
                website_url=raw.website_url,
                category=raw.category,
                search_words=raw.search_words,
                is_online=(channel != Channel.IN_STORE.value),
                source=f"club:{club_id}",
            )

            content_hash = compute_content_hash(
                raw.title, raw.description, raw.terms_raw, merchant_id, disc_pct, club_price
            )
            norm_text = normalize_text(f"{raw.title} {raw.description} {raw.raw_merchant_name or ''} {raw.terms_raw}")
            cities_json = json.dumps(raw.cities, ensure_ascii=False) if raw.cities else None

            prev_hash = existing_hashes.get(offer_id)
            if prev_hash is None:
                added += 1
                changed_offer_ids.append(offer_id)
            elif prev_hash != content_hash:
                updated += 1
                changed_offer_ids.append(offer_id)

            self.conn.execute(
                """
                INSERT INTO offers (
                    id, club_id, external_id, merchant_id, raw_merchant_name, title, description,
                    normalized_text, category, benefit_type, original_price_nis, club_price_nis,
                    discount_percent, discount_amount_nis, min_spend_nis, max_discount_nis,
                    requires_monthly_card_spend_nis, double_discount_allowed, channel, cities_json,
                    terms_raw, source_url, image_url, expires_at, content_hash, is_active,
                    first_seen_at, last_seen_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?
                )
                ON CONFLICT(id) DO UPDATE SET
                    merchant_id=excluded.merchant_id,
                    raw_merchant_name=excluded.raw_merchant_name,
                    title=excluded.title,
                    description=excluded.description,
                    normalized_text=excluded.normalized_text,
                    category=excluded.category,
                    benefit_type=excluded.benefit_type,
                    original_price_nis=excluded.original_price_nis,
                    club_price_nis=excluded.club_price_nis,
                    discount_percent=excluded.discount_percent,
                    discount_amount_nis=excluded.discount_amount_nis,
                    min_spend_nis=excluded.min_spend_nis,
                    max_discount_nis=excluded.max_discount_nis,
                    requires_monthly_card_spend_nis=excluded.requires_monthly_card_spend_nis,
                    double_discount_allowed=excluded.double_discount_allowed,
                    channel=excluded.channel,
                    cities_json=excluded.cities_json,
                    terms_raw=excluded.terms_raw,
                    source_url=excluded.source_url,
                    image_url=excluded.image_url,
                    expires_at=excluded.expires_at,
                    content_hash=excluded.content_hash,
                    is_active=1,
                    last_seen_at=excluded.last_seen_at
                """,
                (
                    offer_id, club_id, raw.external_id, merchant_id, raw.raw_merchant_name,
                    raw.title, raw.description, norm_text, raw.category, benefit_type,
                    orig_price, club_price, disc_pct, disc_amt, min_spend, max_disc,
                    req_monthly, None if dbl is None else int(dbl), channel, cities_json,
                    raw.terms_raw, raw.source_url, raw.image_url, expires, content_hash,
                    now, now,
                ),
            )

            # Update FTS5 index row if new or changed
            if prev_hash != content_hash:
                self._upsert_fts(offer_id, raw.title, merchant_id, raw.raw_merchant_name, raw.description, raw.category, raw.cities)

        if deactivate_missing and (seen_ids or scope is not None):
            active_rows = self.conn.execute(
                "SELECT id FROM offers WHERE club_id = ? AND is_active = 1 AND external_id NOT LIKE 'standing::%'",
                (club_id,),
            ).fetchall()
            if scope is not None:
                scoped = {
                    r["id"]
                    for r in self.conn.execute("SELECT id, external_id FROM offers WHERE club_id = ? AND is_active = 1", (club_id,))
                    if scope(r["external_id"])
                }
                active_rows = [r for r in active_rows if r["id"] in scoped]
            to_deactivate = [r["id"] for r in active_rows if r["id"] not in seen_ids]
            for oid in to_deactivate:
                self.conn.execute("UPDATE offers SET is_active = 0 WHERE id = ?", (oid,))
                self.conn.execute("DELETE FROM offers_fts WHERE offer_id = ?", (oid,))
                self.conn.execute("DELETE FROM offers_vec WHERE offer_id = ?", (oid,))
                deactivated += 1

        self.conn.commit()
        return {
            "added": added,
            "updated": updated,
            "deactivated": deactivated,
            "changed_offer_ids": changed_offer_ids,
        }

    def upsert_verified_instruments(self, items: list[RawInstrument], family_prefix: str | None = None) -> dict[str, int]:
        """Record discount percents read from the issuer. Creates instruments the connector discovered
        (e.g. Behatsdaa wallets) and updates the percent of YAML-defined ones; marks them verified (not estimate)."""
        now = utc_now_iso()
        created = updated = 0
        for it in items:
            if not (it.source_url or "").strip():
                logger.warning("instrument %s: discount without source_url ignored", it.instrument_id)
                continue
            exists = self.conn.execute("SELECT 1 FROM multi_brand_instruments WHERE id = ?", (it.instrument_id,)).fetchone()
            if exists:
                self.conn.execute(
                    """
                    UPDATE multi_brand_instruments SET
                        discount_percent = ?, discount_is_estimate = 0, estimate_note = ?,
                        discount_verified_at = ?, discount_source_url = ?, last_verified_at = ?,
                        name_he = COALESCE(?, name_he), name_en = COALESCE(?, name_en),
                        monthly_load_cap_nis = COALESCE(?, monthly_load_cap_nis),
                        per_tx_cap_nis = COALESCE(?, per_tx_cap_nis),
                        channel = COALESCE(?, channel), terms_summary = COALESCE(?, terms_summary)
                    WHERE id = ?
                    """,
                    (it.discount_percent, it.note, now, it.source_url, now, it.name_he, it.name_en,
                     it.monthly_load_cap_nis, it.per_tx_cap_nis, it.channel, it.terms_summary, it.instrument_id),
                )
                updated += 1
            else:
                self.conn.execute(
                    """
                    INSERT INTO multi_brand_instruments
                        (id, club_id, name_he, name_en, discount_percent, monthly_load_cap_nis, per_tx_cap_nis,
                         channel, terms_summary, source_url, last_verified_at,
                         discount_is_estimate, estimate_note, discount_verified_at, discount_source_url)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (it.instrument_id, it.club_id, it.name_he or it.instrument_id, it.name_en or it.instrument_id,
                     it.discount_percent, it.monthly_load_cap_nis, it.per_tx_cap_nis, it.channel or "both",
                     it.terms_summary or "", it.source_url, now, it.note, now, it.source_url),
                )
                created += 1
        retired = 0
        if family_prefix and items:
            keep = [i.instrument_id for i in items]
            ph = ",".join("?" for _ in keep)
            retired = self.conn.execute(
                f"DELETE FROM multi_brand_instruments WHERE id LIKE ? AND id NOT IN ({ph})",
                [family_prefix + "%", *keep],
            ).rowcount
        self.conn.commit()
        return {"created": created, "updated": updated, "retired": retired}

    def upsert_instrument_merchants(
        self,
        instrument_id: str,
        items: list[RawInstrumentMerchant],
        resolver: EntityResolver,
    ) -> int:
        now = utc_now_iso()
        seen_merchants: set[str] = set()
        skipped_unsourced = 0
        for item in items:
            if not (item.source_url or "").strip():
                skipped_unsourced += 1
                continue
            mid = resolver.resolve_or_create(
                item.raw_merchant_name,
                website_url=item.website_url,
                category=item.category,
                search_words=item.search_words,
                is_online=item.is_online,
                source=f"instrument:{instrument_id}",
            )
            if not mid:
                continue
            seen_merchants.add(mid)
            cities_json = json.dumps(sorted(set(item.cities)), ensure_ascii=False) if item.cities else None
            self.conn.execute(
                """
                INSERT INTO instrument_merchants
                    (instrument_id, merchant_id, limitations, is_online, online_limitations, cities_json, branch_count, last_seen_at, source_url)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(instrument_id, merchant_id) DO UPDATE SET
                    limitations=excluded.limitations,
                    is_online=excluded.is_online,
                    online_limitations=excluded.online_limitations,
                    cities_json=COALESCE(excluded.cities_json, instrument_merchants.cities_json),
                    branch_count=COALESCE(excluded.branch_count, instrument_merchants.branch_count),
                    last_seen_at=excluded.last_seen_at,
                    source_url=excluded.source_url
                """,
                (
                    instrument_id,
                    mid,
                    item.limitations,
                    int(item.is_online),
                    item.online_limitations,
                    cities_json,
                    item.branch_count,
                    now,
                    item.source_url.strip(),
                ),
            )
        if skipped_unsourced:
            logger.warning("instrument %s: skipped %d links without source_url", instrument_id, skipped_unsourced)
        if seen_merchants:
            # The issuer list is the source of truth: drop links the issuer no longer (or never) published.
            ph = ",".join("?" for _ in seen_merchants)
            self.conn.execute(
                f"DELETE FROM instrument_merchants WHERE instrument_id = ? AND merchant_id NOT IN ({ph})",
                [instrument_id, *seen_merchants],
            )
        self.conn.commit()
        return len(seen_merchants)

    def _upsert_fts(
        self,
        offer_id: str,
        title: str,
        merchant_id: str | None,
        raw_merchant: str | None,
        description: str,
        category: str | None,
        cities: list[str],
    ) -> None:
        merchant_names_parts = [raw_merchant or ""]
        if merchant_id:
            row = self.conn.execute(
                "SELECT canonical_name_he, canonical_name_en FROM merchants WHERE id = ?",
                (merchant_id,),
            ).fetchone()
            if row:
                merchant_names_parts.extend([row["canonical_name_he"] or "", row["canonical_name_en"] or ""])
            aliases = self.conn.execute(
                "SELECT raw_alias FROM merchant_aliases WHERE merchant_id = ? LIMIT 15",
                (merchant_id,),
            ).fetchall()
            merchant_names_parts.extend(r["raw_alias"] for r in aliases)

        self.conn.execute("DELETE FROM offers_fts WHERE offer_id = ?", (offer_id,))
        self.conn.execute(
            """
            INSERT INTO offers_fts (offer_id, title, merchant_names, description, category, cities)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                offer_id,
                expand_fts_tokens(title),
                expand_fts_tokens(" ".join(merchant_names_parts)),
                expand_fts_tokens(description),
                expand_fts_tokens(category or ""),
                expand_fts_tokens(" ".join(cities)),
            ),
        )

    def upsert_embeddings(self, pairs: list[tuple[str, list[float]]]) -> int:
        if not pairs:
            return 0
        for offer_id, vec in pairs:
            self.conn.execute("DELETE FROM offers_vec WHERE offer_id = ?", (offer_id,))
            self.conn.execute(
                "INSERT INTO offers_vec (offer_id, embedding) VALUES (?, ?)",
                (offer_id, serialize_f32(vec)),
            )
        self.conn.commit()
        return len(pairs)

    def get_offers_missing_embeddings(self, limit: int = 500) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT o.id, o.title, o.description, o.category, o.raw_merchant_name,
                   m.canonical_name_he, m.canonical_name_en
            FROM offers o
            LEFT JOIN merchants m ON m.id = o.merchant_id
            WHERE o.is_active = 1
              AND NOT EXISTS (SELECT 1 FROM offers_vec v WHERE v.offer_id = o.id)
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    # ------------------------------------------------------------------
    # Sync Run Telemetry & Wallet Profiles
    # ------------------------------------------------------------------
    def record_sync_run(
        self,
        *,
        club_id: str,
        started_at: str,
        status: SyncStatus,
        fetched_count: int = 0,
        prev_active_count: int = 0,
        added_count: int = 0,
        updated_count: int = 0,
        deactivated_count: int = 0,
        embedded_count: int = 0,
        duration_ms: int = 0,
        diagnostics: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO sync_runs (
                club_id, started_at, finished_at, status, fetched_count, prev_active_count,
                added_count, updated_count, deactivated_count, embedded_count,
                duration_ms, diagnostics_json, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                club_id,
                started_at,
                utc_now_iso(),
                status.value,
                fetched_count,
                prev_active_count,
                added_count,
                updated_count,
                deactivated_count,
                embedded_count,
                duration_ms,
                json.dumps(diagnostics, ensure_ascii=False) if diagnostics else None,
                error_message,
            ),
        )
        self.conn.commit()

    def get_wallet_profile(self, profile_id: str = "default") -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT club_ids_json, preferred_city, updated_at, settings_json FROM user_profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        if not row:
            return {"profile_id": profile_id, "club_ids": [], "preferred_city": None, "updated_at": None, "settings": dict(DEFAULT_WALLET_SETTINGS)}
        return {
            "profile_id": profile_id,
            "club_ids": json.loads(row["club_ids_json"]),
            "preferred_city": row["preferred_city"],
            "updated_at": row["updated_at"],
            "settings": _merge_wallet_settings(row["settings_json"]),
        }

    def set_wallet_profile(
        self,
        club_ids: list[str] | None,
        preferred_city: str | None = None,
        profile_id: str = "default",
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """club_ids=None keeps the saved clubs; settings is merged into the saved wallet settings."""
        now = utc_now_iso()
        if club_ids is None:
            club_ids = self.get_wallet_profile(profile_id)["club_ids"]
        cleaned = list(dict.fromkeys(c.strip().lower() for c in club_ids if c.strip()))
        merged = dict(self.get_wallet_profile(profile_id).get("settings") or DEFAULT_WALLET_SETTINGS)
        for k, v in (settings or {}).items():
            if v is not None:
                merged[k] = v
        merged = _merge_wallet_settings(json.dumps(merged))
        self.conn.execute(
            """
            INSERT INTO user_profiles (profile_id, club_ids_json, preferred_city, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(profile_id) DO UPDATE SET
                club_ids_json=excluded.club_ids_json,
                preferred_city=COALESCE(excluded.preferred_city, user_profiles.preferred_city),
                updated_at=excluded.updated_at
            """,
            (profile_id, json.dumps(cleaned), preferred_city, now),
        )
        self.conn.commit()
        self.conn.execute(
            "UPDATE user_profiles SET settings_json = ? WHERE profile_id = ?", (json.dumps(merged), profile_id)
        )
        self.conn.commit()
        return self.get_wallet_profile(profile_id)
