"""Local HTTP server + complex-filter REST API for VortexMapCatalog."""
from __future__ import annotations

import argparse
import csv
import io
import json
import mimetypes
import os
import pathlib
import shutil
import sqlite3
import subprocess
import urllib.parse
import urllib.request
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from harvester.db import connect, get_archive_root, init_db, load_config

WEB_DIR = pathlib.Path(__file__).resolve().parent

# Allowed complex-filter fields and their types
FIELD_SPECS: dict[str, tuple[str, str]] = {
    "tag": ("tags_json", "json_list"),
    "gametype": ("gametypes_json", "json_list"),
    "weapon": ("weapons_json", "json_list"),
    "source": ("sources_json", "json_list"),
    "license_status": ("license_status", "enum"),
    "primary_source": ("primary_source", "enum"),
    "server_count": ("server_count", "int"),
    "xonotic_server_count": ("xonotic_server_count", "int"),
    "rexuiz_server_count": ("rexuiz_server_count", "int"),
    "xonstat_games": ("xonstat_games", "int"),
    "size_mb": ("size_bytes", "mb"),
    "spawn_count": ("spawn_count", "int"),
    "vortex_compat_score": ("vortex_compat_score", "int"),
    "is_popular": ("is_popular", "bool"),
    "vortex_compatible": ("vortex_compatible", "bool"),
    "has_map_source": ("has_map_source", "bool"),
    "has_waypoints": ("has_waypoints", "bool"),
    "has_minimap": ("has_minimap", "bool"),
    "has_strength": ("has_strength", "bool"),
    "has_shield": ("has_shield", "bool"),
    "has_screenshot": ("has_screenshot", "bool"),
    "states_free_license": ("states_free_license", "bool"),
    "downloaded": ("downloaded", "bool"),
    "map_name": ("map_name", "text"),
    "title": ("title", "text"),
    "author": ("author", "text"),
    "pk3_filename": ("pk3_filename", "text"),
    "modified_date": ("modified_date", "text"),
    "server_address": ("server_address", "server_subquery"),
}

SORT_SQL = {
    "popular": "m.server_count DESC, m.xonstat_games DESC, m.vortex_compat_score DESC, m.map_name ASC",
    "xonstat": "m.xonstat_games DESC, m.server_count DESC, m.map_name ASC",
    "compat": "m.vortex_compatible DESC, m.vortex_compat_score DESC, m.server_count DESC, m.map_name ASC",
    "newest": "m.modified_date DESC, m.server_count DESC, m.map_name ASC",
    "smallest": "CASE WHEN m.size_bytes > 0 THEN m.size_bytes ELSE 999999999999 END ASC, m.map_name ASC",
    "largest": "m.size_bytes DESC, m.map_name ASC",
    "name": "m.map_name ASC, m.pk3_filename ASC",
}


def _compile_rule(rule: dict[str, Any], params: list[Any]) -> str | None:
    field = str(rule.get("field") or "").strip()
    op = str(rule.get("op") or "is").strip().lower()
    val = rule.get("value")
    if field not in FIELD_SPECS:
        return None
    col, kind = FIELD_SPECS[field]

    if kind == "json_list":
        sval = str(val or "").strip().lower()
        if not sval:
            return None
        needle = f'%"{sval}"%'
        if op in ("is", "has", "contains", "in", "="):
            params.append(needle)
            return f"LOWER(m.{col}) LIKE ?"
        elif op in ("is_not", "lacks", "not_contains", "not_in", "!="):
            params.append(needle)
            return f"LOWER(m.{col}) NOT LIKE ?"
        return None

    if kind == "enum":
        sval = str(val or "").strip().lower()
        if not sval:
            return None
        if op in ("is", "=", "eq"):
            params.append(sval)
            return f"LOWER(m.{col}) = ?"
        elif op in ("is_not", "!=", "neq"):
            params.append(sval)
            return f"LOWER(m.{col}) != ?"
        return None

    if kind == "bool":
        b = 1 if str(val).lower() in ("1", "true", "yes", "on") else 0
        if op in ("is_not", "!="):
            b = 1 - b
        params.append(b)
        return f"m.{col} = ?"

    if kind in ("int", "mb"):
        try:
            num = float(val)
        except (TypeError, ValueError):
            return None
        if kind == "mb":
            num = int(num * 1024 * 1024)
        else:
            num = int(num)
        op_map = {">=": ">=", "<=": "<=", ">": ">", "<": "<", "=": "=", "is": "=", "!=": "!="}
        sql_op = op_map.get(op, ">=")
        params.append(num)
        return f"m.{col} {sql_op} ?"

    if kind == "text":
        sval = str(val or "").strip()
        if not sval:
            return None
        if op in ("contains", "has"):
            params.append(f"%{sval.lower()}%")
            return f"LOWER(m.{col}) LIKE ?"
        elif op in ("not_contains", "lacks"):
            params.append(f"%{sval.lower()}%")
            return f"LOWER(m.{col}) NOT LIKE ?"
        elif op in ("is", "="):
            params.append(sval.lower())
            return f"LOWER(m.{col}) = ?"
        elif op in ("is_not", "!="):
            params.append(sval.lower())
            return f"LOWER(m.{col}) != ?"
        elif op in (">=", "<=", ">", "<"):
            params.append(sval)
            return f"m.{col} {op} ?"
        return None

    if kind == "server_subquery":
        sval = str(val or "").strip()
        if not sval:
            return None
        neg = op in ("is_not", "not_contains", "lacks", "!=")
        params.append(f"%{sval.lower()}%")
        exists = (
            "EXISTS (SELECT 1 FROM server_maps sm WHERE sm.map_name = m.map_name "
            "AND LOWER(sm.server_address) LIKE ?)"
        )
        return f"NOT {exists}" if neg else exists

    return None


