# weft

<p align="center"><img src="assets/weft-logo.svg" width="372" alt="weft"></p>

*The thread that pulls finished downloads through the loom.*

A tiny watchdog container that turns finished **direct-download** (DDL, JDownloader, mediathek) dumps into a clean Jellyfin library.

> Named after the weaving term: a heddle lifts the warp threads so the shuttle can carry the weft through. This is the thread that turns a loose pile of downloads into an ordered library.

Watches a download folder, waits until a package stops changing, resolves the real title through your existing Radarr/Sonarr instance, renames the files the way the *arrs expect, moves them into place and triggers a Jellyfin scan.

```
/watch
  └─ Some.Release.2024.German.1080p.WEB-GRP/     <- package stable, no .part/.rar
       ├─ abc123.mkv
       └─ sample.mkv
              │
              ▼  Radarr/Sonarr lookup (no extra API key: TMDB/TVDB behind /lookup)
   /movies/Some Release (2024)/Some Release (2024) 1080p.mkv
   /tvshows/Some Series (2019)/Season 02/Some Series - S02E04 - Episode Title.mkv
              │
              ▼
        Jellyfin /Library/Refresh
```

## Why

Sonarr and Radarr import downloads they started themselves. Anything that arrives through JDownloader, a DDL board, a Telegram bot or a public broadcaster mediathek has to be renamed and moved by hand — and scene packages carry `sample.mkv`, `.nfo`, `.sfv`, `.url` leftovers, season packs hide `SxxExx` only in the file names, and TVDB titles contain colons that SMB refuses.

This container does exactly that one job, and nothing else. It is **not** a downloader: it never fetches anything from the internet, only organizes what already arrived.

## Features

- **Stability detection** — a package is only touched once its newest file is older than `STABLE_SECONDS` and no `.part`/`.tmp`/`.rar`/`.zip` file is present.
- **Metadata without extra keys** — title resolution goes through Radarr's `/api/v3/movie/lookup` and Sonarr's `/api/v3/series/lookup`, i.e. through the API keys you already have. No TMDB/TVDB account needed.
- **Library-aware matching** — results already present in the library win over fuzzy lookup hits; within those, the matching year wins. Only then the first hit is taken.
- **Series packs** — `SxxExx` is detected in the package name *and* in every individual file name, so `Show.S01.Complete.German.1080p` imports episode by episode instead of landing as one movie folder.
- **Real episode titles** — pulled from `/api/v3/episode?seriesId=…&seasonNumber=…` when Sonarr knows the series.
- **Robust cleanup** — a package folder is deleted only when *every* remaining file is junk (`.nfo`, `.nfo`, `.sfv`, `.url`, `.jpg`, `sample*` …). A single leftover video or subtitle keeps the folder.
- **Per-package error isolation** — one broken package cannot abort the run for everything after it alphabetically.
- **State file** — every imported package is recorded once in `state.json`, so a restart never re-imports.
- **Dry-run mode** — `DRY_RUN=1` logs the planned target paths without touching anything.
- **`RUN_ONCE=1`** — one pass and exit, ideal for cron and for testing.

## Requirements

- Docker (or Podman) with a mount that contains both the download folder and the library.
- Optional but recommended: Radarr and/or Sonarr, already reachable from the container. Without them the importer still moves files, it just falls back to the cleaned release name.
- Optional: Jellyfin, for the automatic library refresh.

## Install (Unraid, Compose Manager)

Everything lives in one appdata folder, and that folder *is* this repository — so updating later is `git pull && docker build`.

```bash
cd /mnt/user/appdata
# clone into the existing folder name, so the compose mounts stay valid
git clone https://github.com/thilob97/weft.git ddl-importer
cd ddl-importer
cp .env.example .env
$EDITOR .env          # keys, paths, Jellyfin URL
```

Then point Compose Manager at it (`/boot/config/plugins/compose.manager/projects/importer/docker-compose.yml`, or paste the file into the UI) and start it. Build the image once:

```bash
docker build -t ddl-importer:latest /mnt/user/appdata/ddl-importer
```

The compose file runs the container as `99:100` (`nobody:users`) and mounts the whole share at `/data`, so moves inside the array are a rename instead of a copy.

## Install (plain Docker)

```bash
docker build -t ddl-importer:latest .
docker run -d --name ddl-importer --restart unless-stopped \
  --user 99:100 \
  -e WATCH_DIR=/data/downloads \
  -e MOVIE_DIR=/data/jellyfin/movies \
  -e TV_DIR=/data/jellyfin/tvshows \
  -e RADARR_URL=http://radarr:7878 -e RADARR_KEY=… \
  -e SONARR_URL=http://sonarr:8989 -e SONARR_KEY=… \
  -e JELLYFIN_URL=http://jellyfin:8096 -e JELLYFIN_KEY=… \
  -v /mnt/user/Data:/data \
  -v /mnt/user/appdata/ddl-importer/config:/config \
  ddl-importer:latest
```

