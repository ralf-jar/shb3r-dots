"""Mide el tiempo de juego (hilo de core/ff_core.py). Dos medidas:

- abierto: existe una ventana del juego, aunque nadie lo toque.
- jugado: el juego está al frente Y hay teclado, mouse o control en uso.
  Una pausa entre dos usos cuenta si dura hasta IDLE_LIMIT; una más larga
  no cuenta nada, ni siquiera su primer minuto.

Con el registro apagado o sin juego abierto solo revisa cada IDLE_POLL
segundos. Los tiempos usan el reloj monotónico: la PC suspendida no
cuenta."""

import datetime
import glob
import json
import os
import re
import socket
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(SCRIPT_DIR, "..", "launcher"))
import launcher_store
import playtime_store
from input_activity import InputActivity

TICK = 1
IDLE_POLL = 5
IDLE_LIMIT = 60
SAVE_EVERY = 15
REQUEST_TIMEOUT = 2

STEAM_DIR = os.path.expanduser("~/.local/share/Steam")
STEAM_CLASS = re.compile(r"^steam_app_([1-9]\d*)$")
GAME_CLASS = re.compile(r"^(steam_app.*|gamescope)$")
# Todos los juegos de fuera de Steam comparten estas clases: se
# distinguen por el título.
GENERIC_CLASS = re.compile(r"^(steam_app_(0|default)|gamescope|)$")
# Una sola clave para todas las versiones: la clase vieja trae el número.
MINECRAFT_CLASS = re.compile(r"^(com\.mojang\.minecraft|minecraft\*?( \d.*)?)$", re.I)
# Variables que Heroic, Lutris, Faugus (umu) y Prism le ponen al juego.
LAUNCHER_ENV = re.compile(rb"(?:^|\0)(?:HEROIC_APP_NAME|LUTRIS_GAME_UUID|UMU_ID|INST_ID)=[^\0]")
STEAM_ENV = re.compile(rb"(?:^|\0)SteamAppId=([1-9]\d*)(?:\0|$)")
APP_DIRS = ("/usr/share/applications", os.path.expanduser("~/.local/share/applications"))
APPS_TTL = 300
# Launchers y apps que pueden parecer un juego (categoría "Game" en su
# .desktop, o abiertas en el workspace "gaming") sin serlo.
NOT_A_GAME = re.compile(
    r"^(steam|steamwebhelper|heroic|com\.heroicgameslauncher\..*|modrinth.*|.*faugus-launcher|xodus-nexus"
    r"|.*goverlay|lutris|net\.lutris\..*|.*prismlauncher.*|minecraft-launcher"
    r"|kitty|thunar|brave.*|firefox.*|zen.*|chromium.*|google-chrome.*|vesktop|discord.*|zapfast"
    r"|com\.obsproject\.studio|obs|vlc|mpv|flipfrog-.*)$", re.I)


