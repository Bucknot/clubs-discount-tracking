from __future__ import annotations

import hashlib
import re
import sqlite3
from rapidfuzz import fuzz, process

from clubs_discount_tracking.normalization.hebrew import (
    extract_root_domain,
    has_hebrew,
    hebrew_to_latin_phonetic,
    normalize_merchant_key,
    normalize_text,
)

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9\u05d0-\u05ea]+")


def _make_merchant_id(normalized_key: str, domain: str | None = None) -> str:
    if domain:
        base = domain.split(".")[0]
        base = _SLUG_CLEAN_RE.sub("_", base.lower()).strip("_")
        if base and len(base) >= 2:
            return base
    ascii_part = re.sub(r"[^a-z0-9]+", "_", normalized_key.lower()).strip("_")
    if ascii_part and len(ascii_part) >= 3:
        return ascii_part[:40]
    digest = hashlib.sha1(normalized_key.encode("utf-8")).hexdigest()[:12]
    return f"m_{digest}"


class EntityResolver:
    """
    100% local deterministic + fuzzy cross-club merchant entity resolver.
    Resolution precedence:
      1. Website root domain match (e.g. castro.com -> castro)
      2. Exact normalized alias match (merchant_aliases table)
      3. High-confidence RapidFuzz WRatio match (>= 88) over known aliases
      4. Phonetic Hebrew->Latin fallback for cross-script queries (>= 90)
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._alias_to_id: dict[str, str] = {}
        self._domain_to_id: dict[str, str] = {}
        self._phonetic_to_id: dict[str, str] = {}
        self.reload_cache()

    def reload_cache(self) -> None:
        self._alias_to_id.clear()
        self._domain_to_id.clear()
        self._phonetic_to_id.clear()

        for row in self.conn.execute(
            "SELECT id, normalized_key, website_domain, canonical_name_he, canonical_name_en FROM merchants"
        ):
            mid = row["id"]
            if row["normalized_key"]:
                self._alias_to_id[row["normalized_key"]] = mid
                if has_hebrew(row["normalized_key"]):
                    self._phonetic_to_id[hebrew_to_latin_phonetic(row["normalized_key"])] = mid
            if row["website_domain"]:
                self._domain_to_id[row["website_domain"]] = mid
            if row["canonical_name_en"]:
                en_key = normalize_merchant_key(row["canonical_name_en"])
                if en_key:
                    self._alias_to_id[en_key] = mid

        for row in self.conn.execute("SELECT alias_normalized, merchant_id FROM merchant_aliases"):
            alias = row["alias_normalized"]
            mid = row["merchant_id"]
            self._alias_to_id[alias] = mid
            if has_hebrew(alias):
                self._phonetic_to_id[hebrew_to_latin_phonetic(alias)] = mid

    def resolve_query(self, query: str, fuzzy_threshold: float = 84.0) -> list[tuple[str, float]]:
        """
        Resolve a user search query to one or more candidate (merchant_id, confidence_0_to_1).
        Used at query time for `compare_merchant` and hybrid search Signal A.
        """
        key = normalize_merchant_key(query)
        if not key:
            return []

        # 1. Exact alias match
        if key in self._alias_to_id:
            return [(self._alias_to_id[key], 1.0)]

        # 2. Substring exact token match for multi-word queries (e.g. "קסטרו תל אביב" -> "קסטרו")
        tokens = key.split()
        if len(tokens) >= 2:
            for n in range(len(tokens) - 1, 0, -1):
                prefix = " ".join(tokens[:n])
                if prefix in self._alias_to_id:
                    return [(self._alias_to_id[prefix], 0.95)]

        # 3. Fuzzy match over normalized aliases (full-string ratio prevents partial-word false positives on conceptual queries)
        results: dict[str, float] = {}
        if self._alias_to_id and len(tokens) <= 2:
            choices = list(self._alias_to_id.keys())
            matches = process.extract(key, choices, scorer=fuzz.ratio, limit=5, score_cutoff=max(fuzzy_threshold, 85.0))
            for matched_alias, score, _ in matches:
                if abs(len(matched_alias) - len(key)) > 3:
                    continue
                mid = self._alias_to_id[matched_alias]
                conf = round(score / 100.0, 3)
                if conf > results.get(mid, 0.0):
                    results[mid] = conf

        # 4. Cross-script phonetic fallback (only for single/two-word brand-like queries)
        if not results and not has_hebrew(key) and len(tokens) <= 2 and self._phonetic_to_id:
            ph_choices = list(self._phonetic_to_id.keys())
            matches = process.extract(key, ph_choices, scorer=fuzz.ratio, limit=3, score_cutoff=88.0)
            for matched_ph, score, _ in matches:
                mid = self._phonetic_to_id[matched_ph]
                conf = round((score / 100.0) * 0.92, 3)
                if conf > results.get(mid, 0.0):
                    results[mid] = conf

        return sorted(results.items(), key=lambda x: x[1], reverse=True)

    def resolve_or_create(
        self,
        raw_name: str,
        *,
        website_url: str | None = None,
        category: str | None = None,
        search_words: list[str] | None = None,
        is_online: bool = False,
        source: str = "connector",
    ) -> str | None:
        """
        Resolve a scraped merchant name into a canonical `merchant_id`, creating
        a new merchant and enriching aliases/domains if not yet present.
        """
        norm_key = normalize_merchant_key(raw_name)
        if not norm_key or len(norm_key) < 2:
            return None

        domain = extract_root_domain(website_url)
        matched_id: str | None = None

        # 1. Domain match
        if domain and domain in self._domain_to_id:
            matched_id = self._domain_to_id[domain]

        # 2. Exact alias match
        if matched_id is None and norm_key in self._alias_to_id:
            matched_id = self._alias_to_id[norm_key]

        # 2b. Known merchant mention inside a longer offer title (e.g. "ברשת פאפא גונס")
        if matched_id is None and len(norm_key.split()) >= 3:
            padded = f" {norm_key} "
            best_alias_len = 0
            for alias, mid in self._alias_to_id.items():
                if len(alias) >= 4 and len(alias) > best_alias_len and f" {alias} " in padded:
                    matched_id = mid
                    best_alias_len = len(alias)

        # 3. High-precision fuzzy match (strict 91% threshold to avoid false merges)
        if matched_id is None and self._alias_to_id and len(norm_key) >= 4:
            best = process.extractOne(
                norm_key,
                self._alias_to_id.keys(),
                scorer=fuzz.ratio,
                score_cutoff=91.0,
            )
            if best:
                matched_id = self._alias_to_id[best[0]]

        if matched_id is None:
            # Check DB directly in case another process inserted this normalized_key since our cache loaded
            existing_by_key = self.conn.execute(
                "SELECT id FROM merchants WHERE normalized_key = ?", (norm_key,)
            ).fetchone()
            if existing_by_key:
                matched_id = existing_by_key["id"]
                self._alias_to_id[norm_key] = matched_id
            else:
                # Create new canonical merchant
                candidate_id = _make_merchant_id(norm_key, domain)
                # Ensure unique primary key
                existing = self.conn.execute(
                    "SELECT id FROM merchants WHERE id = ?", (candidate_id,)
                ).fetchone()
                if existing:
                    suffix = hashlib.sha1(norm_key.encode("utf-8")).hexdigest()[:6]
                    candidate_id = f"{candidate_id}_{suffix}"

                name_he = raw_name.strip() if has_hebrew(raw_name) else raw_name.strip()
                name_en = raw_name.strip() if not has_hebrew(raw_name) else None

                cur = self.conn.execute(
                    """
                    INSERT OR IGNORE INTO merchants
                        (id, canonical_name_he, canonical_name_en, normalized_key, website_domain, primary_category, is_online_capable)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (candidate_id, name_he, name_en, norm_key, domain, category, int(is_online)),
                )
                if cur.rowcount == 0:
                    row = self.conn.execute(
                        "SELECT id FROM merchants WHERE normalized_key = ? OR id = ?",
                        (norm_key, candidate_id),
                    ).fetchone()
                    matched_id = row["id"] if row else candidate_id
                else:
                    matched_id = candidate_id
                self._alias_to_id[norm_key] = matched_id
                if domain:
                    self._domain_to_id[domain] = matched_id
                if has_hebrew(norm_key):
                    self._phonetic_to_id[hebrew_to_latin_phonetic(norm_key)] = matched_id
        else:
            # Enrich existing merchant with missing domain/online flag
            if domain and domain not in self._domain_to_id:
                self.conn.execute(
                    "UPDATE merchants SET website_domain = COALESCE(website_domain, ?) WHERE id = ?",
                    (domain, matched_id),
                )
                self._domain_to_id[domain] = matched_id
            if is_online:
                self.conn.execute(
                    "UPDATE merchants SET is_online_capable = 1 WHERE id = ?", (matched_id,)
                )

        # Register raw_name + search_words as aliases
        self._add_alias(norm_key, raw_name.strip(), matched_id, source)
        for sw in search_words or []:
            # Hever search_words sometimes come comma-separated inside one string
            for part in re.split(r"[,;/|]+", sw):
                alias_norm = normalize_text(part)
                if alias_norm and 2 <= len(alias_norm) <= 45 and alias_norm not in self._alias_to_id:
                    self._add_alias(alias_norm, part.strip(), matched_id, "hvr_search_words")

        return matched_id

    def _add_alias(self, alias_norm: str, raw_alias: str, merchant_id: str, source: str) -> None:
        if not alias_norm or alias_norm in self._alias_to_id:
            return
        self.conn.execute(
            """
            INSERT OR IGNORE INTO merchant_aliases (alias_normalized, raw_alias, merchant_id, source)
            VALUES (?, ?, ?, ?)
            """,
            (alias_norm, raw_alias, merchant_id, source),
        )
        self._alias_to_id[alias_norm] = merchant_id
        if has_hebrew(alias_norm):
            self._phonetic_to_id[hebrew_to_latin_phonetic(alias_norm)] = merchant_id
