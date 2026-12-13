#!/usr/bin/env python3
"""DDL/Usenet Import-Watcher: erkennt fertige Downloads, benennt um, verschiebt in die Jellyfin-Library."""
import json, logging, os, re, shutil, time
from pathlib import Path
import requests

WATCH = Path(os.environ.get("WATCH_DIR", "/data/downloads"))
STATE = Path(os.environ.get("STATE_FILE", "/config/state.json"))
POLL = int(os.environ.get("POLL_SECONDS", "120"))
STABLE = int(os.environ.get("STABLE_SECONDS", "180"))
RUN_ONCE = os.environ.get("RUN_ONCE", "0") == "1"
DRY = os.environ.get("DRY_RUN", "0") == "1"
MOVIES = Path(os.environ.get("MOVIE_DIR", "/data/jellyfin/movies"))
TV = Path(os.environ.get("TV_DIR", "/data/jellyfin/tvshows"))
RADARR = os.environ.get("RADARR_URL", "http://radarr:7878")
RADARR_KEY = os.environ.get("RADARR_KEY", "")
SONARR = os.environ.get("SONARR_URL", "http://sonarr:8989")
SONARR_KEY = os.environ.get("SONARR_KEY", "")
JELLYFIN = os.environ.get("JELLYFIN_URL", "http://jellyfin:8096")
JELLYFIN_KEY = os.environ.get("JELLYFIN_KEY", "")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ddl-import")

VIDEO = {".mkv", ".mp4", ".avi", ".m4v", ".ts", ".mov", ".webm"}
JUNK = (".part", ".tmp", ".crdownload", ".!ut", ".rar", ".r00", ".zip", ".7z", ".!qb")
SKIP = {"complete", "incomplete", "recyclebin", ".recycle"}
# Was nach einem erfolgreichen Import als Rest zurückbleibt und weg darf.
# Nur löschen, wenn AUSSCHLIESSLICH solche Dateien übrig sind - ein übrig
# gebliebenes Video oder eine Untertiteldatei hält den Ordner am Leben.
JUNK_REST = {".nfo", ".sfv", ".url", ".txt", ".jpg", ".jpeg", ".png", ".m3u", ".m3u8",
             ".md5", ".db", ".ini", ".log", ".exe", ".htm", ".html", ".torrent"}
QUALITY = re.compile(r"(2160p|1080p|720p|480p|UHD|WEB-?DL|WEB-?Rip|BluRay|BDRip|HDTV|DVDRip|HDRip|Remux)", re.I)
SE = re.compile(r"(?i)s(\d{1,2})[\s._-]*e(\d{1,3})")
SEASON = re.compile(r"(?i)(?:\bs(\d{1,2})\b|\b(?:staffel|season)[\s._-]*(\d{1,2})\b)")
YEAR = re.compile(r"(19|20)\d{2}")


def season_of(name: str):
    m = SEASON.search(name)
    if not m:
        return None
    return int(m.group(1) or m.group(2))


def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {"done": []}


def save_state(st):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1))


def newest_mtime(p: Path) -> float:
    if p.is_file():
        return p.stat().st_mtime
    return max((f.stat().st_mtime for f in p.rglob("*") if f.is_file()), default=0)


def has_partial(p: Path) -> bool:
    if p.is_file():
        return p.name.lower().endswith(JUNK)
    return any(f.name.lower().endswith(JUNK) for f in p.rglob("*") if f.is_file())


def videos(p: Path):
    if p.is_file():
        return [p] if p.suffix.lower() in VIDEO else []
    # Samples nie mitimportieren - sie landen sonst als eigene "Folgen" in der Library.
    return sorted(
        f for f in p.rglob("*")
        if f.is_file() and f.suffix.lower() in VIDEO and "sample" not in f.name.lower()
    )


ILLEGAL = re.compile(r'[:*?"<>|\\/]')


def safe_name(name: str) -> str:
    """Dateinamen dürfen weder Pfadtrenner noch SMB-verbotene Zeichen tragen.

    Sonarr liefert Doppelfolgen als "Titel A / Titel B"; der Schrägstrich würde als
    Ordner gelesen und `shutil.move` bricht mit FileNotFoundError ab. Doppelpunkte
    ("Fantastic Beasts: ...") sind auf SMB unzulässig und landen in Windows-Clients
    als Sonderzeichen."""
    return ILLEGAL.sub("-", name).strip(" .")