## Configuration

All settings are environment variables.

| Variable | Default | Meaning |
|---|---|---|
| `WATCH_DIR` | `/data/downloads` | Folder that is polled for finished packages. |
| `MOVIE_DIR` | `/data/jellyfin/movies` | Movie library root. |
| `TV_DIR` | `/data/jellyfin/tvshows` | Series library root. |
| `STATE_FILE` | `/config/state.json` | Remembers imported packages. |
| `POLL_SECONDS` | `120` | Sleep between passes. |
| `STABLE_SECONDS` | `180` | A package must be this old (newest file) to count as finished. |
| `RADARR_URL` / `RADARR_KEY` | `http://radarr:7878` / empty | Used for `/api/v3/movie/lookup`. |
| `SONARR_URL` / `SONARR_KEY` | `http://sonarr:8989` / empty | Used for `/api/v3/series/lookup` and `/api/v3/episode`. |
| `JELLYFIN_URL` / `JELLYFIN_KEY` | `http://jellyfin:8096` / empty | Library refresh. Without the key no scan is triggered. |
| `DRY_RUN` | `0` | `1` = log planned targets only. |
| `RUN_ONCE` | `0` | `1` = single pass, then exit. |

### Dry run first

```bash
docker run --rm --user 99:100 -e RUN_ONCE=1 -e DRY_RUN=1 \
  -v /mnt/user/Data:/data -v /tmp/imp-test:/config \
  -e WATCH_DIR=/data/downloads -e STATE_FILE=/config/state.json \
  ddl-importer:latest
```

Read the `FILM`/`SERIE … -> …` lines before you import for real. Nothing is moved while `DRY_RUN=1`.

## How matching works

1. **Classify.** `SxxExx` or `S01`/`Staffel 2`/`Season 2` in the package name — or in any file name — means series, otherwise movie.
2. **Clean the release name.** Quality tags, `German`, `Multi`, `DL`, separators and the year are stripped before the lookup — never look up `Some.Film.2024.German.1080p.WEB-GRP`.
3. **Look up.** Radarr/Sonarr `/lookup` returns TMDB/TVDB candidates. Selection order: hits with an `id` (already tracked) → of those the matching year → the first remaining hit.
4. **Pick the folder.** For a tracked title, the `path` the *arr uses is the destination, so folder names stay identical to what Sonarr/Radarr expect. If that path points outside the mounted library root (a stale root after moving the library), the folder is rebuilt as `<Title> (<Year>)` instead of writing into an invisible path.
5. **Sanitize.** `\ / : * ? " < > |` become `-`. Sonarr joins double episodes with ` / `, which `shutil.move` would read as a directory.
6. **Move, record, scan.** Name collisions get ` (2)`, ` (3)` … appended; the package goes into `state.json`; one Jellyfin refresh at the end of a run that moved something.

## Known limits

- **No acquisition.** No board scraping, no logins, no captcha handling — this is library management only. The one supported source that needs fetching is a public broadcaster mediathek.
- **No `SxxExx`, no guess.** A pack whose package *and* file names carry no episode number is skipped with `keine SxxExx erkennbar` instead of being guessed into a season.
- **`sample` files are filtered**, otherwise every scene sample becomes its own "episode".
- **CD1/CD2 and single Xvid rips** never get a `movieFile` in Radarr — they play fine in Jellyfin, but Radarr will show them as missing. Not a path bug.
- **The *arrs do not learn about these files.** They are correct for Jellyfin, but Radarr/Sonarr have no record of them, so a later automatic search may fetch the same title again.
- **shfs is not atomic.** `/mnt/user` moves are copy + delete; a big package takes time and needs free space on the target disk.
- **Ownership matters.** The container runs as UID/GID 99:100. Files created by root (JDownloader running as root, or old manual imports) cannot be unlinked by the importer: it copies, then fails on unlink, and the package stays behind. `chown -R 99:100` the download folder once.

## Troubleshooting

- **Nothing happens.** Check `docker logs ddl-importer`: is a pass running, is `WATCH_DIR` mounted, is the package still changing, is it in `state.json` already?
- **"Ordner behalten (N Rest-Dateien)"** is normal for scene packages. Remove the leftovers as root if they bother you; the import itself succeeded.
- **Files land in the right place but Jellyfin does not see them.** A library refresh is asynchronous; a bulk rename inside an existing series folder can take a minute. Trigger a manual scan and re-check.
- **A film appears twice.** Check for invisible characters in an existing folder name (`ls -b` shows them as octal escapes) — a private-use character makes `<Title> (<Year>)` and `<Title> (<Year>)\uF028` two different folders.
- **Editing the file inside appdata changes nothing.** The container runs the built image. Rebuild and recreate: `docker build -t ddl-importer:latest . && docker compose up -d --force-recreate`.

## License

MIT — see [LICENSE](LICENSE).