def _compile_filter_tree(node: dict[str, Any] | None, params: list[Any]) -> str | None:
    """Compile nested AND/OR/NOT rule groups into parameterized SQL."""
    if not node or not isinstance(node, dict):
        return None
    if "field" in node:
        return _compile_rule(node, params)
    logic = str(node.get("logic") or "AND").upper()
    rules = node.get("rules") or []
    parts: list[str] = []
    for r in rules:
        sub = _compile_filter_tree(r, params)
        if sub:
            parts.append(sub)
    if not parts:
        return None
    if logic == "NOT":
        return "NOT (" + " AND ".join(parts) + ")"
    joiner = " OR " if logic == "OR" else " AND "
    return "(" + joiner.join(parts) + ")"


def _build_where(q_params: dict[str, Any]) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    search = str(q_params.get("q") or "").strip()
    if search:
        for tok in search.split():
            neg = tok.startswith("-") and len(tok) > 1
            term = tok[1:] if neg else tok
            like = f"%{term.lower()}%"
            expr = "(LOWER(m.map_name) LIKE ? OR LOWER(m.title) LIKE ? OR LOWER(m.author) LIKE ? OR LOWER(m.pk3_filename) LIKE ? OR LOWER(m.tags_json) LIKE ?)"
            params.extend([like, like, like, like, like])
            clauses.append(f"NOT {expr}" if neg else expr)

    # Quick shorthand params
    for key in ("gametype", "weapon", "source", "tag", "license_status", "server_address"):
        val = q_params.get(key)
        if val:
            sub = _compile_rule({"field": key, "op": "is", "value": val}, params)
            if sub:
                clauses.append(sub)

    for bkey in ("is_popular", "vortex_compatible", "has_map_source", "has_waypoints", "has_screenshot", "downloaded"):
        val = q_params.get(bkey)
        if val in ("1", "true", True):
            clauses.append(f"m.{bkey} = 1")
        elif val in ("0", "false", False):
            clauses.append(f"m.{bkey} = 0")

    min_srv = q_params.get("min_servers")
    if min_srv not in (None, ""):
        try:
            params.append(int(min_srv))
            clauses.append("m.server_count >= ?")
        except ValueError:
            pass

    # Complex filter JSON tree
    ftree = q_params.get("filter")
    if isinstance(ftree, str) and ftree.strip():
        try:
            ftree = json.loads(ftree)
        except Exception:
            ftree = None
    if isinstance(ftree, dict):
        compiled = _compile_filter_tree(ftree, params)
        if compiled:
            clauses.append(compiled)

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return where_sql, params


