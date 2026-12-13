# Changelog

## 1.0.0 — 2026-12-13

First public release. Extracted from a running homelab deployment.

- Stability + partial-file detection before a package is touched
- Movie and series classification from package *and* file names (season packs included)
- Radarr/Sonarr `/lookup` as metadata proxy, library hits preferred over fuzzy matches
- Episode titles via Sonarr `/api/v3/episode`
- Filename sanitizing for SMB (`\ / : * ? " < > |`)
- Junk-only cleanup of imported package folders
- Per-package error isolation, `state.json`, `DRY_RUN` and `RUN_ONCE`
- Jellyfin library refresh via the `MediaBrowser` auth header