def clean_title(name: str) -> str:
    s = name.replace("_", ".").replace(" ", ".")
    m = QUALITY.search(s)
    if m:
        s = s[: m.start()]
    s = re.sub(r"(?i)[.\-](german|deutsch|multi|gerdl|ger|ml|dl)\b.*$", "", s)
    s = s.strip(".- ")
    return re.sub(r"[.\-]+", " ", s).strip()


def ask(url, key, path, params=None):
    try:
        r = requests.get(f"{url}{path}", params={**(params or {}), "apikey": key}, timeout=20)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log.warning("Lookup fehlgeschlagen (%s): %s", path, e)
        return None


def jellyfin_scan():
    if DRY or not JELLYFIN_KEY:
        return
    try:
        requests.post(
            f"{JELLYFIN}/Library/Refresh",
            headers={"Authorization": f'MediaBrowser Client="ddl-importer", Device="tower", DeviceId="ddlimp", Version="1.0.0", Token="{JELLYFIN_KEY}"'},
            timeout=20,
        )
        log.info("Jellyfin-Scan ausgelöst")
    except Exception as e:
        log.warning("Jellyfin-Scan fehlgeschlagen: %s", e)


def unique_target(t: Path) -> Path:
    if not t.exists():
        return t
    i = 2
    while True:
        cand = t.with_name(f"{t.stem} ({i}){t.suffix}")
        if not cand.exists():
            return cand
        i += 1


def handle_movie(pkg_name: str, files, st):
    cleaned = SE.sub("", clean_title(pkg_name)).strip(" .-")
    year = None
    m = YEAR.search(pkg_name)
    if m:
        year = m.group(0)
        cleaned = re.sub(r"\b" + year + r"\b", "", cleaned).strip()
    term = f"{cleaned} {year}".strip()
    data = ask(RADARR, RADARR_KEY, "/api/v3/movie/lookup", {"term": term}) or []
    title, yr = cleaned, year
    lib_path = None
    if data:
        # Nie blind data[0]: Bibliothekstreffer (id gesetzt) vor Lookup-Treffern,
        # innerhalb dessen nur Treffer mit passendem Jahr.
        pool = [d for d in data if d.get("id")] or data
        if year:
            same_year = [d for d in pool if str(d.get("year")) == str(year)]
            pool = same_year or pool
        pick = pool[0]
        title = pick.get("title", cleaned)
        yr = pick.get("year", year)
        if pick.get("id") and pick.get("path"):
            lib_path = pick["path"]
    if lib_path and Path(lib_path).parent == MOVIES:
        folder = Path(lib_path)
    else:
        folder = MOVIES / (f"{title} ({yr})" if yr else title)
        if lib_path:
            log.warning("Bibliotheks-Pfad %s liegt nicht unter %s - nutze %s", lib_path, MOVIES, folder)
    moved = 0
    for f in files:
        q = QUALITY.search(pkg_name)
        suffix = f" {q.group(0)}" if q else ""
        name = f"{title} ({yr}){suffix}" if yr else f"{title}{suffix}"
        target = unique_target(folder / (safe_name(name) + f.suffix.lower()))
        log.info("FILM  %-60s -> %s", f.name, target.relative_to(MOVIES.parent))
        if not DRY:
            folder.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(target))
        moved += 1
    return moved


