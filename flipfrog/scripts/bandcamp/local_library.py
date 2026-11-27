"""
local_library.py
Biblioteca de archivos locales para el modo "Local" (queue_feed.LocalFeed)
-- sin GTK ni red. Cada carpeta con audio adentro (directo, no en
subcarpetas) es un ítem del catálogo, igual que un álbum de Bandcamp.

Metadatos por pista vía `ffprobe` al reproducirla (no al escanear: ~30 ms
por archivo, una biblioteca de miles tardaría segundos en listar). El
título sale del nombre de archivo, no de la etiqueta -- las descargas de
YouTube (`ytd`) traen el título completo del video y el canal como
artista. Carátula: imagen embebida (extraída con ffmpeg a
~/.cache/bandcamp-radio/local-art/) o cover/folder.jpg de la carpeta.
"""
import difflib
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor

AUDIO_EXTS = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac", ".wav", ".wma", ".webm"}
COVER_NAMES = ("cover", "folder", "front", "album")
ART_CACHE_DIR = os.path.expanduser("~/.cache/bandcamp-radio/local-art")
TAGS_CACHE = os.path.expanduser("~/.cache/bandcamp-radio/local-tags.json")
TAG_WORKERS = 8
SYNC_PROBE_MAX = 40
GENERIC_ALBUMS = {"unknown album", "unknown", "album desconocido", "desconocido", "untitled"}
URL_PREFIX = "file://"
ALL_SUFFIX = "#all"
TIMEOUT = 5
SCAN_TTL = 120
FUZZY_RATIO = 0.8

_scan_cache = {}
_scan_lock = threading.Lock()
_tags_lock = threading.Lock()
_tags_warming = False


def default_music_dir():
    try:
        out = subprocess.run(["xdg-user-dir", "MUSIC"], capture_output=True, text=True, timeout=TIMEOUT)
        path = out.stdout.strip()
        if path and os.path.isdir(path) and os.path.realpath(path) != os.path.realpath(os.path.expanduser("~")):
            return os.path.realpath(path)
    except (OSError, subprocess.TimeoutExpired):
        pass
    for name in ("Musica", "Música", "Music"):
        path = os.path.expanduser(f"~/{name}")
        if os.path.isdir(path):
            return path
    return os.path.expanduser("~")


def is_audio(name):
    return os.path.splitext(name)[1].lower() in AUDIO_EXTS and not name.startswith(".")


def list_folders(root):
    """[(ruta, [archivos ordenados])] de cada carpeta con audio directo.
    Cacheado SCAN_TTL segundos por raíz: cada filtro del popup crea un
    LocalFeed nuevo y sin caché recorría el disco en cada tecla."""
    with _scan_lock:
        hit = _scan_cache.get(root)
        if hit and time.monotonic() - hit[0] < SCAN_TTL:
            return hit[1]
        folders = _walk(root)
        _scan_cache[root] = (time.monotonic(), folders)
        return folders


def _walk(root):
    folders = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        files = sorted((f for f in filenames if is_audio(f)), key=str.lower)
        if files:
            folders.append((dirpath, [os.path.join(dirpath, f) for f in files]))
    return folders


