"""Resumable multi-threaded downloader for the configured archive_root."""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import hashlib
import os
import pathlib
import re
import sys
import threading
import time
import urllib.error
import urllib.request

from .db import connect, init_db, load_config

HDRS = {"User-Agent": "VortexMapCatalog/1.0 (https://github.com/VortexFPS)"}


_BAD_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_dest(p: pathlib.Path) -> pathlib.Path:
    clean_name = _BAD_WIN_CHARS.sub("_", p.name).strip(" .")
    if not clean_name:
        clean_name = "pack.pk3"
    return p.parent / clean_name


def _download_one(row: dict) -> tuple[int, str, str, str]:
    dl_id = row["id"]
    url = row["url"]
    dest = _safe_dest(pathlib.Path(row["dest_path"]))
    expected = int(row["expected_size"] or 0)
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Already on disk with matching size?
    if dest.exists() and dest.stat().st_size > 0 and (expected == 0 or dest.stat().st_size == expected):
        return dl_id, "done", "", ""

    part = dest.with_suffix(dest.suffix + ".part")
    try:
        req = urllib.request.Request(url, headers=HDRS)
        h = hashlib.sha256()
        written = 0
        with urllib.request.urlopen(req, timeout=60) as resp, part.open("wb") as out:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                written += len(chunk)
        if written == 0:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            return dl_id, "failed", "", "empty response"
        part.replace(dest)
        return dl_id, "done", h.hexdigest(), ""
    except Exception as e:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        return dl_id, "failed", "", str(e)[:200]


def run_downloader(category: str | None = None, limit: int = 0, workers: int = 8, retry_failed: bool = False) -> None:
    cfg = load_config()
    conn = init_db(cfg)

    statuses = ("pending", "failed") if retry_failed else ("pending",)
    placeholders = ",".join("?" for _ in statuses)
    sql = f"SELECT id, url, dest_path, expected_size, map_slug, category FROM download_queue WHERE status IN ({placeholders})"
    params: list = list(statuses)
    if category:
        sql += " AND category=?"
        params.append(category)
    sql += " ORDER BY priority ASC, expected_size ASC, id ASC"
    if limit > 0:
        sql += f" LIMIT {int(limit)}"

    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    conn.close()

    total = len(rows)
    if total == 0:
        print("Download queue is empty for the selected filter.", flush=True)
        return

    total_gb = sum(int(r["expected_size"] or 0) for r in rows) / 1e9
    print(f"Starting download of {total} file(s) (~{total_gb:.2f} GB) with {workers} workers...", flush=True)

    done_count = 0
    fail_count = 0
    bytes_done = 0
    t0 = time.monotonic()
    lock = threading.Lock()
    db_conn = connect(cfg)

    def flush_batch(updates: list[tuple[int, str, str, str, str]]):
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        cur = db_conn.cursor()
        for dl_id, st, sha, err, slug in updates:
            cur.execute(
                "UPDATE download_queue SET status=?, sha256=CASE WHEN ?!='' THEN ? ELSE sha256 END, "
                "attempts=attempts+1, last_error=?, updated_at=? WHERE id=?",
                (st, sha, sha, err, now_iso, dl_id),
            )
            if st == "done" and slug:
                cur.execute(
                    "UPDATE maps SET downloaded=1, sha256=CASE WHEN ?!='' THEN ? ELSE sha256 END WHERE slug=?",
                    (sha, sha, slug),
                )
        db_conn.commit()

    batch: list[tuple[int, str, str, str, str]] = []
    slug_by_id = {r["id"]: r["map_slug"] for r in rows}
    size_by_id = {r["id"]: int(r["expected_size"] or 0) for r in rows}

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_download_one, r) for r in rows]
            for fut in concurrent.futures.as_completed(futs):
                dl_id, st, sha, err = fut.result()
                with lock:
                    if st == "done":
                        done_count += 1
                        bytes_done += size_by_id.get(dl_id, 0)
                    else:
                        fail_count += 1
                    batch.append((dl_id, st, sha, err, slug_by_id.get(dl_id, "")))
                    if len(batch) >= 25:
                        flush_batch(batch)
                        batch.clear()
                    completed = done_count + fail_count
                    if completed % 50 == 0 or completed == total:
                        elapsed = max(0.1, time.monotonic() - t0)
                        rate_mb = (bytes_done / 1e6) / elapsed
                        print(f"  [{completed}/{total}] ok={done_count} fail={fail_count} "
                              f"({bytes_done/1e9:.2f} GB, {rate_mb:.1f} MB/s)", flush=True)
        if batch:
            flush_batch(batch)
            batch.clear()
    finally:
        db_conn.close()

    print(f"Finished: {done_count} downloaded, {fail_count} failed in {time.monotonic()-t0:.1f}s.", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--category", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--retry-failed", action="store_true")
    args = ap.parse_args()
    run_downloader(args.category, args.limit, args.workers, args.retry_failed)
