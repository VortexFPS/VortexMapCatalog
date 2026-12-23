"""Ingest all maps from dl.xonotic.fps.gratis (index.json + maps-index.json + maps-details.json)."""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import sys
import urllib.parse
import urllib.request
from typing import Any

from .db import get_archive_root, init_db, load_config, set_meta

HDRS = {"User-Agent": "VortexMapCatalog/1.0 (https://github.com/VortexFPS)"}

GAMETYPE_MAP = {
    "dm": "dm", "tdm": "tdm", "ctf": "ctf", "ca": "ca", "ft": "ft", "kh": "kh",
    "lms": "lms", "ka": "ka", "dom": "dom", "cts": "cts", "rc": "rc", "race": "rc",
    "nb": "nb", "ons": "ons", "as": "as", "inv": "inv", "duel": "duel", "arena": "arena",
    "mayhem": "mayhem", "tmayhem": "tmayhem", "survival": "survival",
}


def _fetch_cached(url: str, cache_file: pathlib.Path, max_age_hours: float = 12.0) -> bytes:
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    if cache_file.exists():
        age_h = (datetime.datetime.now().timestamp() - cache_file.stat().st_mtime) / 3600.0
        if age_h < max_age_hours and cache_file.stat().st_size > 1000:
            return cache_file.read_bytes()
    print(f"Fetching {url} ...", flush=True)
    req = urllib.request.Request(url, headers=HDRS)
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
    tmp = cache_file.with_suffix(cache_file.suffix + ".tmp")
    tmp.write_bytes(raw)
    tmp.replace(cache_file)
    return raw


def _fmt_date_int(d: int | str) -> str:
    s = str(d or "").strip()
    if len(s) >= 8 and s[:8].isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return ""


def _shot_url(about: list[Any], shots_base: str, screens_base: str) -> tuple[str, list[str]]:
    if not about or len(about) < 5:
        return "", []
    map_name = str(about[0] or "")
    shot_flag = about[4]
    screen_count = int(about[8]) if len(about) > 8 and about[8] else 0
    best_frame = int(about[9]) if len(about) > 9 and about[9] else 0

    primary = ""
    if isinstance(shot_flag, str) and shot_flag.startswith("http"):
        primary = shot_flag
    elif shot_flag == 1 and shots_base:
        primary = shots_base + "maps/" + urllib.parse.quote(map_name + ".jpg")
    elif shot_flag == 2 and screens_base:
        primary = screens_base + urllib.parse.quote(f"{map_name}-{best_frame:06d}.jpg")
    elif isinstance(shot_flag, str) and shot_flag and shots_base:
        primary = shots_base + "/".join(urllib.parse.quote(seg) for seg in shot_flag.split("/"))

    frames: list[str] = []
    if primary:
        frames.append(primary)
    if screens_base and screen_count > 0:
        for i in range(min(screen_count, 12)):
            u = screens_base + urllib.parse.quote(f"{map_name}-{i:06d}.jpg")
            if u != primary:
                frames.append(u)
    return primary, frames


