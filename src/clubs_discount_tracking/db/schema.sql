PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS clubs (
    id TEXT PRIMARY KEY,
    name_en TEXT NOT NULL,
    name_he TEXT NOT NULL,
    category TEXT NOT NULL,
    auth_mode TEXT NOT NULL,
    website_url TEXT,
    monthly_spend_requirement_nis REAL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS merchant_groups (
    id TEXT PRIMARY KEY,
    name_en TEXT NOT NULL,
    name_he TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS merchants (
    id TEXT PRIMARY KEY,
    canonical_name_he TEXT NOT NULL,
    canonical_name_en TEXT,
    normalized_key TEXT NOT NULL UNIQUE,
    website_domain TEXT,
    group_id TEXT REFERENCES merchant_groups(id),
    primary_category TEXT,
    is_online_capable INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS merchant_aliases (
    alias_normalized TEXT PRIMARY KEY,
    raw_alias TEXT NOT NULL,
    merchant_id TEXT NOT NULL REFERENCES merchants(id) ON DELETE CASCADE,
    source TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_merchant_aliases_merchant ON merchant_aliases(merchant_id);
CREATE INDEX IF NOT EXISTS idx_merchants_domain ON merchants(website_domain);
CREATE INDEX IF NOT EXISTS idx_merchants_group ON merchants(group_id);

CREATE TABLE IF NOT EXISTS multi_brand_instruments (
    id TEXT PRIMARY KEY,
    club_id TEXT NOT NULL REFERENCES clubs(id),
    name_he TEXT NOT NULL,
    name_en TEXT NOT NULL,
    discount_percent REAL NOT NULL,
    monthly_load_cap_nis REAL,
    per_tx_cap_nis REAL,
    double_discount_allowed INTEGER,
    channel TEXT DEFAULT 'both',
    terms_summary TEXT,
    source_url TEXT,
    last_verified_at TEXT NOT NULL,
    discount_is_estimate INTEGER NOT NULL DEFAULT 1,
    estimate_note TEXT,
    discount_verified_at TEXT,
    discount_source_url TEXT
);

CREATE TABLE IF NOT EXISTS instrument_merchants (
    instrument_id TEXT NOT NULL REFERENCES multi_brand_instruments(id) ON DELETE CASCADE,
    merchant_id TEXT NOT NULL REFERENCES merchants(id) ON DELETE CASCADE,
    limitations TEXT,
    is_online INTEGER DEFAULT 0,
    online_limitations TEXT,
    cities_json TEXT,
    branch_count INTEGER,
    last_seen_at TEXT NOT NULL,
    -- Acceptance is only 'confirmed' when the issuer's own published list/page is recorded here.
    source_url TEXT,
    PRIMARY KEY (instrument_id, merchant_id)
);

CREATE INDEX IF NOT EXISTS idx_inst_merch_merchant ON instrument_merchants(merchant_id);

CREATE TABLE IF NOT EXISTS offers (
    id TEXT PRIMARY KEY,
    club_id TEXT NOT NULL REFERENCES clubs(id),
    external_id TEXT NOT NULL,
    merchant_id TEXT REFERENCES merchants(id),
    raw_merchant_name TEXT,
    title TEXT NOT NULL,
    description TEXT,
    normalized_text TEXT NOT NULL,
    category TEXT,
    benefit_type TEXT NOT NULL,
    original_price_nis REAL,
    club_price_nis REAL,
    discount_percent REAL,
    discount_amount_nis REAL,
    min_spend_nis REAL,
    max_discount_nis REAL,
    requires_monthly_card_spend_nis REAL,
    double_discount_allowed INTEGER,
    channel TEXT DEFAULT 'both',
    cities_json TEXT,
    terms_raw TEXT,
    source_url TEXT NOT NULL,
    image_url TEXT,
    expires_at TEXT,
    content_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    UNIQUE(club_id, external_id)
);

CREATE INDEX IF NOT EXISTS idx_offers_merchant_active ON offers(merchant_id, is_active);
CREATE INDEX IF NOT EXISTS idx_offers_club_active ON offers(club_id, is_active);
CREATE INDEX IF NOT EXISTS idx_offers_category_active ON offers(category, is_active);

CREATE VIRTUAL TABLE IF NOT EXISTS offers_fts USING fts5(
    offer_id UNINDEXED,
    title,
    merchant_names,
    description,
    category,
    cities,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE VIRTUAL TABLE IF NOT EXISTS offers_vec USING vec0(
    offer_id TEXT PRIMARY KEY,
    embedding FLOAT[384] distance_metric=cosine
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    club_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    fetched_count INTEGER DEFAULT 0,
    prev_active_count INTEGER DEFAULT 0,
    added_count INTEGER DEFAULT 0,
    updated_count INTEGER DEFAULT 0,
    deactivated_count INTEGER DEFAULT 0,
    embedded_count INTEGER DEFAULT 0,
    duration_ms INTEGER DEFAULT 0,
    diagnostics_json TEXT,
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_runs_club_started ON sync_runs(club_id, started_at DESC);

CREATE TABLE IF NOT EXISTS user_profiles (
    profile_id TEXT PRIMARY KEY,
    club_ids_json TEXT NOT NULL,
    preferred_city TEXT,
    updated_at TEXT NOT NULL
);