def _probe_album(path):
    """(álbum, artista del álbum) de las etiquetas; ("", "") si no hay."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_entries", "format_tags=album,album_artist,artist", path],
            capture_output=True, text=True, timeout=TIMEOUT)
        tags = (json.loads(out.stdout or "{}").get("format") or {}).get("tags") or {}
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return "", ""
    tags = {k.lower(): (v or "").strip() for k, v in tags.items()}
    return tags.get("album", ""), tags.get("album_artist") or tags.get("artist", "")


def _read_tags_cache():
    try:
        with open(TAGS_CACHE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_tags_cache(cache):
    os.makedirs(os.path.dirname(TAGS_CACHE), exist_ok=True)
    tmp = f"{TAGS_CACHE}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(cache, f, ensure_ascii=False)
    os.replace(tmp, TAGS_CACHE)


def album_tags(files, probe_missing=True):
    """{ruta: (álbum, artista)} desde la caché en disco (clave: ruta + mtime).
    Las pistas sin caché se leen con ffprobe en paralelo; si son muchas
    (primera vez: ~10 s para ~1400 pistas) y probe_missing es "auto", se
    leen en segundo plano y este llamado devuelve solo lo ya cacheado."""
    with _tags_lock:
        cache = _read_tags_cache()
        result, missing = {}, []
        for path in files:
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            hit = cache.get(path)
            if hit and hit[0] == mtime:
                result[path] = (hit[1], hit[2])
            else:
                missing.append((path, mtime))
        if not missing:
            return result
        if probe_missing == "auto" and len(missing) > SYNC_PROBE_MAX:
            _warm_in_background(files)
            return result
        if not probe_missing:
            return result
        with ThreadPoolExecutor(TAG_WORKERS) as pool:
            for (path, mtime), (album, artist) in zip(missing, pool.map(lambda m: _probe_album(m[0]), missing)):
                cache[path] = [mtime, album, artist]
                result[path] = (album, artist)
        existing = set(files)
        cache = {p: v for p, v in cache.items() if p in existing or os.path.exists(p)}
        _write_tags_cache(cache)
        return result


def _warm_in_background(files):
    global _tags_warming
    if _tags_warming:
        return
    _tags_warming = True

    def run():
        global _tags_warming
        try:
            album_tags(files, probe_missing=True)
        finally:
            _tags_warming = False

    threading.Thread(target=run, daemon=True).start()


def group_albums(files, folders):
    """[(nombre, artista, [archivos])] de los álbumes de las etiquetas con 2+
    pistas que no coinciden exacto con una carpeta (esa ya es un ítem)."""
    tags = album_tags(files, probe_missing="auto")
    groups = {}
    for path in files:
        album, artist = tags.get(path, ("", ""))
        if not album or normalize(album) in GENERIC_ALBUMS:
            continue
        main_artist = normalize(re.split(r"[,&;/]| feat\.? | ft\.? ", artist, maxsplit=1)[0]) if artist else ""
        groups.setdefault((normalize(album), main_artist), []).append((path, album, artist))
    folder_sets = {frozenset(fs) for _, fs in folders}
    albums = []
    for entries in groups.values():
        paths = sorted((e[0] for e in entries), key=lambda p: title_from_path(p).lower())
        if len(paths) < 2 or frozenset(paths) in folder_sets:
            continue
        names = [e[1] for e in entries]
        artists = [e[2] for e in entries if e[2]]
        name = max(set(names), key=names.count)
        artist = max(set(artists), key=artists.count) if artists else ""
        albums.append((name, artist, paths))
    albums.sort(key=lambda a: (normalize(a[1]), normalize(a[0])))
    return albums


def normalize(text):
    """Minúsculas, sin acentos, puntuación como espacio."""
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def _word_match(token, words):
    for w in words:
        if w.startswith(token):
            return True
        if len(token) >= 4 and difflib.SequenceMatcher(None, token, w[:len(token) + 1]).ratio() >= FUZZY_RATIO:
            return True
    return False


def fuzzy_match(query, text):
    """Coincidencia aproximada: substring normalizado, o cada palabra de la
    búsqueda empieza (o casi, con errores de dedo) una palabra del texto."""
    q, t = normalize(query), normalize(text)
    if not q:
        return True
    if q in t or q.replace(" ", "") in t.replace(" ", ""):
        return True
    words = t.split()
    return all(_word_match(tok, words) for tok in q.split())


def title_from_path(path):
    name = os.path.basename(path)
    while os.path.splitext(name)[1].lower() in AUDIO_EXTS:
        name = os.path.splitext(name)[0]
    return name


def probe(path):
    """(artista, duración) -- (None, 0) si ffprobe falla o no está."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_entries", "format=duration:format_tags=artist,album_artist", path],
            capture_output=True, text=True, timeout=TIMEOUT)
        fmt = json.loads(out.stdout or "{}").get("format") or {}
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None, 0
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    try:
        duration = float(fmt.get("duration") or 0)
    except ValueError:
        duration = 0
    return tags.get("artist") or tags.get("album_artist"), duration


def _folder_cover(folder):
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for name in sorted(names):
        stem, ext = os.path.splitext(name)
        if stem.lower() in COVER_NAMES and ext.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            return os.path.join(folder, name)
    return None


def cover_for(path):
    """Ruta a una imagen para `path` (archivo de audio), o None. La
    extracción se cachea por ruta+mtime; un intento fallido también (archivo
    vacío), para no volver a correr ffmpeg en cada reproducción."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    key = hashlib.sha256(f"{path}\0{mtime}".encode()).hexdigest()
    cached = os.path.join(ART_CACHE_DIR, key + ".jpg")
    if os.path.exists(cached):
        return cached if os.path.getsize(cached) else _folder_cover(os.path.dirname(path))

    os.makedirs(ART_CACHE_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=key + ".", suffix=".tmp.jpg", dir=ART_CACHE_DIR)
    os.close(fd)
    try:
        subprocess.run(
            ["ffmpeg", "-v", "quiet", "-y", "-i", path, "-an", "-frames:v", "1",
             "-vf", "scale=400:400:force_original_aspect_ratio=increase,crop=400:400", tmp],
            timeout=TIMEOUT * 2)
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        if os.path.getsize(tmp):
            os.replace(tmp, cached)
            return cached
        os.remove(tmp)
    except OSError:
        pass
    if not os.path.exists(cached):
        try:
            open(cached, "wb").close()
        except OSError:
            pass
    return _folder_cover(os.path.dirname(path))


def folder_cover(files):
    """Carátula de la carpeta: cover.jpg si hay, si no la embebida de la
    primera pista que tenga una (hasta 3 intentos)."""
    if files:
        found = _folder_cover(os.path.dirname(files[0]))
        if found:
            return found
    for path in files[:3]:
        found = cover_for(path)
        if found:
            return found
    return None