def _request_json(what):
    runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    path = os.path.join(runtime, "hypr", os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", ""), ".socket.sock")
    chunks = []
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(REQUEST_TIMEOUT)
            sock.connect(path)
            sock.sendall(b"j/" + what.encode())
            while chunk := sock.recv(65536):
                chunks.append(chunk)
        return json.loads(b"".join(chunks).decode(errors="replace"))
    except (OSError, ValueError):
        return None


class GameFinder:
    def __init__(self):
        self._envs = {}
        self._names = {}
        self._game_classes = set()
        self._classes_read = None

    def _env(self, pid):
        """(appid de Steam o None, ¿lo abrió otro launcher?). El entorno
        identifica a los juegos cuya ventana no dice nada."""
        if pid not in self._envs:
            try:
                with open(f"/proc/{pid}/environ", "rb") as f:
                    env = f.read()
            except OSError:
                env = b""
            m = STEAM_ENV.search(env)
            self._envs[pid] = (m.group(1).decode() if m else None, bool(LAUNCHER_ENV.search(env)))
        return self._envs[pid]

    def _is_game_class(self, cls):
        """¿Es la clase de una app con categoría "Game" en su .desktop, o
        puesta en "Juegos" en el launcher?"""
        now = time.monotonic()
        if self._classes_read is None or now - self._classes_read > APPS_TTL:
            self._game_classes = self._read_game_classes()
            self._classes_read = now
        return cls.lower() in self._game_classes

    @staticmethod
    def _read_game_classes():
        classes = set()
        for path in (p for d in APP_DIRS for p in glob.glob(os.path.join(d, "*.desktop"))):
            try:
                with open(path, encoding="utf-8", errors="ignore") as f:
                    text = f.read()
            except OSError:
                continue
            desktop_id = os.path.basename(path)
            if not (re.search(r"^Categories=(?:.*;)?Game(?:;|$)", text, re.M)
                    or launcher_store.is_game(desktop_id)):
                continue
            classes.add(desktop_id.removesuffix(".desktop").lower())
            m = re.search(r"^StartupWMClass=(.+)$", text, re.M)
            if m:
                classes.add(m.group(1).strip().lower())
        return classes

    def _steam_name(self, appid):
        if appid not in self._names:
            self._names[appid] = self._read_steam_name(appid)
        return self._names[appid]

    @staticmethod
    def _read_steam_name(appid):
        try:
            with open(os.path.join(STEAM_DIR, "steamapps", "libraryfolders.vdf"), encoding="utf-8") as f:
                libraries = re.findall(r'"path"\s+"([^"]+)"', f.read())
        except OSError:
            libraries = []
        for library in libraries or [STEAM_DIR]:
            try:
                with open(os.path.join(library, "steamapps", f"appmanifest_{appid}.acf"),
                          encoding="utf-8", errors="ignore") as f:
                    m = re.search(r'"name"\s+"([^"]+)"', f.read())
            except OSError:
                continue
            if m:
                return m.group(1)
        return None

    def identify(self, client):
        """(clave, nombre) del juego de esa ventana, o None."""
        cls = client.get("class") or ""
        title = client.get("initialTitle") or client.get("title") or ""
        if NOT_A_GAME.match(cls):
            return None
        if MINECRAFT_CLASS.match(cls):
            return "class:minecraft", "Minecraft"
        m = STEAM_CLASS.match(cls)
        env_appid, from_launcher = self._env(client.get("pid"))
        appid = m.group(1) if m else env_appid
        if appid:
            return f"steam:{appid}", self._steam_name(appid) or title or cls
        if not (GAME_CLASS.match(cls) or from_launcher or self._is_game_class(cls)
                or client.get("contentType") == "game"
                or (client.get("workspace") or {}).get("name") == "gaming"):
            return None
        if GENERIC_CLASS.match(cls):
            return (f"title:{title}", title) if title else None
        return f"class:{cls}", title or cls

    def find(self, clients):
        """{address: (clave, nombre)} de los juegos abiertos."""
        pids = {c.get("pid") for c in clients}
        self._envs = {pid: env for pid, env in self._envs.items() if pid in pids}
        return {c["address"]: game for c in clients if (game := self.identify(c))}


class PlayClock:
    """Decide qué segundos con el juego al frente fueron jugados."""

    def __init__(self, commit):
        self._commit = commit
        self._key = None
        self._pending = {}
        self._idle = 0

    def tick(self, key, active, day, dt):
        if key != self._key:
            self.flush(active)
            self._key = key
        if key is None:
            return
        if active:
            self._idle = 0
        else:
            self._idle += dt
            if self._idle > IDLE_LIMIT:
                self._pending.clear()
                return
        self._pending[day] = self._pending.get(day, 0) + dt
        if active:
            self.flush(True)

    def flush(self, active):
        if active:
            for day, seconds in self._pending.items():
                self._commit(day, self._key, seconds)
        self._pending.clear()
        self._idle = 0


class Recorder:
    def __init__(self):
        self.days = playtime_store.load_days_for_update()

    def _day(self, day):
        return self.days.setdefault(day, {"open": 0, "played": 0, "games": {}})

    def add_open(self, day, games, seconds):
        entry = self._day(day)
        entry["open"] = round(entry["open"] + seconds, 1)
        for key, name in games.items():
            game = entry["games"].setdefault(key, {"name": name, "open": 0, "played": 0})
            game["name"] = name
            game["open"] = round(game["open"] + seconds, 1)

    def add_played(self, day, key, seconds):
        entry = self._day(day)
        entry["played"] = round(entry["played"] + seconds, 1)
        game = entry["games"].setdefault(key, {"name": key.split(":", 1)[1], "open": 0, "played": 0})
        game["played"] = round(game["played"] + seconds, 1)

    def save(self):
        playtime_store.save_days(self.days)


def _record(stop, finder):
    """Desde que aparece un juego hasta que se cierra el último."""
    recorder = Recorder()
    clock = PlayClock(recorder.add_played)
    activity = InputActivity()
    last = last_save = time.monotonic()
    try:
        while not stop.wait(TICK):
            clients = _request_json("clients")
            if clients is None:
                continue
            games = finder.find(clients)
            if not games or not playtime_store.enabled():
                return
            now = time.monotonic()
            dt, last = now - last, now
            day = datetime.date.today().isoformat()
            focused = games.get((_request_json("activewindow") or {}).get("address"))

            recorder.add_open(day, dict(games.values()), dt)
            clock.tick(focused and focused[0], activity.poll(), day, dt)
            if now - last_save >= SAVE_EVERY:
                recorder.save()
                last_save = now
    finally:
        recorder.save()
        activity.close()


def run(stop):
    finder = GameFinder()
    while not stop.is_set():
        if playtime_store.enabled() and finder.find(_request_json("clients") or []):
            _record(stop, finder)
        stop.wait(IDLE_POLL)
