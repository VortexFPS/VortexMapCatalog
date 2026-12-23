"""Deep .pk3 inspector: scans locally archived .pk3 files on S:\\ for licenses, .map sources, and BSP metadata."""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import re
import zipfile

from .db import connect, init_db, load_config

GPL_RE = re.compile(r"\b(gpl\s*v?[23]|gnu\s+general\s+public\s+license|cc0|public\s+domain|cc[\-\s]by(?:[\-\s]sa)?|mit\s+license|bsd\s+license|wtfpl)\b", re.I)
NONFREE_RE = re.compile(r"\b(all\s+rights\s+reserved|non-?commercial|cc[\-\s]by[\-\s]nc|no\s+derivatives|id\s+software|quake\s*(iii|3|live)|epic\s+games)\b", re.I)


def inspect_pk3_file(path: pathlib.Path) -> dict:
    info = {
        "has_map_source": 0,
        "has_waypoints": 0,
        "license_found": None,
        "license_detail": "",
        "bsps": [],
    }
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            for n in names:
                low = n.lower()
                if re.match(r"^maps/[^/]+\.bsp$", low):
                    info["bsps"].append(pathlib.Path(n).stem.lower())
                elif re.match(r"^maps/[^/]+\.map$", low) or low.endswith(".map"):
                    info["has_map_source"] = 1
                elif low.endswith(".waypoints"):
                    info["has_waypoints"] = 1
                elif any(k in low for k in ("license", "copying", "readme", ".txt", ".mapinfo")):
                    try:
                        raw = zf.read(n)[:32768].decode("utf-8", "ignore")
                    except Exception:
                        continue
                    m_gpl = GPL_RE.search(raw)
                    m_nf = NONFREE_RE.search(raw)
                    if m_gpl and not m_nf and info["license_found"] is None:
                        info["license_found"] = "free_gpl_compatible"
                        info["license_detail"] = f"{n}: {m_gpl.group(0)}"
                    elif m_nf and info["license_found"] is None:
                        info["license_found"] = "free_other"
                        info["license_detail"] = f"{n}: {m_nf.group(0)}"
    except Exception:
        pass
    return info


def run_inspect(limit: int = 0) -> None:
    cfg = load_config()
    conn = init_db(cfg)
    sql = "SELECT id, slug, local_path, license_status FROM maps WHERE downloaded=1 AND local_path != ''"
    if limit > 0:
        sql += f" LIMIT {int(limit)}"
    rows = conn.execute(sql).fetchall()
    updated = 0
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    cur = conn.cursor()
    for i, r in enumerate(rows, 1):
        p = pathlib.Path(r["local_path"])
        if not p.exists() or p.suffix.lower() != ".pk3":
            continue
        res = inspect_pk3_file(p)
        lic = r["license_status"]
        detail = ""
        if res["license_found"] and lic in ("unknown", ""):
            lic = res["license_found"]
            detail = res["license_detail"]
        cur.execute(
            """
            UPDATE maps SET
                has_map_source=MAX(has_map_source, ?),
                has_waypoints=MAX(has_waypoints, ?),
                states_free_license=CASE WHEN ?='free_gpl_compatible' THEN 1 ELSE states_free_license END,
                license_status=?,
                license_detail=CASE WHEN ?!='' THEN ? ELSE license_detail END,
                updated_at=?
            WHERE id=?
            """,
            (res["has_map_source"], res["has_waypoints"], lic, lic, detail, detail, now_iso, r["id"]),
        )
        updated += 1
        if i % 200 == 0:
            conn.commit()
            print(f"  Inspected {i}/{len(rows)} local .pk3 files...", flush=True)
    conn.commit()
    conn.close()
    print(f"Deep-inspected {updated} locally archived .pk3 files.", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    run_inspect(args.limit)