def handle_series(pkg_name: str, files, st):
    # Season-Packs (S01.Complete, Staffel 2) tragen im Paketnamen kein SxxExx -
    # die Episodennummer steht nur im Dateinamen. Darum wird pro Datei geparst.
    m = SE.search(pkg_name)
    cleaned = SE.sub("", clean_title(pkg_name)).strip(" .-")
    cleaned = re.sub(r"(?i)\b(complete|komplett|staffel|season)\b", "", SEASON.sub("", cleaned)).strip(" .-")
    data = ask(SONARR, SONARR_KEY, "/api/v3/series/lookup", {"term": cleaned}) or []
    series, series_id = cleaned, None
    if data:
        pool = [d for d in data if d.get("id")] or data
        hit = pool[0]
        series_id = hit.get("id")
        # Bibliothekstreffer: den Ordnernamen nehmen, den Sonarr selbst vergeben hat.
        # Sonst heißt der Ordner wie der TVDB-Titel ("Star Trek: Discovery") und weicht
        # vom Sonarr-Pfad ab - der Doppelpunkt ist auf SMB zusätzlich unzulässig.
        lib = (hit.get("path") or "").rstrip("/")
        if series_id and lib:
            series = Path(lib).name
        else:
            series = re.sub(r'[:*?"<>|]', "-", hit.get("title") or cleaned).strip(" .-")
    titles = {}
    moved = 0
    for f in files:
        fm = SE.search(f.name) or m
        if not fm:
            log.warning("SERIE ?    %-60s -> keine SxxExx erkennbar, übersprungen", f.name)
            continue
        s, e = int(fm.group(1)), int(fm.group(2))
        if series_id and (s, e) not in titles:
            titles[(s, e)] = ""
            eps = ask(SONARR, SONARR_KEY, "/api/v3/episode", {"seriesId": series_id, "seasonNumber": s}) or []
            for x in eps:
                if x.get("episodeNumber") == e:
                    titles[(s, e)] = x.get("title", "")
                    break
        folder = TV / series / f"Season {s:02d}"
        name = f"{series} - S{s:02d}E{e:02d}"
        if titles.get((s, e)):
            name += f" - {titles[(s, e)]}"
        target = unique_target(folder / (safe_name(name) + f.suffix.lower()))
        log.info("SERIE %-60s -> %s", f.name, target.relative_to(TV.parent))
        if not DRY:
            folder.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(target))
        moved += 1
    return moved


def process(st):
    if not WATCH.exists():
        return 0
    total = 0
    for entry in sorted(WATCH.iterdir()):
        if entry.name.startswith(".") or entry.name in SKIP:
            continue
        if entry.is_dir() and entry.name in SKIP:
            continue
        if entry.suffix.lower() in JUNK:
            continue
        key = entry.name
        if key in st["done"]:
            continue
        files = videos(entry)
        if not files:
            continue
        age = time.time() - newest_mtime(entry)
        if age < STABLE:
            continue
        if has_partial(entry):
            continue
        log.info("Fertig erkannt: %s (%d Datei(en), %.0f min alt)", key, len(files), age / 60)
        # Serie, wenn Paketname ODER Dateiname SxxExx enthält bzw. eine Staffel markiert ist
        is_series = bool(SE.search(key)) or bool(SEASON.search(key)) or any(SE.search(f.name) for f in files)
        # Ein einzelnes kaputtes Paket darf den Lauf nicht beenden: vorher brach
        # eine PermissionError beim ersten Paket den ganzen Durchlauf ab, und alles
        # danach (alphabetisch) wurde stillschweigend nie importiert.
        try:
            n = handle_series(key, files, st) if is_series else handle_movie(key, files, st)
        except Exception as exc:
            log.error("Paket %s fehlgeschlagen (%s) - bleibt fuer den naechsten Lauf liegen", key, exc)
            continue
        total += n
        if not DRY:
            st["done"].append(key)
            save_state(st)
            if entry.is_dir():
                try:
                    rest = [x for x in entry.rglob("*") if x.is_file()]
                    junk = [x for x in rest if x.suffix.lower() in JUNK_REST or "sample" in x.name.lower()]
                    gesperrt = [x for x in rest if x not in junk]
                    if not gesperrt:
                        for x in junk:
                            try:
                                x.unlink()
                            except OSError as exc:
                                log.warning("Rest nicht löschbar (%s): %s", x.name, exc)
                        for d in sorted((x for x in entry.rglob("*") if x.is_dir()),
                                        key=lambda x: len(x.parts), reverse=True):
                            try:
                                d.rmdir()
                            except OSError:
                                pass
                        try:
                            entry.rmdir()
                            log.info("Paket aufgeräumt: %s (%d Rest-Dateien entfernt)", key, len(junk))
                        except OSError as exc:
                            log.info("Ordner behalten (%s): %s", exc, key)
                    else:
                        log.info("Ordner behalten (%d Dateien, davon %d keine Reste): %s",
                                 len(rest), len(gesperrt), key)
                except Exception as e:
                    log.warning("Aufräumen fehlgeschlagen: %s", e)
    if total:
        jellyfin_scan()
    return total


def main():
    log.info("Import-Watcher startet: %s (dry=%s, once=%s)", WATCH, DRY, RUN_ONCE)
    st = load_state()
    if RUN_ONCE:
        process(st)
        return
    while True:
        try:
            process(st)
        except Exception as e:
            log.exception("Fehler im Durchlauf: %s", e)
        time.sleep(POLL)


if __name__ == "__main__":
    main()
