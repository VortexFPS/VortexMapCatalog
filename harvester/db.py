"""SQLite schema and helpers for VortexMapCatalog."""
from __future__ import annotations

import json
import os
import pathlib
import sqlite3
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_config() -> dict[str, Any]:
    cfg_path = REPO_ROOT / "config.json"
    with cfg_path.open("r", encoding="utf-8") as f:
        cfg = json.load(f)
    local_path = REPO_ROOT / "config.local.json"
    if local_path.exists():
        with local_path.open("r", encoding="utf-8") as f:
            local_cfg = json.load(f)
        for k, v in local_cfg.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k] = {**cfg[k], **v}
            else:
                cfg[k] = v
    return cfg


def get_db_path(cfg: dict[str, Any] | None = None) -> pathlib.Path:
    cfg = cfg or load_config()
    p = pathlib.Path(cfg["db_path"])
    if not p.is_absolute():
        p = REPO_ROOT / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def get_archive_root(cfg: dict[str, Any] | None = None) -> pathlib.Path:
    cfg = cfg or load_config()
    root = pathlib.Path(cfg["archive_root"])
    root.mkdir(parents=True, exist_ok=True)
    return root


def connect(cfg: dict[str, Any] | None = None) -> sqlite3.Connection:
    db_path = get_db_path(cfg)
    conn = sqlite3.connect(str(db_path), timeout=60.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    return conn


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS maps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,               -- canonical unique key, e.g. pk3 filename lower or historical:<game>:<map>:<ver>
    pk3_filename TEXT NOT NULL DEFAULT '',
    map_name TEXT NOT NULL DEFAULT '',       -- primary BSP name (lowercase)
    all_map_names TEXT NOT NULL DEFAULT '[]',-- JSON list of all BSPs inside pack
    title TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    primary_source TEXT NOT NULL DEFAULT '', -- fps_gratis | xonotic_server | rexuiz_server | rexdlc | xonotic_official | nexuiz_official
    sources_json TEXT NOT NULL DEFAULT '[]', -- JSON list of all sources where seen
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha1 TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL DEFAULT '',
    modified_date TEXT NOT NULL DEFAULT '',  -- YYYY-MM-DD
    download_url TEXT NOT NULL DEFAULT '',
    local_path TEXT NOT NULL DEFAULT '',     -- path under configured archive_root
    downloaded INTEGER NOT NULL DEFAULT 0,
    mapshot_url TEXT NOT NULL DEFAULT '',
    screenshot_urls TEXT NOT NULL DEFAULT '[]',
    gametypes_json TEXT NOT NULL DEFAULT '[]',
    weapons_json TEXT NOT NULL DEFAULT '[]',
    entities_json TEXT NOT NULL DEFAULT '{}',
    spawn_count INTEGER NOT NULL DEFAULT 0,
    team_count INTEGER NOT NULL DEFAULT 0,
    flag_count INTEGER NOT NULL DEFAULT 0,
    has_waypoints INTEGER NOT NULL DEFAULT 0,
    has_minimap INTEGER NOT NULL DEFAULT 0,
    has_strength INTEGER NOT NULL DEFAULT 0,
    has_shield INTEGER NOT NULL DEFAULT 0,
    has_map_source INTEGER NOT NULL DEFAULT 0,
    has_screenshot INTEGER NOT NULL DEFAULT 0,
    states_free_license INTEGER NOT NULL DEFAULT 0,
    license_status TEXT NOT NULL DEFAULT 'unknown', -- official_gpl | free_gpl_compatible | free_other | proprietary_port | unknown
    license_detail TEXT NOT NULL DEFAULT '',
    vortex_compatible INTEGER NOT NULL DEFAULT 0,
    vortex_compat_score INTEGER NOT NULL DEFAULT 0, -- 0..100
    vortex_compat_reasons TEXT NOT NULL DEFAULT '[]',
    server_count INTEGER NOT NULL DEFAULT 0,
    xonotic_server_count INTEGER NOT NULL DEFAULT 0,
    rexuiz_server_count INTEGER NOT NULL DEFAULT 0,
    xonstat_games INTEGER NOT NULL DEFAULT 0,
    xonstat_map_id INTEGER NOT NULL DEFAULT 0,
    is_popular INTEGER NOT NULL DEFAULT 0,          -- 1 when server_count >= 4
    tags_json TEXT NOT NULL DEFAULT '[]',
    historical_versions_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_maps_map_name ON maps(map_name);
CREATE INDEX IF NOT EXISTS idx_maps_pk3 ON maps(pk3_filename);
CREATE INDEX IF NOT EXISTS idx_maps_source ON maps(primary_source);
CREATE INDEX IF NOT EXISTS idx_maps_popular ON maps(is_popular, server_count DESC);
CREATE INDEX IF NOT EXISTS idx_maps_compat ON maps(vortex_compatible, license_status);
CREATE INDEX IF NOT EXISTS idx_maps_games ON maps(xonstat_games DESC);
CREATE INDEX IF NOT EXISTS idx_maps_date ON maps(modified_date DESC);

CREATE TABLE IF NOT EXISTS servers (
    address TEXT PRIMARY KEY,
    game TEXT NOT NULL DEFAULT 'xonotic',    -- xonotic | rexuiz
    hostname TEXT NOT NULL DEFAULT '',
    clean_hostname TEXT NOT NULL DEFAULT '',
    modname TEXT NOT NULL DEFAULT '',
    current_map TEXT NOT NULL DEFAULT '',
    clients INTEGER NOT NULL DEFAULT 0,
    maxclients INTEGER NOT NULL DEFAULT 0,
    bots INTEGER NOT NULL DEFAULT 0,
    gameversion TEXT NOT NULL DEFAULT '',
    qcstatus TEXT NOT NULL DEFAULT '',
    gametype TEXT NOT NULL DEFAULT '',
    curl_url TEXT NOT NULL DEFAULT '',
    probe_status TEXT NOT NULL DEFAULT '',   -- ok | rejected | timeout | full | skipped | udp_only
    probe_note TEXT NOT NULL DEFAULT '',
    lsmaps_count INTEGER NOT NULL DEFAULT 0,
    xonstat_server_id INTEGER NOT NULL DEFAULT 0,
    last_seen TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_servers_game ON servers(game);

CREATE TABLE IF NOT EXISTS server_maps (
    server_address TEXT NOT NULL,
    map_name TEXT NOT NULL,
    game TEXT NOT NULL DEFAULT 'xonotic',
    discovery_method TEXT NOT NULL DEFAULT 'current_map', -- current_map | lsmaps | fastdl | xonstat
    games_played INTEGER NOT NULL DEFAULT 0,
    last_seen TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (server_address, map_name)
);

CREATE INDEX IF NOT EXISTS idx_server_maps_map ON server_maps(map_name);
CREATE INDEX IF NOT EXISTS idx_server_maps_srv ON server_maps(server_address);

CREATE TABLE IF NOT EXISTS historical_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game TEXT NOT NULL,                      -- nexuiz | xonotic | rexuiz
    release_version TEXT NOT NULL,
    release_order INTEGER NOT NULL DEFAULT 0,
    map_name TEXT NOT NULL,
    bsp_filename TEXT NOT NULL DEFAULT '',
    bsp_sha256 TEXT NOT NULL DEFAULT '',
    bsp_size INTEGER NOT NULL DEFAULT 0,
    map_src_sha256 TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    gametypes_json TEXT NOT NULL DEFAULT '[]',
    pk3_origin TEXT NOT NULL DEFAULT '',
    local_path TEXT NOT NULL DEFAULT '',
    is_new_revision INTEGER NOT NULL DEFAULT 1,
    UNIQUE(game, release_version, map_name)
);

CREATE INDEX IF NOT EXISTS idx_hist_map ON historical_revisions(map_name);
CREATE INDEX IF NOT EXISTS idx_hist_game_ver ON historical_revisions(game, release_order);

CREATE TABLE IF NOT EXISTS download_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL UNIQUE,
    dest_path TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'fps_gratis', -- fps_gratis | xonotic_server | rexuiz_server | rexdlc | release_xonotic | release_nexuiz
    expected_size INTEGER NOT NULL DEFAULT 0,
    map_slug TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 100,       -- lower = downloaded sooner
    status TEXT NOT NULL DEFAULT 'pending',      -- pending | done | failed | skipped
    sha256 TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_dlq_status_prio ON download_queue(status, priority, id);
CREATE INDEX IF NOT EXISTS idx_dlq_slug ON download_queue(map_slug);

CREATE TABLE IF NOT EXISTS metadata_kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def init_db(cfg: dict[str, Any] | None = None) -> sqlite3.Connection:
    conn = connect(cfg)
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


def set_meta(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO metadata_kv(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value) if not isinstance(value, str) else value),
    )


def get_meta(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM metadata_kv WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except Exception:
        return row["value"]


if __name__ == "__main__":
    c = init_db()
    print(f"Database initialized at {get_db_path()}")
    c.close()
