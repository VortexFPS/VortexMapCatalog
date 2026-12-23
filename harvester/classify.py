"""Recompute server popularity, Vortex Arena compatibility, and tags for every map in catalog.db."""
from __future__ import annotations

import datetime
import json
import re
from typing import Any

from .db import init_db, load_config, set_meta

# Patterns indicating a port or remake of proprietary commercial game geometry/layouts
# (Q3A, QL, UT99/UT2k4, HL, CS, Doom, Quake 1/2, Duke3D, Warsow)
PROPRIETARY_PORT_RE = re.compile(
    r"(?:^|[_\-.])("
    r"q3|q3a|(?:q3dm|q3tourney|q3ctf|q2dm|q2rdm|q1dm)\d+(?:ish|like|remix|redux)?|pro-?q3|ql|q2|q1|quake[123]|"
    r"ut|ut99|ut2k4|ut2004|dm-morpheus|ctf-face|facingworlds|"
    r"cs_|de_dust|de_aztec|de_inferno|fy_|awp_|gg_|hl_|crossfire|boot_camp|"
    r"duke|doom|e\dm\d|wolf|et_|warsow|cpm\d+|osp|ztn\d|hub3aero"
    r")(?:$|[_\-.])",
    re.I,
)

# Well-known commercial FPS map layout names commonly remade from scratch in Xonotic/Nexuiz
COMMERCIAL_LAYOUT_REMAKE_RE = re.compile(
    r"(?:^|[_\-.])("
    r"(?:rankin|liandri|deck16|deck17|morpheus|codex|hyperblast|cursein|antimony|"
    r"aerowalk|bloodrun|bloodyrun|bloodcovenant|campgrounds|hektik|sinister|"
    r"furiousheights|toxicity|phrantic|overkill|cure|xowoken|awoken|"
    r"thehighestground|longestyard|q3dm\d+|q3tourney\d+|dm17|ztn3tourney1)(?:ish|like|remix|redux)?|"
    r"t4|dm6|dm4|dm2|dm3"
    r")(?:$|[_\-.])",
    re.I,
)

# Authors/credits explicitly indicating commercial-game originals or non-clean-room ports
PROPRIETARY_AUTHOR_RE = re.compile(
    r"\b(id\s*software|epic\s*games|cliff\s*bleszinski|digital\s*extremes|valve|raven\s*software|bethesda|saber\s*interactive|john\s*romero|american\s*mcgee|tim\s*willits)\b",
    re.I,
)

# Official Nexuiz & Xonotic stock maps (GPLv2+ / GPLv3+)
OFFICIAL_GPL_SOURCES = {"xonotic_official", "nexuiz_official", "rexdlc"}


