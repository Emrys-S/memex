# Plan: move Docker's storage back from the external SSD to the HDD volume

Written 2026-11-07. Executed 2026-11-09 (decisions: incomplete downloads on the HDD, media stack as one compose file, SSD retired). See the 2026-11-09 entry in TASKS.md for what happened.

**Corrections found during execution:** (1) Syncthing's identity was NOT only on the SSD. `boox-syncthing` bind-mounts `/volume1/docker/boox-obsidian/syncthing` on the HDD (the anonymous `/var/syncthing` volume held nothing needed); the config was verified identical by md5. (2) The claim that downloads were failing to write to the SSD was unverified: the 39 torrents were simply stalled with no peers.

## Why

On 2026-11-06 about 22:35 the external SSD (Samsung MZ7LN256HAJQ, USB, mounted at `/volume1/ssd-cache`) failed a write, Btrfs
forced it **read-only**, and it has stayed that way. The kernel keeps logging `parent transid verify failure` (metadata the
filesystem cannot repair), `write_io_errs` is 96, and SMART reports `End-to-End_Error` FAILING_NOW (574) with a CRC error count of
4,802, which points at the USB link, not worn flash (reallocated and uncorrectable sectors are 0, wear 28). This is the third
incident from this SSD/USB link (see CLAUDE.md, 2026-09-18 and 2026-10-11).

Docker's whole data root (`/var/packages/ContainerManager/var/docker` -> `/volume1/ssd-cache/docker`) lives on it. All 34
containers are still running, but anything that writes inside Docker's storage fails, and a restart of Docker or the NAS may not
bring the stack back. Everything that matters (vault, Qdrant, the arr/Plex configs, pipeline code, secrets) is bind-mounted from the
HDD volume and is not affected. Images and containers are rebuildable.

## Approach, and what we deliberately do NOT do

- **Do not copy Docker's own data from the SSD to the HDD.** The Btrfs storage driver stores each layer as a subvolume, and the
  source filesystem is damaged. We start Docker on an empty data root on the HDD and rebuild.
- **Capture everything first, while Docker still runs.** The container definitions only exist in the running daemon.
- **Do not run `du`, `find` or recursive `grep` over `/volume1/ssd-cache/docker`.** A `du` there stalled the whole NAS for about
  5 minutes on 2026-11-07. Read specific, small paths only.
- **Do not reboot the NAS or restart Container Manager before Phase 1 is finished.**
- Steps that stop/start Container Manager, unmount, or edit the DSM boot task are run **by you**; auto-mode blocks them for me, which
  is the right default. I do capture, rebuild and verification over SSH.

Expected total: about half a day. Services are down for the middle 2 to 3 hours (Phase 2 to 3). Remote access (Tailscale) is down until
Tailscale is rebuilt, so do this from the home network.

## Facts this plan relies on (checked 2026-11-07)

- Data root: symlink `/var/packages/ContainerManager/var/docker` -> `/volume1/ssd-cache/docker`; `dockerd.json` has
  `"data-root":"/var/packages/ContainerManager/var/docker"` and `"storage-driver":"btrfs"`. `/volume1` is Btrfs, so the forced driver
  matches. The old `/volume1/@docker` no longer exists.
- HDD volume: 7.0T, 2.1T free. Docker data is at most about 26 GB, so space is not a concern.
- 34 containers: 25 are in compose projects (bluesky-watcher, boox-obsidian, calendar-people, email-capture, librechat, merge-review,
  newsletter-watcher, ngrok (kept stopped), sabnzbd, second-brain-index, second-brain-mcp, spotweb, tailscale, uptime-kuma, vpn-project,
  zotero-add-mcp, zotero-search). **9 are standalone** (created with `docker run`): sonarr, radarr, lidarr, prowlarr, overseerr, plex,
  portainer, flaresolverr, watchtower. The linuxserver images are tagged `:latest`, so they can be re-pulled; their configs are bind mounts
  on the HDD.