def _row_to_map_dict(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": r["id"],
        "slug": r["slug"],
        "pk3_filename": r["pk3_filename"],
        "map_name": r["map_name"],
        "all_map_names": json.loads(r["all_map_names"] or "[]"),
        "title": r["title"],
        "author": r["author"],
        "description": r["description"],
        "primary_source": r["primary_source"],
        "sources": json.loads(r["sources_json"] or "[]"),
        "size_bytes": r["size_bytes"],
        "sha1": r["sha1"],
        "sha256": r["sha256"],
        "modified_date": r["modified_date"],
        "download_url": r["download_url"],
        "local_path": r["local_path"],
        "downloaded": bool(r["downloaded"]),
        "mapshot_url": r["mapshot_url"],
        "screenshot_urls": json.loads(r["screenshot_urls"] or "[]"),
        "gametypes": json.loads(r["gametypes_json"] or "[]"),
        "weapons": json.loads(r["weapons_json"] or "[]"),
        "spawn_count": r["spawn_count"],
        "team_count": r["team_count"],
        "flag_count": r["flag_count"],
        "has_waypoints": bool(r["has_waypoints"]),
        "has_minimap": bool(r["has_minimap"]),
        "has_strength": bool(r["has_strength"]),
        "has_shield": bool(r["has_shield"]),
        "has_map_source": bool(r["has_map_source"]),
        "has_screenshot": bool(r["has_screenshot"]),
        "states_free_license": bool(r["states_free_license"]),
        "license_status": r["license_status"],
        "license_detail": r["license_detail"],
        "vortex_compatible": bool(r["vortex_compatible"]),
        "vortex_compat_score": r["vortex_compat_score"],
        "vortex_compat_reasons": json.loads(r["vortex_compat_reasons"] or "[]"),
        "server_count": r["server_count"],
        "xonotic_server_count": r["xonotic_server_count"],
        "rexuiz_server_count": r["rexuiz_server_count"],
        "xonstat_games": r["xonstat_games"],
        "is_popular": bool(r["is_popular"]),
        "tags": json.loads(r["tags_json"] or "[]"),
        "historical_versions": json.loads(r["historical_versions_json"] or "[]"),
    }