def run_ingest() -> None:
    cfg = load_config()
    conn = init_db(cfg)
    archive_root = get_archive_root(cfg)
    cache_dir = pathlib.Path(__file__).resolve().parent.parent / "data" / "raw"

    fg = cfg["fps_gratis"]
    idx_raw = _fetch_cached(fg["index_json_url"], cache_dir / "fps_gratis_index.json")
    maps_raw = _fetch_cached(fg["maps_index_url"], cache_dir / "fps_gratis_maps_index.json")
    try:
        details_raw = _fetch_cached(fg["maps_details_url"], cache_dir / "fps_gratis_maps_details.json")
        details = json.loads(details_raw.decode("utf-8"))
    except Exception as e:
        print(f"Warning: could not fetch maps-details.json: {e}", flush=True)
        details = {"entities": [], "packs": {}}

    idx = json.loads(idx_raw.decode("utf-8"))
    maps_idx = json.loads(maps_raw.decode("utf-8"))

    source_base = maps_idx.get("source") or fg["source_url"]
    shots_base = maps_idx.get("shots") or (source_base + "mapshots/")
    screens_base = maps_idx.get("screens") or (source_base + "screenshots/")
    has_list: list[str] = maps_idx.get("has") or []

    # Index rich map records by pack filename
    rich_by_pack: dict[str, list[Any]] = {}
    for entry in maps_idx.get("maps", []):
        if entry and isinstance(entry, list):
            rich_by_pack[entry[0]] = entry

    entity_names: list[str] = details.get("entities") or []
    detail_packs: dict[str, Any] = details.get("packs") or {}

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    fps_dir = archive_root / "fps_gratis"
    fps_dir.mkdir(parents=True, exist_ok=True)

    # Pre-scan existing files in <archive_root>/fps_gratis so we mark downloaded=1 accurately
    existing_files: dict[str, int] = {}
    try:
        for de in os.scandir(fps_dir):
            if de.is_file():
                existing_files[de.name.lower()] = de.stat().st_size
    except OSError:
        pass

    count_maps = 0
    count_queued = 0
    seen_slugs: set[str] = set()

    # Merge every .pk3 in index.json + any extra pack in maps-index.json
    all_pack_rows: list[tuple[str, int, str]] = []
    seen_packs: set[str] = set()
    for row in idx.get("files", []):
        fname, sz, dt = row[0], int(row[1] or 0), str(row[2] or "")
        if not fname.lower().endswith(".pk3"):
            continue
        seen_packs.add(fname)
        all_pack_rows.append((fname, sz, _fmt_date_int(dt)))

    for fname, entry in rich_by_pack.items():
        if fname not in seen_packs and fname.lower().endswith(".pk3"):
            all_pack_rows.append((fname, int(entry[1] or 0), _fmt_date_int(entry[2] if len(entry) > 2 else "")))

    cur = conn.cursor()
    for fname, size_bytes, mod_date in all_pack_rows:
        slug = f"pk3:{fname.lower()}"
        if slug in seen_slugs:
            continue
        seen_slugs.add(slug)

        rich = rich_by_pack.get(fname)
        abouts = rich[3] if (rich and len(rich) > 3 and isinstance(rich[3], list)) else []

        all_map_names: list[str] = []
        gametypes: set[str] = set()
        weapons: set[str] = set()
        has_waypoints = 0
        has_minimap = 0
        has_strength = 0
        has_shield = 0
        has_map_source = 0
        states_free_license = 0
        primary_shot = ""
        all_shots: list[str] = []

        for ab in abouts:
            if not isinstance(ab, list) or not ab:
                continue
            mname = str(ab[0] or "").strip().lower()
            if mname and mname not in all_map_names:
                all_map_names.append(mname)
            for gt in str(ab[3] if len(ab) > 3 else "").split():
                gt_l = gt.strip().lower()
                if gt_l in GAMETYPE_MAP:
                    gametypes.add(GAMETYPE_MAP[gt_l])
            xflags = int(ab[6]) if len(ab) > 6 and ab[6] else 0
            if xflags & 1:
                has_waypoints = 1
            if xflags & 2:
                states_free_license = 1
            if xflags & 4:
                has_minimap = 1
            if xflags & 8:
                has_map_source = 1

            wbits = int(ab[7]) if len(ab) > 7 and ab[7] else 0
            for i, key in enumerate(has_list):
                if wbits & (1 << i):
                    if key.startswith("weapon_"):
                        weapons.add(key)
                    elif key == "item_strength":
                        has_strength = 1
                    elif key == "item_invincible":
                        has_shield = 1

            p_shot, frames = _shot_url(ab, shots_base, screens_base)
            if p_shot and not primary_shot:
                primary_shot = p_shot
            for fr in frames:
                if fr not in all_shots and len(all_shots) < 12:
                    all_shots.append(fr)

        first_ab = abouts[0] if abouts else []
        primary_map = all_map_names[0] if all_map_names else fname[:-4].lower()
        title = str(first_ab[1]).strip() if len(first_ab) > 1 and first_ab[1] else primary_map
        author = str(first_ab[2]).strip() if len(first_ab) > 2 and first_ab[2] else ""
        desc = str(first_ab[5]).strip() if len(first_ab) > 5 and first_ab[5] else ""

        # Parse maps-details.json entry: [sha1, [[entity_idx, count, ...], ...]]
        sha1 = ""
        entities_agg: dict[str, int] = {}
        spawn_count = 0
        team_spawns: set[str] = set()
        flag_count = 0
        dpack = detail_packs.get(fname)
        if isinstance(dpack, list) and dpack:
            sha1 = str(dpack[0] or "")
            if len(dpack) > 1 and isinstance(dpack[1], list) and dpack[1]:
                flat = dpack[1][0] if isinstance(dpack[1][0], list) else []
                for i in range(0, len(flat) - 1, 2):
                    eidx = flat[i]
                    ecnt = flat[i + 1]
                    if isinstance(eidx, int) and 0 <= eidx < len(entity_names):
                        ename = entity_names[eidx]
                        entities_agg[ename] = entities_agg.get(ename, 0) + int(ecnt)
                for ename, ecnt in entities_agg.items():
                    if ename.startswith("info_player_"):
                        spawn_count += ecnt
                        if ename.startswith("info_player_team"):
                            team_spawns.add(ename)
                    if ename.startswith("item_flag_"):
                        flag_count += ecnt
                    if ename == "item_strength":
                        has_strength = 1
                    if ename == "item_invincible":
                        has_shield = 1

        dl_url = source_base + urllib.parse.quote(fname)
        dest_path = str(fps_dir / fname)
        is_dl = 1 if (fname.lower() in existing_files and (size_bytes == 0 or existing_files[fname.lower()] == size_bytes)) else 0

        cur.execute(
            """
            INSERT INTO maps (
                slug, pk3_filename, map_name, all_map_names, title, author, description,
                primary_source, sources_json, size_bytes, sha1, modified_date,
                download_url, local_path, downloaded,
                mapshot_url, screenshot_urls, gametypes_json, weapons_json, entities_json,
                spawn_count, team_count, flag_count,
                has_waypoints, has_minimap, has_strength, has_shield, has_map_source,
                has_screenshot, states_free_license, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(slug) DO UPDATE SET
                size_bytes=excluded.size_bytes,
                sha1=CASE WHEN excluded.sha1 != '' THEN excluded.sha1 ELSE maps.sha1 END,
                modified_date=CASE WHEN excluded.modified_date != '' THEN excluded.modified_date ELSE maps.modified_date END,
                title=CASE WHEN excluded.title != '' THEN excluded.title ELSE maps.title END,
                author=CASE WHEN excluded.author != '' THEN excluded.author ELSE maps.author END,
                description=CASE WHEN excluded.description != '' THEN excluded.description ELSE maps.description END,
                all_map_names=excluded.all_map_names,
                download_url=excluded.download_url,
                local_path=excluded.local_path,
                downloaded=MAX(maps.downloaded, excluded.downloaded),
                mapshot_url=CASE WHEN excluded.mapshot_url != '' THEN excluded.mapshot_url ELSE maps.mapshot_url END,
                screenshot_urls=excluded.screenshot_urls,
                gametypes_json=excluded.gametypes_json,
                weapons_json=excluded.weapons_json,
                entities_json=excluded.entities_json,
                spawn_count=excluded.spawn_count,
                team_count=excluded.team_count,
                flag_count=excluded.flag_count,
                has_waypoints=MAX(maps.has_waypoints, excluded.has_waypoints),
                has_minimap=MAX(maps.has_minimap, excluded.has_minimap),
                has_strength=MAX(maps.has_strength, excluded.has_strength),
                has_shield=MAX(maps.has_shield, excluded.has_shield),
                has_map_source=MAX(maps.has_map_source, excluded.has_map_source),
                has_screenshot=MAX(maps.has_screenshot, excluded.has_screenshot),
                states_free_license=MAX(maps.states_free_license, excluded.states_free_license),
                updated_at=excluded.updated_at
            """,
            (
                slug, fname, primary_map, json.dumps(all_map_names), title, author, desc,
                "fps_gratis", json.dumps(["fps_gratis"]), size_bytes, sha1, mod_date,
                dl_url, dest_path, is_dl,
                primary_shot, json.dumps(all_shots), json.dumps(sorted(gametypes)),
                json.dumps(sorted(weapons)), json.dumps(entities_agg),
                spawn_count, len(team_spawns), flag_count,
                has_waypoints, has_minimap, has_strength, has_shield, has_map_source,
                1 if primary_shot else 0, states_free_license, now_iso,
            ),
        )
        count_maps += 1

        # Queue download (prioritize licensed + popular later; default priority 100, free license + source priority 40)
        prio = 40 if (states_free_license and has_map_source) else (70 if states_free_license else 100)
        cur.execute(
            """
            INSERT INTO download_queue (url, dest_path, category, expected_size, map_slug, priority, status, updated_at)
            VALUES (?, ?, 'fps_gratis', ?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                expected_size=excluded.expected_size,
                status=CASE WHEN excluded.status='done' THEN 'done' ELSE download_queue.status END
            """,
            (dl_url, dest_path, size_bytes, slug, prio, "done" if is_dl else "pending", now_iso),
        )
        count_queued += 1

    set_meta(conn, "fps_gratis_updated", idx.get("updated", now_iso))
    set_meta(conn, "fps_gratis_count", count_maps)
    conn.commit()
    conn.close()
    print(f"Ingested {count_maps} packs from dl.xonotic.fps.gratis ({count_queued} queued for S:\\ archive).", flush=True)


if __name__ == "__main__":
    run_ingest()
