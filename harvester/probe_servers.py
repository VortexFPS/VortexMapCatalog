"""Query all live Xonotic & Rexuiz servers via UDP + DP7 `cmd lsmaps`, crawl FastDL mirrors, and enrich with XonStat."""
from __future__ import annotations

import concurrent.futures
import datetime
import json
import pathlib
import re
import urllib.parse
import urllib.request
from typing import Any

from .db import get_archive_root, init_db, load_config, set_meta
from .dp_probe import probe_server_dp7, query_info, query_masters, strip_dp_colors

HDRS = {"User-Agent": "VortexMapCatalog/1.0 (https://github.com/VortexFPS)"}
PK3_LINK_RE = re.compile(r'href=["\']([^"\'?#]+\.pk3)["\']', re.I)


def _discover_servers(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    discovered: dict[str, dict[str, Any]] = {}

    # 1. Xonotic masters
    xon_masters = [tuple(x) for x in cfg["xonotic_masters"]]
    xon_eps = query_masters(xon_masters, "Xonotic", 3, timeout=4.0)
    xon_infos = query_info(xon_eps, timeout=3.5)
    for (ip, port), info in xon_infos.items():
        if info.get("gamename", "").lower() != "xonotic":
            continue
        addr = f"{ip}:{port}"
        qc = info.get("qcstatus", "")
        gt = qc.split(":", 1)[0].lower() if ":" in qc else ""
        discovered[addr] = {
            "address": addr,
            "ip": ip,
            "port": port,
            "game": "xonotic",
            "hostname": info.get("hostname", ""),
            "clean_hostname": strip_dp_colors(info.get("hostname", "")),
            "modname": info.get("modname", ""),
            "current_map": (info.get("mapname", "") or "").strip().lower(),
            "clients": int(info.get("clients", 0) or 0),
            "maxclients": int(info.get("sv_maxclients", 0) or 0),
            "bots": int(info.get("bots", 0) or 0),
            "gameversion": info.get("gameversion", ""),
            "qcstatus": qc,
            "gametype": gt,
        }

    # 2. Rexuiz / Nexuiz masters
    rex_masters = [tuple(x) for x in cfg["rexuiz_masters"]]
    for gn in ("Rexuiz", "Nexuiz"):
        eps = query_masters(rex_masters, gn, 3, timeout=3.5)
        infos = query_info(eps, timeout=3.0)
        for (ip, port), info in infos.items():
            addr = f"{ip}:{port}"
            if addr in discovered:
                continue
            qc = info.get("qcstatus", "")
            gt = qc.split(":", 1)[0].lower() if ":" in qc else ""
            hn = info.get("hostname", "")
            discovered[addr] = {
                "address": addr,
                "ip": ip,
                "port": port,
                "game": "rexuiz",
                "hostname": hn,
                "clean_hostname": strip_dp_colors(hn),
                "modname": info.get("modname", ""),
                "current_map": (info.get("mapname", "") or "").strip().lower(),
                "clients": int(info.get("clients", 0) or 0),
                "maxclients": int(info.get("sv_maxclients", 0) or 0),
                "bots": int(info.get("bots", 0) or 0),
                "gameversion": info.get("gameversion", ""),
                "qcstatus": qc,
                "gametype": gt,
            }

    return list(discovered.values())


def _probe_one(srv: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    free = srv["maxclients"] - srv["clients"]
    if srv["maxclients"] > 0 and free < 2:
        return srv["address"], {"status": "full", "note": "skipped to avoid taking last slot", "curl_urls": [], "pak_urls": [], "maps": []}
    r = probe_server_dp7(srv["ip"], srv["port"], timeout=6.5)
    return srv["address"], r


def _crawl_fastdl(url: str) -> list[tuple[str, str]]:
    """Fetch a server FastDL directory listing and return [(filename, full_url), ...]."""
    out: list[tuple[str, str]] = []
    try:
        req = urllib.request.Request(url, headers=HDRS)
        with urllib.request.urlopen(req, timeout=12) as resp:
            ctype = resp.headers.get("Content-Type", "").lower()
            if "html" not in ctype and "text" not in ctype:
                return out
            html = resp.read(4 * 1024 * 1024).decode("utf-8", "ignore")
        seen: set[str] = set()
        for m in PK3_LINK_RE.finditer(html):
            href = m.group(1).strip()
            full = urllib.parse.urljoin(url, href)
            fname = urllib.parse.unquote(full.rsplit("/", 1)[-1]).strip()
            if not fname or "/" in fname or "\\" in fname or ".." in fname:
                continue
            low = fname.lower()
            if low.endswith(".pk3") and low not in seen:
                seen.add(low)
                out.append((fname, full))
    except Exception:
        pass
    return out


def _fetch_xonstat_topmaps(base_url: str, max_pages: int = 12) -> list[dict[str, Any]]:
    """Fetch XonStat top maps (JSON) for match play counts."""
    results: list[dict[str, Any]] = []
    for page in range(1, max_pages + 1):
        url = f"{base_url.rstrip('/')}/maps?page={page}"
        try:
            req = urllib.request.Request(url, headers={**HDRS, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8", "ignore")
            data = json.loads(raw)
            rows = data if isinstance(data, list) else (data.get("maps") or data.get("data") or [])
            if not rows:
                break
            results.extend(rows)
        except Exception:
            break
    # Also try /topmaps
    try:
        req = urllib.request.Request(f"{base_url.rstrip('/')}/topmaps", headers={**HDRS, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        rows = data if isinstance(data, list) else (data.get("maps") or data.get("data") or [])
        results.extend(rows)
    except Exception:
        pass
    return results


def run_probe(workers: int = 24) -> None:
    cfg = load_config()
    conn = init_db(cfg)
    archive_root = get_archive_root(cfg)
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")

    print("Querying Xonotic and Rexuiz master servers...", flush=True)
    servers = _discover_servers(cfg)
    xon_n = sum(1 for s in servers if s["game"] == "xonotic")
    rex_n = sum(1 for s in servers if s["game"] == "rexuiz")
    print(f"Found {len(servers)} live servers ({xon_n} Xonotic, {rex_n} Rexuiz). Running DP7 lsmaps probe...", flush=True)

    probe_results: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_probe_one, s) for s in servers]
        done = 0
        for fut in concurrent.futures.as_completed(futs):
            addr, res = fut.result()
            probe_results[addr] = res
            done += 1
            if done % 40 == 0 or done == len(servers):
                ok_n = sum(1 for r in probe_results.values() if r.get("status") == "ok")
                with_maps = sum(1 for r in probe_results.values() if r.get("maps"))
                print(f"  Probed {done}/{len(servers)} (connected={ok_n}, got_lsmaps={with_maps})", flush=True)

    cur = conn.cursor()
    # Build lookup of existing pk3s in catalog so we avoid duplicating fps.gratis downloads
    known_pk3s = {row["pk3_filename"].lower(): row["slug"] for row in conn.execute("SELECT slug, pk3_filename FROM maps WHERE pk3_filename != ''")}
    known_mapnames = {row["map_name"].lower() for row in conn.execute("SELECT DISTINCT map_name FROM maps WHERE map_name != ''")}

    fastdl_urls_by_game: dict[str, str] = {}  # url -> game
    pak_urls_by_game: dict[str, tuple[str, str]] = {}  # pk3_lower -> (full_url, game)

    total_server_map_rows = 0
    for s in servers:
        addr = s["address"]
        pr = probe_results.get(addr, {})
        curl_list = pr.get("curl_urls") or []
        primary_curl = curl_list[0] if curl_list else ""
        maps_list = pr.get("maps") or []

        for cu in curl_list:
            low_cu = cu.lower()
            if "fps.gratis" not in low_cu and "xonotic.org/contentdownload" not in low_cu:
                fastdl_urls_by_game[cu] = s["game"]
        for pu in pr.get("pak_urls") or []:
            fname = urllib.parse.unquote(pu.rsplit("/", 1)[-1]).strip()
            if fname.lower().endswith(".pk3"):
                pak_urls_by_game[fname.lower()] = (pu, s["game"])

        cur.execute(
            """
            INSERT INTO servers (
                address, game, hostname, clean_hostname, modname, current_map,
                clients, maxclients, bots, gameversion, qcstatus, gametype,
                curl_url, probe_status, probe_note, lsmaps_count, last_seen
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(address) DO UPDATE SET
                game=excluded.game,
                hostname=excluded.hostname,
                clean_hostname=excluded.clean_hostname,
                modname=excluded.modname,
                current_map=excluded.current_map,
                clients=excluded.clients,
                maxclients=excluded.maxclients,
                bots=excluded.bots,
                gameversion=excluded.gameversion,
                qcstatus=excluded.qcstatus,
                gametype=excluded.gametype,
                curl_url=CASE WHEN excluded.curl_url != '' THEN excluded.curl_url ELSE servers.curl_url END,
                probe_status=excluded.probe_status,
                probe_note=excluded.probe_note,
                lsmaps_count=MAX(servers.lsmaps_count, excluded.lsmaps_count),
                last_seen=excluded.last_seen
            """,
            (
                addr, s["game"], s["hostname"], s["clean_hostname"], s["modname"], s["current_map"],
                s["clients"], s["maxclients"], s["bots"], s["gameversion"], s["qcstatus"], s["gametype"],
                primary_curl, pr.get("status", "udp_only"), pr.get("note", ""), len(maps_list), now_iso,
            ),
        )

        # Record current_map
        if s["current_map"]:
            cur.execute(
                """
                INSERT INTO server_maps (server_address, map_name, game, discovery_method, last_seen)
                VALUES (?, ?, ?, 'current_map', ?)
                ON CONFLICT(server_address, map_name) DO UPDATE SET last_seen=excluded.last_seen
                """,
                (addr, s["current_map"], s["game"], now_iso),
            )
            total_server_map_rows += 1

        # Record every map returned by `cmd lsmaps`
        for mname in maps_list:
            cur.execute(
                """
                INSERT INTO server_maps (server_address, map_name, game, discovery_method, last_seen)
                VALUES (?, ?, ?, 'lsmaps', ?)
                ON CONFLICT(server_address, map_name) DO UPDATE SET
                    discovery_method='lsmaps', last_seen=excluded.last_seen
                """,
                (addr, mname, s["game"], now_iso),
            )
            total_server_map_rows += 1

            # If this map isn't in `maps` table at all yet, create a placeholder record so it appears in the catalog!
            if mname not in known_mapnames:
                slug = f"srvmap:{s['game']}:{mname}"
                src_tag = "xonotic_server" if s["game"] == "xonotic" else "rexuiz_server"
                cur.execute(
                    """
                    INSERT OR IGNORE INTO maps (
                        slug, pk3_filename, map_name, all_map_names, title,
                        primary_source, sources_json, updated_at
                    ) VALUES (?, '', ?, ?, ?, ?, ?, ?)
                    """,
                    (slug, mname, json.dumps([mname]), mname, src_tag, json.dumps([src_tag]), now_iso),
                )
                known_mapnames.add(mname)

    conn.commit()
    print(f"Recorded {total_server_map_rows} server-map links. Crawling {len(fastdl_urls_by_game)} unique server FastDL URLs...", flush=True)

    # Crawl discovered FastDL directories for extra .pk3 map packs not in fps.gratis
    new_fastdl_pk3s = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        fut_map = {ex.submit(_crawl_fastdl, u): (u, g) for u, g in fastdl_urls_by_game.items()}
        for fut in concurrent.futures.as_completed(fut_map):
            base_url, game = fut_map[fut]
            for fname, full_url in fut.result():
                low = fname.lower()
                if low not in pak_urls_by_game:
                    pak_urls_by_game[low] = (full_url, game)

    for low_fname, (full_url, game) in pak_urls_by_game.items():
        if low_fname in known_pk3s:
            continue
        # Skip non-map csprogs/mod packs unless map-like? Keep all custom server pk3s except csprogs-*
        if low_fname.startswith("csprogs-"):
            continue
        fname = urllib.parse.unquote(full_url.rsplit("/", 1)[-1]).strip()
        sub = "servers_xonotic" if game == "xonotic" else "servers_rexuiz"
        src_tag = "xonotic_server" if game == "xonotic" else "rexuiz_server"
        dest_dir = archive_root / sub
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = str(dest_dir / fname)
        slug = f"pk3:{low_fname}"
        mname = low_fname[:-4]
        cur.execute(
            """
            INSERT OR IGNORE INTO maps (
                slug, pk3_filename, map_name, all_map_names, title,
                primary_source, sources_json, download_url, local_path, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (slug, fname, mname, json.dumps([mname]), mname, src_tag, json.dumps([src_tag]), full_url, dest_path, now_iso),
        )
        cur.execute(
            """
            INSERT OR IGNORE INTO download_queue (url, dest_path, category, expected_size, map_slug, priority, status, updated_at)
            VALUES (?, ?, ?, 0, ?, 15, 'pending', ?)
            """,
            (full_url, dest_path, sub, slug, now_iso),
        )
        known_pk3s[low_fname] = slug
        new_fastdl_pk3s += 1

    print(f"Discovered {new_fastdl_pk3s} additional .pk3 packs from live server FastDL mirrors.", flush=True)

    # Enrich with XonStat map match counts
    print("Querying XonStat API for map popularity stats...", flush=True)
    xs_maps = _fetch_xonstat_topmaps(cfg.get("xonstat_base_url", "https://stats.xonotic.org"), max_pages=10)
    xs_updated = 0
    for xm in xs_maps:
        if not isinstance(xm, dict):
            continue
        mname = str(xm.get("name") or xm.get("map_name") or "").strip().lower()
        games = int(xm.get("games") or xm.get("total_games") or xm.get("count") or 0)
        mid = int(xm.get("map_id") or xm.get("id") or 0)
        if mname and games > 0:
            cur.execute(
                "UPDATE maps SET xonstat_games=MAX(xonstat_games, ?), xonstat_map_id=CASE WHEN ?>0 THEN ? ELSE xonstat_map_id END WHERE map_name=?",
                (games, mid, mid, mname),
            )
            if cur.rowcount > 0:
                xs_updated += 1
    print(f"Updated XonStat play counts for {xs_updated} map records.", flush=True)

    set_meta(conn, "last_server_probe_at", now_iso)
    set_meta(conn, "live_servers_xonotic", xon_n)
    set_meta(conn, "live_servers_rexuiz", rex_n)
    conn.commit()
    conn.close()


if __name__ == "__main__":
    run_probe()
