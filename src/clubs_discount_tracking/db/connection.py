from __future__ import annotations

import sqlite3
from pathlib import Path
import sqlite_vec


SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def connect(db_path: Path | str, read_only: bool = False) -> sqlite3.Connection:
    path_str = str(db_path)
    if read_only and path_str != ":memory:":
        uri = f"file:{path_str}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    else:
        if path_str != ":memory:":
            Path(path_str).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path_str, check_same_thread=False, timeout=30.0)

    conn.row_factory = sqlite3.Row
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)

    if not read_only:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 10000;")
    return conn


def init_db(db_path: Path | str) -> sqlite3.Connection:
    conn = connect(db_path, read_only=False)
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(schema_sql)
    # Safe additive column migrations for existing databases
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(sync_runs)")}
    if "duration_ms" not in cols:
        conn.execute("ALTER TABLE sync_runs ADD COLUMN duration_ms INTEGER DEFAULT 0")
    if "diagnostics_json" not in cols:
        conn.execute("ALTER TABLE sync_runs ADD COLUMN diagnostics_json TEXT")
    inst_cols = {r["name"] for r in conn.execute("PRAGMA table_info(multi_brand_instruments)")}
    if "discount_is_estimate" not in inst_cols:
        conn.execute("ALTER TABLE multi_brand_instruments ADD COLUMN discount_is_estimate INTEGER NOT NULL DEFAULT 1")
    if "estimate_note" not in inst_cols:
        conn.execute("ALTER TABLE multi_brand_instruments ADD COLUMN estimate_note TEXT")
    if "discount_verified_at" not in inst_cols:
        conn.execute("ALTER TABLE multi_brand_instruments ADD COLUMN discount_verified_at TEXT")
    if "discount_source_url" not in inst_cols:
        conn.execute("ALTER TABLE multi_brand_instruments ADD COLUMN discount_source_url TEXT")
    link_cols = {r["name"] for r in conn.execute("PRAGMA table_info(instrument_merchants)")}
    if "source_url" not in link_cols:
        conn.execute("ALTER TABLE instrument_merchants ADD COLUMN source_url TEXT")
    # Links without a per-link issuer source are unverified guesses (e.g. old category/seed based links): purge.
    conn.execute("DELETE FROM instrument_merchants WHERE source_url IS NULL OR TRIM(source_url) = ''")
    prof_cols = {r["name"] for r in conn.execute("PRAGMA table_info(user_profiles)")}
    if prof_cols and "settings_json" not in prof_cols:
        conn.execute("ALTER TABLE user_profiles ADD COLUMN settings_json TEXT")
    conn.commit()
    return conn
