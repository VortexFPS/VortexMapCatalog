"""Archive and index every official map across all Nexuiz (1.1-2.5.2), Xonotic (0.1.0preview-0.8.6), and Rexuiz releases."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import json
import os
import pathlib
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

from .db import get_archive_root, init_db, load_config, set_meta

HDRS = {"User-Agent": "VortexMapCatalog/1.0 (https://github.com/VortexFPS)"}

# Ordered list of official Xonotic release zips on dl.xonotic.org
XONOTIC_RELEASES = [
    ("0.1.0preview", 10, "https://dl.xonotic.org/xonotic-0.1.0preview.zip"),
    ("0.5.0", 20, "https://dl.xonotic.org/xonotic-0.5.0.zip"),
    ("0.6.0", 30, "https://dl.xonotic.org/xonotic-0.6.0.zip"),
    ("0.7.0", 40, "https://dl.xonotic.org/xonotic-0.7.0.zip"),
    ("0.8.0", 50, "https://dl.xonotic.org/xonotic-0.8.0.zip"),
    ("0.8.1", 60, "https://dl.xonotic.org/xonotic-0.8.1.zip"),
    ("0.8.2", 70, "https://dl.xonotic.org/xonotic-0.8.2.zip"),
    ("0.8.5", 80, "https://dl.xonotic.org/xonotic-0.8.5.zip"),
    ("0.8.6", 90, "https://dl.xonotic.org/xonotic-0.8.6.zip"),
]

# Ordered list of official Nexuiz full release zips on SourceForge
NEXUIZ_RELEASES = [
    ("1.1", 10, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/Release1.1/nexuiz11.zip/download"),
    ("1.2", 20, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-1.2/nexuiz12.zip/download"),
    ("1.2.1", 30, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-1.2.1/nexuiz121.zip/download"),
    ("1.5", 40, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-1.5/nexuiz-15.zip/download"),
    ("2.0", 50, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-2.0/nexuiz-20.zip/download"),
    ("2.1", 60, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-2.1/nexuiz-21.zip/download"),
    ("2.2.1", 70, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-2.2.1/nexuiz-221.zip/download"),
    ("2.2.2", 80, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-2.2.2/nexuiz-v222.zip/download"),
    ("2.2.3", 90, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-2.2.3/nexuiz-223.zip/download"),
    ("2.3", 100, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-2.3/nexuiz-23.zip/download"),
    ("2.4", 110, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-2.4/nexuiz-24.zip/download"),
    ("2.4.2", 120, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/nexuiz-2.4.2/nexuiz-242.zip/download"),
    ("2.5", 130, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/Nexuiz%202.5/nexuiz-25.zip/download"),
    ("2.5.1", 140, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/Nexuiz%202.5.1/nexuiz-251.zip/download"),
    ("2.5.2", 150, "https://sourceforge.net/projects/nexuiz/files/NexuizRelease/Nexuiz%202.5.2/nexuiz-252.zip/download"),
]


def _parse_mapinfo(text: str) -> dict[str, Any]:
    title = ""
    author = ""
    desc = ""
    gametypes: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("//"):
            continue
        parts = s.split(None, 1)
        if len(parts) < 2:
            continue
        k, v = parts[0].lower(), parts[1].strip()
        if k == "title":
            title = v
        elif k == "author":
            author = v
        elif k == "description":
            desc = (desc + " " + v).strip() if desc else v
        elif k in ("gametype", "type"):
            gt = v.split()[0].lower()
            if gt not in gametypes:
                gametypes.append(gt)
    return {"title": title, "author": author, "description": desc, "gametypes": gametypes}


def _download_file(url: str, dest: pathlib.Path) -> pathlib.Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 100000:
        return dest
    part = dest.with_suffix(dest.suffix + ".part")
    print(f"Downloading {url} -> {dest.name} ...", flush=True)
    req = urllib.request.Request(url, headers=HDRS)
    with urllib.request.urlopen(req, timeout=180) as resp, part.open("wb") as out:
        written = 0
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
            written += len(chunk)
    part.replace(dest)
    print(f"  Saved {dest.name} ({written/1e6:.1f} MB)", flush=True)
    return dest


def _extract_maps_from_pk3_bytes(
    zf: zipfile.ZipFile,
    pk3_name: str,
    game: str,
    version: str,
    order: int,
    out_dir: pathlib.Path,
    shots_dir: pathlib.Path,
    seen_hashes_by_map: dict[str, set[str]],
    conn,
    now_iso: str,
) -> int:
    names = zf.namelist()
    by_lower = {n.lower(): n for n in names}
    bsps = [n for n in names if re.match(r"^maps/[^/]+\.bsp$", n, re.I)]
    if not bsps:
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    shots_dir.mkdir(parents=True, exist_ok=True)
    cur = conn.cursor()
    added = 0

    for bsp_entry in bsps:
        mname = pathlib.Path(bsp_entry).stem.lower()
        bsp_bytes = zf.read(bsp_entry)
        bsp_sha = hashlib.sha256(bsp_bytes).hexdigest()
        bsp_size = len(bsp_bytes)

        prev_set = seen_hashes_by_map.setdefault(mname, set())
        is_new_rev = 1 if bsp_sha not in prev_set else 0
        prev_set.add(bsp_sha)

        # Parse .mapinfo if present
        mi_key = f"maps/{mname}.mapinfo"
        mi = {"title": "", "author": "", "description": "", "gametypes": []}
        if mi_key in by_lower:
            try:
                mi = _parse_mapinfo(zf.read(by_lower[mi_key]).decode("utf-8", "ignore"))
            except Exception:
                pass

        # Extract .map source hash if present
        src_sha = ""
        map_key = f"maps/{mname}.map"
        if map_key in by_lower:
            src_bytes = zf.read(by_lower[map_key])
            src_sha = hashlib.sha256(src_bytes).hexdigest()

        # Save unique revision files under <archive_root>/historical/<game>/<version>/
        dest_bsp = out_dir / f"{mname}_{bsp_sha[:8]}.bsp"
        if is_new_rev and not dest_bsp.exists():
            dest_bsp.write_bytes(bsp_bytes)
            for ext in (".mapinfo", ".waypoints", ".map", ".ent", ".cfg"):
                k = f"maps/{mname}{ext}"
                if k in by_lower:
                    (out_dir / f"{mname}_{bsp_sha[:8]}{ext}").write_bytes(zf.read(by_lower[k]))

        # Save mapshot jpg/png if present
        local_shot_rel = ""
        for ext in (".jpg", ".png"):
            k = f"maps/{mname}{ext}"
            if k in by_lower:
                shot_file = shots_dir / f"{game}_{mname}{ext}"
                if not shot_file.exists():
                    shot_file.write_bytes(zf.read(by_lower[k]))
                local_shot_rel = f"/api/local-shot/{shot_file.name}"
                break

        has_wp = 1 if f"maps/{mname}.waypoints" in by_lower else 0
        has_src = 1 if src_sha else 0

        cur.execute(
            """
            INSERT INTO historical_revisions (
                game, release_version, release_order, map_name, bsp_filename,
                bsp_sha256, bsp_size, map_src_sha256, title, author,
                gametypes_json, pk3_origin, local_path, is_new_revision
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(game, release_version, map_name) DO UPDATE SET
                bsp_sha256=excluded.bsp_sha256,
                bsp_size=excluded.bsp_size,
                map_src_sha256=excluded.map_src_sha256,
                title=excluded.title,
                author=excluded.author,
                gametypes_json=excluded.gametypes_json,
                local_path=excluded.local_path,
                is_new_revision=excluded.is_new_revision
            """,
            (
                game, version, order, mname, pathlib.Path(bsp_entry).name,
                bsp_sha, bsp_size, src_sha, mi["title"] or mname, mi["author"],
                json.dumps(mi["gametypes"]), pk3_name, str(dest_bsp), is_new_rev,
            ),
        )

        # Upsert official map entry in `maps` (one canonical entry per game+map, plus separate revision entries if distinct SHA!)
        src_label = f"{game}_official" if game in ("xonotic", "nexuiz") else "rexdlc"
        slug = f"official:{game}:{mname}" if not is_new_rev else f"official:{game}:{mname}:v{version}"
        # Always maintain canonical official:<game>:<mname> as latest seen, and keep older revisions as distinct entries when SHA changed!
        canon_slug = f"official:{game}:{mname}"
        cur.execute(
            """
            INSERT INTO maps (
                slug, pk3_filename, map_name, all_map_names, title, author, description,
                primary_source, sources_json, size_bytes, sha256, local_path, downloaded,
                mapshot_url, gametypes_json, has_waypoints, has_map_source, has_screenshot,
                states_free_license, license_status, license_detail, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?,?,1,'official_gpl',?,?)
            ON CONFLICT(slug) DO UPDATE SET
                size_bytes=excluded.size_bytes,
                sha256=excluded.sha256,
                local_path=excluded.local_path,
                downloaded=1,
                title=CASE WHEN excluded.title != '' THEN excluded.title ELSE maps.title END,
                author=CASE WHEN excluded.author != '' THEN excluded.author ELSE maps.author END,
                description=CASE WHEN excluded.description != '' THEN excluded.description ELSE maps.description END,
                mapshot_url=CASE WHEN excluded.mapshot_url != '' THEN excluded.mapshot_url ELSE maps.mapshot_url END,
                gametypes_json=CASE WHEN excluded.gametypes_json != '[]' THEN excluded.gametypes_json ELSE maps.gametypes_json END,
                has_waypoints=MAX(maps.has_waypoints, excluded.has_waypoints),
                has_map_source=MAX(maps.has_map_source, excluded.has_map_source),
                has_screenshot=MAX(maps.has_screenshot, excluded.has_screenshot),
                license_status='official_gpl',
                updated_at=excluded.updated_at
            """,
            (
                canon_slug, f"{mname} ({game} {version})", mname, json.dumps([mname]),
                mi["title"] or mname, mi["author"], mi["description"],
                src_label, json.dumps([src_label]), bsp_size, bsp_sha, str(dest_bsp),
                local_shot_rel, json.dumps(mi["gametypes"]), has_wp, has_src, 1 if local_shot_rel else 0,
                f"Official {game.title()} release ({version}) — GPLv2+/GPLv3+", now_iso,
            ),
        )
        added += 1

    return added


def _ingest_release_zip(zip_path: pathlib.Path, game: str, version: str, order: int, archive_root: pathlib.Path, seen_hashes: dict[str, set[str]], conn) -> int:
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    out_dir = archive_root / "historical" / game / version
    shots_dir = archive_root / "mapshots"
    total = 0

    with zipfile.ZipFile(zip_path) as outer:
        # Look for nested data/*.pk3 (especially maps pk3s)
        pk3_entries = [n for n in outer.namelist() if n.lower().endswith(".pk3") and ("map" in n.lower() or "data" in n.lower())]
        # Prioritize maps pk3s first
        pk3_entries.sort(key=lambda x: (0 if "map" in x.lower() else 1, x.lower()))
        for entry in pk3_entries:
            # Skip huge music/sound/texture-only pk3s to save time
            low = entry.lower()
            if any(skip in low for skip in ("music", "sound", "font", "texture", "model", "gfx", "demos")):
                if "map" not in low:
                    continue
            try:
                raw_pk3 = outer.read(entry)
                with zipfile.ZipFile(io.BytesIO(raw_pk3)) as inner:
                    total += _extract_maps_from_pk3_bytes(
                        inner, pathlib.Path(entry).name, game, version, order,
                        out_dir, shots_dir, seen_hashes, conn, now_iso,
                    )
            except Exception as e:
                print(f"  Warning reading {entry} in {zip_path.name}: {e}", flush=True)

        # Also check if outer zip directly contains maps/*.bsp
        if any(re.match(r".*maps/[^/]+\.bsp$", n, re.I) for n in outer.namelist()):
            total += _extract_maps_from_pk3_bytes(
                outer, zip_path.name, game, version, order,
                out_dir, shots_dir, seen_hashes, conn, now_iso,
            )

    conn.commit()
    return total


def ingest_local_rexuiz(cfg: dict[str, Any], conn) -> int:
    """Ingest Rexuiz base maps & DLC packs from local install + GitHub rexdlc."""
    archive_root = get_archive_root(cfg)
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    seen_hashes: dict[str, set[str]] = {}
    out_dir = archive_root / "historical" / "rexuiz" / "base"
    shots_dir = archive_root / "mapshots"
    rex_cfg = cfg.get("rexuiz_local_data_dir") or ""
    rex_dir = pathlib.Path(rex_cfg) if rex_cfg else (pathlib.Path.home() / "Downloads" / "Rexuiz" / "data")
    total = 0

    if rex_dir.exists():
        for pk3 in sorted(rex_dir.rglob("*.pk3")):
            try:
                with zipfile.ZipFile(pk3) as zf:
                    n = _extract_maps_from_pk3_bytes(
                        zf, pk3.name, "rexuiz", "2.5-base", 10,
                        out_dir, shots_dir, seen_hashes, conn, now_iso,
                    )
                    if n:
                        print(f"  Rexuiz local {pk3.name}: {n} maps", flush=True)
                        # Copy pk3 to <archive_root>/rexdlc/
                        dest = archive_root / "rexdlc" / pk3.name
                        if not dest.exists():
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            dest.write_bytes(pk3.read_bytes())
                        total += n
            except Exception:
                pass
    conn.commit()
    return total


def run_history(games: list[str], keep_release_zips: bool = True) -> None:
    cfg = load_config()
    conn = init_db(cfg)
    archive_root = get_archive_root(cfg)

    if "rexuiz" in games:
        print("=== Ingesting Rexuiz local base & DLC maps ===", flush=True)
        n = ingest_local_rexuiz(cfg, conn)
        print(f"Indexed {n} Rexuiz base/DLC maps.", flush=True)

    if "xonotic" in games:
        print("=== Archiving Xonotic official releases (0.1.0preview -> 0.8.6) ===", flush=True)
        seen_xon: dict[str, set[str]] = {}
        rel_dir = archive_root / "releases_xonotic"
        for ver, order, url in XONOTIC_RELEASES:
            fname = url.rsplit("/", 1)[-1]
            dest = rel_dir / fname
            try:
                _download_file(url, dest)
                n = _ingest_release_zip(dest, "xonotic", ver, order, archive_root, seen_xon, conn)
                print(f"  Xonotic {ver}: indexed {n} maps", flush=True)
                if not keep_release_zips:
                    dest.unlink(missing_ok=True)
            except Exception as e:
                print(f"  Xonotic {ver} FAILED: {e}", flush=True)

    if "nexuiz" in games:
        print("=== Archiving Nexuiz official releases (1.1 -> 2.5.2) ===", flush=True)
        seen_nex: dict[str, set[str]] = {}
        rel_dir = archive_root / "releases_nexuiz"
        for ver, order, url in NEXUIZ_RELEASES:
            fname = url.rstrip("/").split("/")[-2]  # .../nexuiz-252.zip/download -> nexuiz-252.zip
            dest = rel_dir / fname
            try:
                _download_file(url, dest)
                n = _ingest_release_zip(dest, "nexuiz", ver, order, archive_root, seen_nex, conn)
                print(f"  Nexuiz {ver}: indexed {n} maps", flush=True)
                if not keep_release_zips:
                    dest.unlink(missing_ok=True)
            except Exception as e:
                print(f"  Nexuiz {ver} FAILED: {e}", flush=True)

    set_meta(conn, "last_history_ingest_at", datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"))
    conn.commit()
    conn.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", default="rexuiz,nexuiz,xonotic", help="Comma-separated: rexuiz,nexuiz,xonotic")
    ap.add_argument("--drop-zips", action="store_true", help="Delete full release zips after extracting maps")
    args = ap.parse_args()
    run_history([g.strip().lower() for g in args.games.split(",") if g.strip()], keep_release_zips=not args.drop_zips)