class CatalogHandler(BaseHTTPRequestHandler):
    cfg: dict[str, Any] = {}
    archive_root: pathlib.Path = pathlib.Path(".")

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _send_json(self, obj: Any, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_file(self, path: pathlib.Path, download_name: str | None = None) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        ctype, _ = mimetypes.guess_type(str(path))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(path.stat().st_size))
        if path.suffix.lower() in (".html", ".js", ".css"):
            self.send_header("Cache-Control", "no-store")
        if download_name:
            self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.end_headers()
        with path.open("rb") as f:
            while True:
                chunk = f.read(256 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query).items()}

        if path == "/" or path == "/index.html":
            return self._send_file(WEB_DIR / "index.html")
        if path in ("/app.js", "/styles.css"):
            return self._send_file(WEB_DIR / path.lstrip("/"))
        if path.startswith("/api/local-shot/"):
            fname = pathlib.Path(urllib.parse.unquote(path[len("/api/local-shot/"):])).name
            return self._send_file(self.archive_root / "mapshots" / fname)

        if path == "/api/stats":
            return self._handle_stats()
        if path == "/api/maps":
            return self._handle_maps(qs)
        if path.startswith("/api/maps/"):
            try:
                mid = int(path[len("/api/maps/"):])
            except ValueError:
                return self._send_json({"error": "invalid map id"}, 400)
            return self._handle_map_detail(mid)
        if path == "/api/servers":
            return self._handle_servers(qs)
        if path == "/api/history":
            return self._handle_history(qs)
        if path.startswith("/api/download/"):
            try:
                mid = int(path[len("/api/download/"):])
            except ValueError:
                return self._send_json({"error": "invalid map id"}, 400)
            return self._handle_download(mid)
        if path == "/api/export":
            return self._handle_export(qs)

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/maps/query":
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(min(length, 2 * 1024 * 1024))
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception:
                return self._send_json({"error": "invalid JSON"}, 400)
            return self._handle_maps(body)
        if parsed.path.startswith("/api/launch/"):
            try:
                mid = int(parsed.path[len("/api/launch/"):])
            except ValueError:
                return self._send_json({"error": "invalid map id"}, 400)
            return self._handle_launch(mid)
        self.send_error(HTTPStatus.NOT_FOUND)

    def _handle_stats(self) -> None:
        conn = connect(self.cfg)
        try:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_maps,
                    SUM(is_popular) AS popular_maps,
                    SUM(vortex_compatible) AS vortex_compatible,
                    SUM(CASE WHEN is_popular=1 AND vortex_compatible=1 THEN 1 ELSE 0 END) AS popular_and_compatible,
                    SUM(CASE WHEN server_count > 0 THEN 1 ELSE 0 END) AS on_live_servers,
                    SUM(CASE WHEN rexuiz_server_count > 0 THEN 1 ELSE 0 END) AS on_rexuiz_servers,
                    SUM(downloaded) AS downloaded_maps,
                    SUM(size_bytes) AS total_catalog_bytes,
                    SUM(CASE WHEN downloaded=1 THEN size_bytes ELSE 0 END) AS downloaded_bytes,
                    SUM(has_map_source) AS with_source,
                    SUM(CASE WHEN license_status='official_gpl' THEN 1 ELSE 0 END) AS official_gpl,
                    SUM(CASE WHEN license_status='free_gpl_compatible' THEN 1 ELSE 0 END) AS free_gpl_compatible,
                    SUM(CASE WHEN license_status='proprietary_port' THEN 1 ELSE 0 END) AS proprietary_port
                FROM maps
                """
            ).fetchone()
            srv = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_servers,
                    SUM(CASE WHEN game='xonotic' THEN 1 ELSE 0 END) AS xonotic_servers,
                    SUM(CASE WHEN game='rexuiz' THEN 1 ELSE 0 END) AS rexuiz_servers,
                    SUM(CASE WHEN lsmaps_count > 0 THEN 1 ELSE 0 END) AS servers_with_lsmaps
                FROM servers
                """
            ).fetchone()
            sm_cnt = conn.execute("SELECT COUNT(*) AS c FROM server_maps").fetchone()["c"]
            hist = conn.execute(
                """
                SELECT game, COUNT(DISTINCT release_version) AS releases,
                       COUNT(DISTINCT map_name) AS unique_maps,
                       SUM(is_new_revision) AS unique_revisions,
                       COUNT(*) AS total_snapshots
                FROM historical_revisions
                GROUP BY game
                """
            ).fetchall()
            dlq = conn.execute(
                """
                SELECT category, status, COUNT(*) AS cnt, SUM(expected_size) AS bytes
                FROM download_queue
                GROUP BY category, status
                """
            ).fetchall()
            # Top tag counts
            tag_counts: dict[str, int] = {}
            for tr in conn.execute("SELECT tags_json FROM maps"):
                for t in json.loads(tr["tags_json"] or "[]"):
                    tag_counts[t] = tag_counts.get(t, 0) + 1
            top_tags = sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))

            self._send_json({
                "archive_root": str(self.archive_root),
                "maps": dict(row),
                "servers": dict(srv),
                "server_map_links": sm_cnt,
                "history": [dict(h) for h in hist],
                "downloads": [dict(d) for d in dlq],
                "tags": [{"tag": k, "count": v} for k, v in top_tags],
            })
        finally:
            conn.close()

    def _handle_maps(self, q_params: dict[str, Any]) -> None:
        where_sql, params = _build_where(q_params)
        sort_key = str(q_params.get("sort") or "popular")
        order_sql = SORT_SQL.get(sort_key, SORT_SQL["popular"])
        page = max(1, int(q_params.get("page") or 1))
        per_page = min(200, max(12, int(q_params.get("per_page") or 48)))
        offset = (page - 1) * per_page
        dedupe = q_params.get("dedupe") in ("1", "true", True)

        conn = connect(self.cfg)
        try:
            if dedupe:
                # Pick the highest-scoring / best-documented pack per unique map_name
                base_cte = f"""
                WITH ranked AS (
                    SELECT m.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY LOWER(m.map_name)
                               ORDER BY m.vortex_compatible DESC, m.vortex_compat_score DESC,
                                        m.has_screenshot DESC, m.has_map_source DESC,
                                        m.downloaded DESC, m.modified_date DESC, m.id ASC
                           ) AS rn
                    FROM maps m {where_sql}
                )
                """
                total = conn.execute(f"{base_cte} SELECT COUNT(*) AS c FROM ranked WHERE rn = 1", params).fetchone()["c"]
                rows = conn.execute(
                    f"{base_cte} SELECT m.* FROM ranked m WHERE rn = 1 ORDER BY {order_sql} LIMIT ? OFFSET ?",
                    params + [per_page, offset],
                ).fetchall()
            else:
                total = conn.execute(f"SELECT COUNT(*) AS c FROM maps m {where_sql}", params).fetchone()["c"]
                rows = conn.execute(
                    f"SELECT m.* FROM maps m {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                    params + [per_page, offset],
                ).fetchall()
            self._send_json({
                "total": total,
                "page": page,
                "per_page": per_page,
                "pages": max(1, (total + per_page - 1) // per_page),
                "items": [_row_to_map_dict(r) for r in rows],
            })
        finally:
            conn.close()

    def _handle_map_detail(self, mid: int) -> None:
        conn = connect(self.cfg)
        try:
            r = conn.execute("SELECT * FROM maps WHERE id=?", (mid,)).fetchone()
            if not r:
                return self._send_json({"error": "not found"}, 404)
            data = _row_to_map_dict(r)
            data["entities"] = json.loads(r["entities_json"] or "{}")

            all_names = data["all_map_names"] or [data["map_name"]]
            placeholders = ",".join("?" for _ in all_names)
            srvs = conn.execute(
                f"""
                SELECT s.address, s.game, s.clean_hostname, s.clients, s.maxclients,
                       s.current_map, s.curl_url, sm.discovery_method, sm.games_played, sm.map_name
                FROM server_maps sm
                JOIN servers s ON s.address = sm.server_address
                WHERE sm.map_name IN ({placeholders})
                ORDER BY s.game, s.clients DESC, s.clean_hostname ASC
                """,
                all_names,
            ).fetchall()
            data["servers"] = [dict(x) for x in srvs]

            hrows = conn.execute(
                f"""
                SELECT game, release_version, map_name, bsp_sha256, bsp_size,
                       map_src_sha256, title, author, gametypes_json, pk3_origin, local_path, is_new_revision
                FROM historical_revisions
                WHERE map_name IN ({placeholders})
                ORDER BY game, release_order, release_version
                """,
                all_names,
            ).fetchall()
            data["historical_revisions"] = [dict(x) for x in hrows]
            self._send_json(data)
        finally:
            conn.close()

    def _handle_servers(self, qs: dict[str, Any]) -> None:
        game = str(qs.get("game") or "").strip().lower()
        q = str(qs.get("q") or "").strip().lower()
        conn = connect(self.cfg)
        try:
            clauses = []
            params: list[Any] = []
            if game in ("xonotic", "rexuiz"):
                clauses.append("s.game = ?")
                params.append(game)
            if q:
                clauses.append("(LOWER(s.clean_hostname) LIKE ? OR LOWER(s.address) LIKE ? OR LOWER(s.current_map) LIKE ? OR LOWER(s.curl_url) LIKE ?)")
                params.extend([f"%{q}%"] * 4)
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            srvs = conn.execute(
                f"SELECT s.* FROM servers s {where_sql} ORDER BY s.lsmaps_count DESC, s.clients DESC, s.clean_hostname ASC",
                params,
            ).fetchall()
            # Fetch maplists per server
            maps_by_srv: dict[str, list[str]] = {}
            for row in conn.execute("SELECT server_address, map_name FROM server_maps ORDER BY map_name ASC"):
                maps_by_srv.setdefault(row["server_address"], []).append(row["map_name"])
            out = []
            for s in srvs:
                d = dict(s)
                d["maps"] = maps_by_srv.get(s["address"], [])
                d["map_count"] = len(d["maps"])
                out.append(d)
            self._send_json({"total": len(out), "items": out})
        finally:
            conn.close()

    def _handle_history(self, qs: dict[str, Any]) -> None:
        game = str(qs.get("game") or "").strip().lower()
        q = str(qs.get("q") or "").strip().lower()
        conn = connect(self.cfg)
        try:
            clauses = []
            params: list[Any] = []
            if game in ("nexuiz", "xonotic", "rexuiz"):
                clauses.append("game = ?")
                params.append(game)
            if q:
                clauses.append("(LOWER(map_name) LIKE ? OR LOWER(title) LIKE ? OR LOWER(author) LIKE ? OR LOWER(release_version) LIKE ?)")
                params.extend([f"%{q}%"] * 4)
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(
                f"SELECT * FROM historical_revisions {where_sql} ORDER BY map_name ASC, game ASC, release_order ASC",
                params,
            ).fetchall()
            # Group by (game, map_name)
            grouped: dict[tuple[str, str], dict[str, Any]] = {}
            for r in rows:
                key = (r["game"], r["map_name"])
                entry = grouped.setdefault(key, {
                    "game": r["game"],
                    "map_name": r["map_name"],
                    "title": r["title"],
                    "author": r["author"],
                    "gametypes": json.loads(r["gametypes_json"] or "[]"),
                    "versions": [],
                    "unique_revisions": 0,
                })
                if r["title"]:
                    entry["title"] = r["title"]
                if r["author"]:
                    entry["author"] = r["author"]
                entry["versions"].append({
                    "version": r["release_version"],
                    "sha256": r["bsp_sha256"][:12],
                    "size": r["bsp_size"],
                    "is_new_revision": bool(r["is_new_revision"]),
                    "local_path": r["local_path"],
                })
                if r["is_new_revision"]:
                    entry["unique_revisions"] += 1
            items = sorted(grouped.values(), key=lambda x: (-x["unique_revisions"], x["game"], x["map_name"]))
            self._send_json({"total": len(items), "items": items})
        finally:
            conn.close()

    def _handle_launch(self, mid: int) -> None:
        """Stage a map into ~/XonData/data/maps/ (downloading on-the-fly if needed) and launch Vortex Arena."""
        conn = connect(self.cfg)
        try:
            r = conn.execute("SELECT * FROM maps WHERE id=?", (mid,)).fetchone()
            if not r:
                return self._send_json({"ok": False, "error": "Map not found"}, 404)

            # Pick freshest built VortexArena.exe among configured candidates
            exe_cands = [pathlib.Path(p) for p in self.cfg.get("vortex_arena_exe_candidates", [])]
            existing_exes = [p for p in exe_cands if p.exists()]
            if not existing_exes:
                return self._send_json({"ok": False, "error": "No exported VortexArena.exe found. Run `./vx export` in VortexArena first."}, 400)
            exe_path = max(existing_exes, key=lambda p: p.stat().st_mtime)

            # Pair exe with its matching repo data/ directory (or first existing data candidate with maps)
            repo_data = exe_path.parent.parent.parent / "data"
            data_dir = repo_data if (repo_data / "core.pk3dir").exists() else None
            if not data_dir:
                for dp in self.cfg.get("vortex_arena_data_candidates", []):
                    p = pathlib.Path(dp)
                    if (p / "core.pk3dir").exists():
                        data_dir = p
                        break
            if not data_dir:
                return self._send_json({"ok": False, "error": "Could not locate Vortex Arena data/ folder."}, 400)

            map_name = (r["map_name"] or "").strip()
            if not map_name:
                return self._send_json({"ok": False, "error": "Map entry has no BSP map_name."}, 400)

            user_maps_cfg = (self.cfg.get("vortex_user_maps_dir") or "").strip()
            user_maps = pathlib.Path(user_maps_cfg) if user_maps_cfg else (pathlib.Path.home() / "XonData" / "data" / "maps")
            user_maps.mkdir(parents=True, exist_ok=True)
            local_p = pathlib.Path(r["local_path"]) if r["local_path"] else None

            # Download on-the-fly if not archived on S:\ yet
            if (not local_p or not local_p.exists()) and r["download_url"]:
                if not local_p:
                    fname = r["pk3_filename"] or f"{map_name}.pk3"
                    local_p = self.archive_root / "fps_gratis" / fname
                local_p.parent.mkdir(parents=True, exist_ok=True)
                part = local_p.with_suffix(local_p.suffix + ".part")
                req = urllib.request.Request(r["download_url"], headers={"User-Agent": "VortexMapCatalog/1.0"})
                with urllib.request.urlopen(req, timeout=90) as resp, part.open("wb") as out:
                    shutil.copyfileobj(resp, out, 256 * 1024)
                part.replace(local_p)
                conn.execute("UPDATE maps SET downloaded=1, local_path=? WHERE id=?", (str(local_p), mid))
                conn.execute("UPDATE download_queue SET status='done' WHERE map_slug=?", (r["slug"],))
                conn.commit()

            staged_path = ""
            if local_p and local_p.exists():
                if local_p.suffix.lower() == ".pk3":
                    dest_pk3 = user_maps / local_p.name
                    if not dest_pk3.exists() or dest_pk3.stat().st_size != local_p.stat().st_size:
                        shutil.copy2(local_p, dest_pk3)
                    staged_path = str(dest_pk3)
                elif local_p.suffix.lower() == ".bsp":
                    # Package historical extracted .bsp (+ sibling .mapinfo/.waypoints/.ent) into a clean .pk3
                    dest_pk3 = user_maps / f"vcat_{local_p.stem}.pk3"
                    with zipfile.ZipFile(dest_pk3, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                        zf.write(local_p, f"maps/{map_name}.bsp")
                        for ext in (".mapinfo", ".waypoints", ".ent", ".cfg"):
                            sib = local_p.with_suffix(ext)
                            if sib.exists():
                                zf.write(sib, f"maps/{map_name}{ext}")
                    staged_path = str(dest_pk3)

            creationflags = 0
            if os.name == "nt":
                creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            proc = subprocess.Popen(
                [str(exe_path), "--data", str(data_dir), "--map", map_name],
                cwd=str(exe_path.parent.parent.parent),
                creationflags=creationflags,
                close_fds=True,
            )
            self._send_json({
                "ok": True,
                "pid": proc.pid,
                "map_name": map_name,
                "exe": str(exe_path),
                "staged_path": staged_path,
                "message": f"Launched Vortex Arena on '{map_name}' (PID {proc.pid}). Press F8 -> Style for procedural decoration.",
            })
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
        finally:
            conn.close()

    def _handle_download(self, mid: int) -> None:
        conn = connect(self.cfg)
        try:
            r = conn.execute("SELECT pk3_filename, local_path, download_url FROM maps WHERE id=?", (mid,)).fetchone()
            if not r:
                return self.send_error(HTTPStatus.NOT_FOUND)
            lp = pathlib.Path(r["local_path"]) if r["local_path"] else None
            if lp and lp.exists() and lp.is_file():
                return self._send_file(lp, download_name=lp.name)
            if r["download_url"]:
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", r["download_url"])
                self.end_headers()
                return
            self.send_error(HTTPStatus.NOT_FOUND)
        finally:
            conn.close()

    def _handle_export(self, qs: dict[str, Any]) -> None:
        fmt = str(qs.get("format") or "csv").lower()
        where_sql, params = _build_where(qs)
        sort_key = str(qs.get("sort") or "popular")
        order_sql = SORT_SQL.get(sort_key, SORT_SQL["popular"])
        conn = connect(self.cfg)
        try:
            rows = conn.execute(f"SELECT m.* FROM maps m {where_sql} ORDER BY {order_sql} LIMIT 20000", params).fetchall()
            if fmt == "json":
                raw = json.dumps([_row_to_map_dict(r) for r in rows], indent=2).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="vortex-maps-filtered.json"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["map_name", "title", "author", "pk3_filename", "server_count", "xonotic_servers", "rexuiz_servers", "xonstat_games", "is_popular", "vortex_compatible", "compat_score", "license_status", "has_map_source", "gametypes", "tags", "size_bytes", "local_path", "download_url"])
            for r in rows:
                w.writerow([
                    r["map_name"], r["title"], r["author"], r["pk3_filename"],
                    r["server_count"], r["xonotic_server_count"], r["rexuiz_server_count"], r["xonstat_games"],
                    r["is_popular"], r["vortex_compatible"], r["vortex_compat_score"], r["license_status"],
                    r["has_map_source"], r["gametypes_json"], r["tags_json"], r["size_bytes"],
                    r["local_path"], r["download_url"],
                ])
            raw = buf.getvalue().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="vortex-maps-filtered.csv"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        finally:
            conn.close()


def run_server(host: str | None = None, port: int | None = None) -> None:
    cfg = load_config()
    init_db(cfg).close()
    h = host or cfg.get("web_host", "127.0.0.1")
    p = int(port or cfg.get("web_port", 8787))
    CatalogHandler.cfg = cfg
    CatalogHandler.archive_root = get_archive_root(cfg)
    httpd = ThreadingHTTPServer((h, p), CatalogHandler)
    print(f"VortexMapCatalog server running at http://{h}:{p}/ (archive: {CatalogHandler.archive_root})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    args = ap.parse_args()
    run_server(args.host, args.port)