def run_classify() -> dict[str, Any]:
    cfg = load_config()
    conn = init_db(cfg)
    threshold = int(cfg.get("popular_server_threshold", 4))

    # 1. Aggregate server_maps by map_name
    srv_agg: dict[str, dict[str, Any]] = {}
    for row in conn.execute(
        """
        SELECT map_name,
               COUNT(DISTINCT server_address) AS total_srvs,
               COUNT(DISTINCT CASE WHEN game='xonotic' THEN server_address END) AS xon_srvs,
               COUNT(DISTINCT CASE WHEN game='rexuiz' THEN server_address END) AS rex_srvs,
               SUM(games_played) AS total_games
        FROM server_maps
        GROUP BY map_name
        """
    ):
        m = row["map_name"].lower()
        srv_agg[m] = {
            "total": int(row["total_srvs"] or 0),
            "xon": int(row["xon_srvs"] or 0),
            "rex": int(row["rex_srvs"] or 0),
            "games": int(row["total_games"] or 0),
        }

    # 2. Aggregate historical_revisions by map_name
    hist_by_map: dict[str, list[dict[str, Any]]] = {}
    for row in conn.execute(
        """
        SELECT game, release_version, map_name, bsp_sha256, bsp_size, is_new_revision
        FROM historical_revisions
        ORDER BY game, release_order, release_version
        """
    ):
        m = row["map_name"].lower()
        hist_by_map.setdefault(m, []).append({
            "game": row["game"],
            "version": row["release_version"],
            "sha256": row["bsp_sha256"][:12] if row["bsp_sha256"] else "",
            "size": row["bsp_size"],
            "new_rev": bool(row["is_new_revision"]),
        })

    # 3. Walk every map row and compute server counts, compatibility, and tags
    stats = {
        "total_maps": 0,
        "popular_maps": 0,
        "vortex_compatible": 0,
        "official_gpl": 0,
        "free_licensed": 0,
        "proprietary_port": 0,
        "with_servers": 0,
    }

    rows = conn.execute("SELECT * FROM maps").fetchall()
    cur = conn.cursor()
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")

    for r in rows:
        stats["total_maps"] += 1
        mname = (r["map_name"] or "").lower()
        pk3 = (r["pk3_filename"] or "").lower()
        try:
            all_names = [x.lower() for x in json.loads(r["all_map_names"] or "[]")]
        except Exception:
            all_names = []
        if mname and mname not in all_names:
            all_names.insert(0, mname)

        try:
            sources = set(json.loads(r["sources_json"] or "[]"))
        except Exception:
            sources = set()
        if r["primary_source"]:
            sources.add(r["primary_source"])

        try:
            gametypes = json.loads(r["gametypes_json"] or "[]")
        except Exception:
            gametypes = []

        # Combine server counts across all BSPs in this pack
        best_total = 0
        best_xon = 0
        best_rex = 0
        for n in all_names:
            a = srv_agg.get(n)
            if a:
                best_total = max(best_total, a["total"])
                best_xon = max(best_xon, a["xon"])
                best_rex = max(best_rex, a["rex"])
        if best_xon > 0:
            sources.add("xonotic_server")
        if best_rex > 0:
            sources.add("rexuiz_server")

        # Historical revisions
        h_revs: list[dict[str, Any]] = []
        for n in all_names:
            if n in hist_by_map:
                h_revs.extend(hist_by_map[n])
                for hv in hist_by_map[n]:
                    if hv["game"] == "xonotic":
                        sources.add("xonotic_official")
                    elif hv["game"] == "nexuiz":
                        sources.add("nexuiz_official")
                    elif hv["game"] == "rexuiz":
                        sources.add("rexdlc")

        is_popular = 1 if best_total >= threshold else 0
        if best_total > 0:
            stats["with_servers"] += 1
        if is_popular:
            stats["popular_maps"] += 1

        # License & Vortex Arena inclusion compatibility assessment
        author_str = r["author"] or ""
        title_str = r["title"] or ""
        is_official_xon_nex = bool(sources & {"xonotic_official", "nexuiz_official"}) or r["primary_source"] in ("xonotic_official", "nexuiz_official")
        is_rexdlc = "rexdlc" in sources or r["primary_source"] == "rexdlc"
        is_official = is_official_xon_nex or is_rexdlc
        has_prop_author = bool(PROPRIETARY_AUTHOR_RE.search(author_str))
        is_prop_name = bool(PROPRIETARY_PORT_RE.search(mname) or PROPRIETARY_PORT_RE.search(pk3))
        is_layout_remake = bool(COMMERCIAL_LAYOUT_REMAKE_RE.search(mname) or COMMERCIAL_LAYOUT_REMAKE_RE.search(pk3)) and not is_official_xon_nex
        # Rexuiz base packs include some Q1/Q2/Q3 ports (e.g. q1dm4_rex_v2 crediting id Software):
        # never let rexdlc override explicit proprietary author or port tags!
        is_prop_port = (has_prop_author or (is_prop_name and not is_official_xon_nex))
        has_free_lic = bool(r["states_free_license"]) or r["license_status"] in ("official_gpl", "free_gpl_compatible")
        has_source = bool(r["has_map_source"])
        existing_lic = r["license_status"] or "unknown"

        reasons: list[str] = []
        score = 0

        if is_prop_port:
            license_status = "proprietary_port"
            if has_prop_author:
                reasons.append("proprietary_author_credited")
            if is_prop_name:
                reasons.append("likely_proprietary_game_port")
            stats["proprietary_port"] += 1
        elif is_official:
            license_status = "official_gpl"
            reasons.append("official_gpl_lineage")
            score += 65
            stats["official_gpl"] += 1
        elif existing_lic == "free_gpl_compatible" or has_free_lic:
            license_status = "free_gpl_compatible"
            reasons.append("states_free_license")
            score += 55
            stats["free_licensed"] += 1
        elif existing_lic == "free_other":
            license_status = "free_other"
            reasons.append("non_gpl_free_license_needs_review")
            score += 25
        else:
            license_status = "unknown"
            reasons.append("no_stated_license")

        if is_layout_remake:
            reasons.append("commercial_layout_remake_ip_review")
            score = max(0, score - 20)

        if has_source:
            reasons.append("map_source_included")
            score += 20
        else:
            reasons.append("no_map_source_in_pk3")

        if r["has_waypoints"]:
            reasons.append("has_bot_waypoints")
            score += 5
        if r["has_minimap"]:
            reasons.append("has_minimap")
            score += 5
        if r["spawn_count"] and r["spawn_count"] >= 2:
            score += 5

        # Is it clean-room auto-compatible for inclusion in Vortex Arena (GPLv3+)?
        # Requires official GPL or free GPL-compatible license, NOT a proprietary port, and NOT a commercial layout remake needing IP review.
        vortex_compatible = 1 if (
            not is_prop_port
            and not is_layout_remake
            and license_status in ("official_gpl", "free_gpl_compatible")
        ) else 0
        if vortex_compatible:
            stats["vortex_compatible"] += 1

        # Build rich tag set for complex filtering
        tags: set[str] = set()
        if is_popular:
            tags.add("popular")
        if vortex_compatible:
            tags.add("vortex-compatible")
        if is_layout_remake:
            tags.add("layout-remake")
            tags.add("ip-review")
            if has_source and license_status in ("official_gpl", "free_gpl_compatible"):
                tags.add("clean-room-remake-candidate")
        if license_status == "official_gpl":
            tags.add("official-gpl")
            tags.add("gpl-compatible")
        elif license_status == "free_gpl_compatible":
            tags.add("free-license")
            tags.add("gpl-compatible")
        elif license_status == "proprietary_port":
            tags.add("proprietary-port")
            tags.add("ip-review")
        else:
            tags.add("unlicensed")

        if has_source:
            tags.add("has-source")
        else:
            tags.add("no-source")
        if r["has_waypoints"]:
            tags.add("has-waypoints")
        if r["has_minimap"]:
            tags.add("has-minimap")
        if r["has_screenshot"]:
            tags.add("has-screenshot")
        if r["downloaded"]:
            tags.add("downloaded-local")

        # Source tags
        for s in sources:
            tags.add(s.replace("_", "-"))

        if h_revs:
            tags.add("historical-official")
            unique_revs = {hv["sha256"] for hv in h_revs if hv["sha256"]}
            if len(unique_revs) > 1:
                tags.add("multi-revision")

        # Category / style heuristic tags
        if any(g in ("cts", "rc") for g in gametypes) or "defrag" in pk3 or "race" in pk3:
            tags.add("race-defrag")
        if "duel" in gametypes or "duel" in pk3 or "tourney" in pk3:
            tags.add("duel")
        if "ctf" in gametypes:
            tags.add("ctf")
        if r["xonstat_games"] >= 100:
            tags.add("xonstat-active")
        if best_total >= 1:
            tags.add("on-live-server")
        if best_rex >= 1:
            tags.add("on-rexuiz-server")

        cur.execute(
            """
            UPDATE maps SET
                sources_json=?,
                server_count=?,
                xonotic_server_count=?,
                rexuiz_server_count=?,
                is_popular=?,
                license_status=?,
                vortex_compatible=?,
                vortex_compat_score=?,
                vortex_compat_reasons=?,
                tags_json=?,
                historical_versions_json=?,
                updated_at=?
            WHERE id=?
            """,
            (
                json.dumps(sorted(sources)),
                best_total,
                best_xon,
                best_rex,
                is_popular,
                license_status,
                vortex_compatible,
                min(100, score),
                json.dumps(reasons),
                json.dumps(sorted(tags)),
                json.dumps(h_revs),
                now_iso,
                r["id"],
            ),
        )

        # Boost download priority for popular & vortex-compatible maps so they land on S:\ first!
        if is_popular or vortex_compatible or best_total > 0:
            new_prio = 5 if (is_popular and vortex_compatible) else (10 if is_popular else (15 if best_total > 0 else 25))
            cur.execute(
                "UPDATE download_queue SET priority=MIN(priority, ?) WHERE map_slug=? AND status='pending'",
                (new_prio, r["slug"]),
            )

    set_meta(conn, "last_classified_at", now_iso)
    set_meta(conn, "catalog_stats", stats)
    conn.commit()
    conn.close()
    print(f"Classified {stats['total_maps']} maps: {stats['popular_maps']} popular (>= {threshold} servers), "
          f"{stats['vortex_compatible']} Vortex-compatible, {stats['with_servers']} seen on servers.", flush=True)
    return stats


if __name__ == "__main__":
    run_classify()
