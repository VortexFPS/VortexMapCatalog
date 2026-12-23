"""Resumable end-to-end archive sync daemon for the configured archive_root.

Runs in priority order so the most useful maps arrive first:
  1. Top priority live-server, popular (4+ servers), and Vortex-compatible .pk3 packs
  2. Official Xonotic (0.1.0preview -> 0.8.6) & Nexuiz (1.1 -> 2.5.2) release archives + revision extraction
  3. Full mirror of dl.xonotic.fps.gratis (15,924 packs) & server FastDL packs (1,963 packs)
  4. Deep .pk3 license/source inspection and final classification
"""
from __future__ import annotations

import datetime
import pathlib
import sys
import time

from . import classify, downloader, ingest_history, inspect_pk3
from .db import REPO_ROOT


def _log(msg: str) -> None:
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)


def run_sync(skip_history: bool = False) -> None:
    if not skip_history:
        _log("=== Phase 1: Downloading top 500 popular / Vortex-compatible / live-server .pk3 packs ===")
        downloader.run_downloader(limit=500, workers=10)
        inspect_pk3.run_inspect(limit=500)
        classify.run_classify()

        _log("=== Phase 2: Archiving official Xonotic (0.1.0preview -> 0.8.6) & Nexuiz (1.1 -> 2.5.2) releases ===")
        ingest_history.run_history(["xonotic", "nexuiz"], keep_release_zips=True)
        classify.run_classify()

    _log("=== Phase 3: Downloading remaining live-server FastDL .pk3 packs ===")
    downloader.run_downloader(category="servers_xonotic", workers=8)
    downloader.run_downloader(category="servers_rexuiz", workers=8)
    classify.run_classify()

    _log("=== Phase 4: Mirroring remaining dl.xonotic.fps.gratis packs to archive_root ===")
    downloader.run_downloader(category="fps_gratis", workers=10)

    _log("=== Phase 5: Deep-inspecting archived .pk3 files & final classification ===")
    inspect_pk3.run_inspect()
    classify.run_classify()
    _log("=== All archive sync phases complete! ===")


if __name__ == "__main__":
    run_sync(skip_history="--skip-history" in sys.argv)
