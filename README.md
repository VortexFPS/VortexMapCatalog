# VortexMapCatalog

Unified map archive harvester, live Xonotic/Rexuiz server-map indexer, historical Nexuiz/Xonotic release tracker, license/IP classifier, and interactive web browser for **[Vortex Arena](https://github.com/VortexFPS/VortexArena)**.

> **No map binaries are stored in this repository.** All `.pk3`/`.bsp` archives and the SQLite database (`data/catalog.db`) are gitignored and stored under your configured `archive_root`.

## Configuration

Default settings live in `config.json`. To point the archive at a separate drive or NAS and configure one-click **Launch in Vortex Arena**, create a gitignored `config.local.json` in the repo root (merged on top of `config.json`):

```json
{
  "archive_root": "/path/to/VortexMapArchive",
  "vortex_arena_exe_candidates": ["/path/to/VortexArena/dist/windows-client/VortexArena.exe"],
  "vortex_arena_data_candidates": ["/path/to/VortexArena/data"],
  "vortex_user_maps_dir": "/path/to/XonData/data/maps"
}
```

### Archive directory layout (`archive_root`)

- `fps_gratis/` — mirror of `dl.xonotic.fps.gratis` (`.pk3` community packs)
- `servers_xonotic/` & `servers_rexuiz/` — extra `.pk3` packs discovered via live server FastDL (`sv_curl_defaulturl`)
- `rexdlc/` — Rexuiz base maps and DLC packs
- `releases_xonotic/` & `releases_nexuiz/` — official Xonotic (`0.1.0preview`–`0.8.6`) and Nexuiz (`1.1`–`2.5.2`) release archives
- `historical/{nexuiz,xonotic,rexuiz}/` — extracted unique BSP/map revisions per release version
- `mapshots/` — extracted local thumbnails for historical maps

## Commands

Uses Python 3 standard library only (no `pip install` required):

```bash
# 1. Ingest dl.xonotic.fps.gratis catalog (index.json + maps-index.json + maps-details.json)
python3 -m harvester.ingest_fps_gratis

# 2. Query all live Xonotic & Rexuiz servers (UDP master + read-only DP7 `cmd lsmaps` + FastDL crawl + XonStat)
python3 -m harvester.probe_servers

# 3. Archive & index official historical Nexuiz (1.1-2.5.2), Xonotic (0.1.0preview-0.8.6), and Rexuiz releases
python3 -m harvester.ingest_history --games rexuiz,xonotic,nexuiz

# 4. Recompute popularity (>= 4 servers), Vortex Arena compatibility, IP review flags, and tags
python3 -m harvester.classify

# 5. Run or resume bulk .pk3 downloads into archive_root (priority-ordered: popular & compatible first)
python3 -m harvester.downloader --workers 10

# 6. Deep-inspect downloaded .pk3 files for embedded LICENSE/COPYING files and .map sources
python3 -m harvester.inspect_pk3
python3 -m harvester.classify

# 7. Start the interactive map browser website (http://127.0.0.1:8787/)
python3 -m web.server
```

Or run phases 1–6 continuously via the resumable sync runner:

```bash
python3 -m harvester.sync_archive
```

## Tag & compatibility definitions

- **`popular`**: Map appears on **4 or more** distinct live Xonotic/Rexuiz servers (`server_count >= 4`, via current map or full `cmd lsmaps` rotation).
- **`vortex-compatible`**: Map has GPL-compatible lineage (`official_gpl` from official Nexuiz/Xonotic/Rexuiz releases, or `free_gpl_compatible` community map stating a free license) AND is not flagged as a proprietary commercial-game port or layout remake.
- **`layout-remake` / `ip-review`**: Flags maps whose names, authors, or assets indicate ports or layout remakes of commercial games (Quake, Quake Live, Unreal Tournament, Counter-Strike, Half-Life, Doom, etc.) for manual IP review before bundling.
- **`has-source` / `no-source`**: Whether the `.map` source file is included inside the pack (important for GPLv3 compliance and `VortexMaps` rebuilds).