- **Data held in Docker volumes, i.e. only on the failing SSD** (not bind mounts):
  - `boox-syncthing` anonymous volume at `/var/syncthing`: **Syncthing's config and device identity.** Losing it breaks pairing with the
    Mac and phone. **Highest priority to save.**
  - `librechat_pgdata2` (Postgres/pgvector for LibreChat's RAG service, container `vectordb`) and `librechat_librechat-data`
    (`/app/data`).
  - `flaresolverr` anonymous config volume (expendable).
- Two containers bind-mount **SSD paths**: `qbittorrent` (`/volume1/ssd-cache/torrents-incomplete`) and `sabnzbd`
  (`/volume1/ssd-cache/usenet-incomplete`). Downloads are currently failing to write there.
- Images used only by scheduled `docker run` tasks, which a new data root will not have: **ingest-digest** (DSM task 6, 07:00 daily) and
  the **watchlist** runner (task 15, uses the `second-brain-index-indexer` image). Re-check the task list for others in Phase 1.
- The SSD is also mounted at boot by `/usr/local/bin/ssd-cache-mount-start.sh`, appended to the boot task "Goose Serve Startup"
  (DSM task id 1002).

## Phase 0: decisions (before starting)

1. **Where do incomplete downloads go?** Recommended: the HDD, `/volume1/data/incomplete/torrents` and `/volume1/data/incomplete/usenet`
   (host side only; the container paths stay the same). This reintroduces the random-write load the SSD was meant to remove. Alternative:
   leave downloads off until a replacement SSD is chosen.
2. **Standalone containers:** recreate them from the saved `docker inspect` snapshots as **one new compose file**
   (`/volume1/docker/projects/media-compose/compose.yaml`), so none are "standalone" any more. Recommended. Fallback: individual `docker run`.
3. **The SSD:** retire it from Docker for good. Whether it is reused later (new cable, reformat) is a separate decision after this.

## Phase 1: capture (me, Docker still running, about 30 minutes)

Create `/volume1/docker/_migration-YYYYMMDD/` on the HDD and save into it:

1. `docker inspect` of every container, one JSON file each (full run configuration for the 9 standalone ones), plus `docker ps -a`,
   `docker images`, `docker network ls`, and `docker network inspect` for `synobridge`.
2. **Syncthing config:** `docker cp boox-syncthing:/var/syncthing` to the migration folder (small). Also record the Syncthing device ID
   from the GUI/API. This is what lets the rebuilt container keep its identity.
3. **LibreChat Postgres:** `pg_dump` from `vectordb` via `docker exec` (a consistent dump, not a file copy of a live database), and
   `docker cp` of `librechat_librechat-data`'s mount (`/app/data` inside the `LibreChat` container).
4. `dockerd.json`, the data-root symlink target, and the full text of DSM boot task 1002's `operation` (select it with sqlite; the
   column names are in `esynoscheduler.db`'s `task` table).
5. List DSM scheduled tasks that call `docker run` or `docker exec`, so their images get rebuilt (ingest-digest, watchlist, others).
6. Copy any partial downloads still wanted from the SSD's incomplete folders to the HDD (reads only; small).
7. Confirm each compose project directory has its `compose.yaml` and `.env.enc` on the HDD, and that last night's backup ran.

Gate: do not proceed until the migration folder contains every item above and the Syncthing config copy is verified non-empty.

## Phase 2: switch the data root (you, about 15 minutes)

1. Stop Container Manager from DSM (Package Center) or `sudo synopkg stop ContainerManager`.
2. Check for orphaned `containerd-shim` processes (the known cause of stale mounts) and clear them; `ssd-cache-mount-start.sh` has a
   `release_orphans` function that shows how.
3. Unmount, in this order: `/volume1/ssd-cache/docker/btrfs`, `/volume1/ssd-cache/docker`, `/volume1/ssd-cache`.
4. Create the new data root on the HDD: `sudo mkdir /volume1/@docker`, then point the symlink at it:
   `sudo ln -sfn /volume1/@docker /var/packages/ContainerManager/var/docker`. Leave `dockerd.json` alone.
5. **Before any reboot**, edit the boot task so it no longer mounts the SSD: back up the `operation` text, then remove only the
   `ssd-cache-mount-start.sh` line from "Goose Serve Startup" (keep the Goose start line). Archive `ssd-cache-mount-start.sh`.
6. Start Container Manager. Check `docker info`: `Docker Root Dir` must not mention `ssd-cache`, `Storage Driver` must be `btrfs`, and
   `docker ps -a` must be empty.

Rollback: nothing on the SSD is touched (it stays read-only), so pointing the symlink back and remounting restores the old state.
This is not recommended while the SSD is failing.

## Phase 3: rebuild (me, about 1.5 to 3 hours, mostly image pulls and builds)

Order matters; everything uses the existing patterns (`sops-deploy.sh` for SOPS-managed stacks, `--build` where code is baked in).

1. `synobridge` should be recreated by Container Manager; verify its subnet matches the snapshot (172.20.0.0/16), else create it.
2. **tailscale** first (restores remote access; needs `TS_ROUTES=<home LAN subnet>` and `/dev/net/tun`), then check Funnel (443, 8443).
3. **vpn-project**: gluetun, then qbittorrent (`-p vpn-project`; qbittorrent must be created after gluetun). Point the incomplete
   mount at the Phase 0 HDD path.
4. **boox-obsidian**, with the Syncthing config restored into the new volume **before** `boox-syncthing` starts, then boox-watcher.
5. **zotero-search** (Qdrant data is a bind mount on the HDD), then second-brain-index and second-brain-mcp (they need
   zotero-search's network), then zotero-add-mcp.
6. bluesky-watcher, newsletter-watcher, email-capture, calendar-people, merge-review, uptime-kuma, spotweb, sabnzbd (incomplete mount on
   the HDD).
7. **librechat** stack: start `vectordb`, restore the Postgres dump, restore `/app/data`, then the rest. MongoDB is Atlas and unaffected.
8. The **media compose file** from the inspect snapshots: sonarr, radarr, lidarr, prowlarr, overseerr, plex (`network_mode: host`,
   devices from the snapshot), portainer, flaresolverr, then **watchtower last**.
9. Rebuild the images that only scheduled tasks use (ingest-digest, and whatever Phase 1 step 5 found) and run each once by hand.
10. `ngrok` stays stopped, as before.

## Phase 4: verify (me)

- `docker info` root is on `/volume1/@docker`; all expected containers are up; none restarting.
- Qdrant: `second_brain` and `zotero_library_v2` counts unchanged (329,729 for Zotero); one real query through `query_second_brain`.
- Syncthing: Mac device connected, vault folder in sync; phone entry present.
- LibreChat: login works, the Second Brain preset runs `recent_captures`, memory and web search respond.
- qBittorrent reports the VPN address (not the home IP) and writes to the HDD incomplete folder; one small test download completes;
  SABnzbd likewise.
- Plex libraries intact, one arr app connects to its download client, Overseerr loads.
- Next 07:00 digest and the :20 watchlist run complete; the GitHub heartbeat is green; the NAS recorder shows no stall.

## Phase 5: cleanup and hardening

- Unplug the SSD (or leave it unmounted). If it is ever reused, replace the cable and port first and reformat; do not trust the old data.
- Update CLAUDE.md and TASKS.md (data root, boot task, the SSD retired, the standalone containers now in compose, the corrected note that
  `/volume1/@docker` was recreated).
- Add a recorder/health check that alerts when Docker's root is not under `/volume1` or when any mount goes read-only.
- Remove the SSD-related deferred notes that no longer apply (the USB auto-mount race, USB Copy).

## Risks and unknowns

- **Build and pull time on HDD**: earlier image builds took about 25 minutes under disk contention; Docker on the HDD brings back the slow
  rebuilds that motivated the SSD. Accepted, because reliability matters more.
- **Image availability**: all standalone images are public `:latest`; Docker Hub's anonymous pull limit (about 100 per 6 hours per IP) is
  enough. Versions will move forward (e.g. Sonarr, Plex), which is normal here because watchtower already does that daily.
- **Anything stored inside a container's writable layer** (not a bind mount or the volumes above) is lost. The inspect snapshots show
  every mount, and Phase 1 step 1 includes a check for this before anything is stopped.
- **The NAS must stay up during Phase 1**; the SSD can still fail further. Keep Phase 1 light and read-only.
- Per CLAUDE.md, the earlier SSD migration took three attempts because of the Container Manager storage-driver rule and DSM rebuilding
  `fstab`; neither applies here because the target is the same Btrfs volume Container Manager already expects.
