#!/usr/bin/env python3
"""Fondo de pantalla sin waypaper: awww para imágenes (y gif), mpvpaper
para video. El fondo activo vive en themer/wallpaper.json, ruta con `~`
(mismo formato que el comentario `/* wallpaper: */` de los .theme).

    wallpaper.py set <ruta>    aplica y guarda
    wallpaper.py set --hint <ruta>   igual, y avisa que SUPER+R lo ajusta
                               (acción de Thunar; máx. una vez cada 10 min)
    wallpaper.py restore       reaplica el guardado (autostart)
    wallpaper.py current       imprime la ruta guardada, con `~`
    wallpaper.py freeze|thaw   fondo fijo mientras hay juego o modo cine
                               (hypr/config/gaming-mode.lua)

Cada archivo puede tener un ajuste por monitor (recorte, ajustar, doble
capa con desenfoque...) en wallpaper-fit.json, ver wallpaper_fit.py; sin
ajuste, rellenar centrado como siempre.

Con un juego abierto o en modo cine el fondo queda fijo: un video se
muestra como un frame, un gif pausado. `set` respeta eso (cambiar de tema
a media partida pone el fondo nuevo ya congelado) y `thaw` reanuda el
fondo guardado en ese momento, no el que había al congelar.
"""

import hashlib
import json
import os
import subprocess
import sys
import time

THEMER_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(THEMER_DIR, "..", "scripts"))
import common
import wallpaper_fit

STATE_FILE = os.path.join(THEMER_DIR, "wallpaper.json")
VIDEO_EXTS = {"mp4", "webm", "mkv", "mov", "m4v", "avi"}
DEMO_WALLPAPER = os.path.join(THEMER_DIR, "wallpaperdemo", "aishot-2062.jpg")

# Mismas opciones que tenía waypaper/config.ini (fill = fill, transición random).
AWWW_BASE = [
    "--resize", "crop",
    "--fill-color", "ffffff",
    "--filter", "Lanczos3",
]
AWWW_OPTIONS = AWWW_BASE + [
    "--transition-type", "random",
    "--transition-step", "63",
    "--transition-angle", "0",
    "--transition-duration", "2",
    "--transition-fps", "60",
]
MPV_OPTIONS = "no-audio loop panscan=1.0"

# Mismos nombres que FREEZE_WORKSPACES en hypr/config/gaming-mode.lua.
FREEZE_WORKSPACES = {"gaming", "🎬"}
FROZEN_MARKER = "/tmp/flipfrog-wallpaper-frozen"
FROZEN_FRAME = "/tmp/flipfrog-wallpaper-frame.png"
# Primer frame de cada video de fondo: al iniciar sesión se pinta al
# instante con awww mientras mpvpaper carga el video encima.
FRAME_CACHE = os.path.expanduser("~/.cache/flipfrog-wallpaper-frames")
HINT_STAMP = os.path.expanduser("~/.cache/flipfrog-wallpaper-hint")
HINT_INTERVAL = 600


def _collapse_home(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def current_path(expand=True):
    """Ruta del fondo activo, o None si nunca se guardó uno."""
    try:
        with open(STATE_FILE) as f:
            path = json.load(f).get("path")
    except (FileNotFoundError, ValueError):
        return None
    if not path:
        return None
    return os.path.expanduser(path) if expand else path


def is_video(path):
    return os.path.splitext(path)[1].lstrip(".").lower() in VIDEO_EXTS


def is_gif(path):
    return path.lower().endswith(".gif")


def _alive(name):
    # -r sin Z: un zombie que su padre no recogió no cuenta como vivo.
    return subprocess.run(["pgrep", "-r", "D,R,S,T", "-x", name],
                          stdout=subprocess.DEVNULL).returncode == 0


def kill_mpvpaper():
    """pkill no espera: sin esta espera el video viejo queda encima del
    fondo nuevo."""
    if not _alive("mpvpaper"):
        return
    subprocess.run(["pkill", "-x", "mpvpaper"])
    for _ in range(20):
        if not _alive("mpvpaper"):
            return
        time.sleep(0.1)
    subprocess.run(["pkill", "-9", "-x", "mpvpaper"])


def ensure_awww_daemon():
    if subprocess.run(["awww", "query"], capture_output=True).returncode == 0:
        return
    if not _alive("awww-daemon"):
        subprocess.Popen(["awww-daemon"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(30):
        if subprocess.run(["awww", "query"], capture_output=True).returncode == 0:
            return
        time.sleep(0.1)


def show_video(path):
    """Con ajuste (wallpaper_fit.py) un mpvpaper por salida, con el
    recorte/desenfoque como filtro de mpv."""
    targets = []
    for m, s, src in wallpaper_fit.plan(path):
        ready = s and wallpaper_fit.prerendered(path, s, m["width"], m["height"])
        if ready:
            targets.append((m["name"], MPV_OPTIONS, ready))
        elif s:
            targets.append((m["name"], MPV_OPTIONS + " " + wallpaper_fit.mpv_vf(s, src, m["width"], m["height"]), path))
        else:
            targets.append((m["name"], MPV_OPTIONS, path))
    for output, options, video in targets or [("*", MPV_OPTIONS, path)]:
        subprocess.Popen(["mpvpaper", "--fork", "-o", options, output, video],
                         start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wallpaper_fit.start_encode(path)


def fitted_jobs(path, source):
    """[(salida o None = todas, imagen)] de `source` (el propio fondo, o un
    frame si `path` es video) con el ajuste guardado para `path`."""
    plan = wallpaper_fit.plan(path)
    if not plan:
        return [(None, source)]
    return [(m["name"], (wallpaper_fit.render(source, s, m["width"], m["height"]) if s else None) or source)
            for m, s, _src in plan]


def show_jobs(jobs, options):
    for output, image in jobs:
        out = ["-o", output] if output else []
        subprocess.run(["awww", "img", *out, image, *options], check=False)


def show_fitted(path, source, options):
    """Se renderiza cada salida antes de mandar nada a awww, así la
    transición arranca igual en todas."""
    show_jobs(fitted_jobs(path, source), options)


def show_image(path):
    show_fitted(path, path, AWWW_OPTIONS)


def show_image_now(path, source=None):
    show_fitted(path, source or path, AWWW_BASE + ["--transition-type", "none"])


def _frame_path(path):
    key = f"{path}:{os.path.getmtime(path)}".encode()
    return os.path.join(FRAME_CACHE, hashlib.sha1(key).hexdigest() + ".png")


def first_frame(path):
    """Primer cuadro del video (el que mpvpaper muestra al arrancar), en caché."""
    frame = _frame_path(path)
    if not os.path.isfile(frame):
        os.makedirs(FRAME_CACHE, exist_ok=True)
        try:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-frames:v", "1", frame],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return frame if os.path.isfile(frame) else None


def apply(path):
    """Muestra `path` sin guardarlo. Todo se prepara antes de quitar el
    fondo anterior: un video deja su primer cuadro ya ajustado en awww
    debajo, así mientras carga mpvpaper no se ve el fondo de antes."""
    ensure_awww_daemon()
    if is_video(path):
        frame = first_frame(path)
        if frame:
            show_jobs(fitted_jobs(path, frame), AWWW_BASE + ["--transition-type", "none"])
        kill_mpvpaper()
        show_video(path)
    else:
        jobs = fitted_jobs(path, path)
        kill_mpvpaper()
        show_jobs(jobs, AWWW_OPTIONS)


def freeze_active():
    try:
        out = subprocess.run(["hyprctl", "workspaces", "-j"], capture_output=True,
                             text=True, timeout=2).stdout
        return any(w.get("name") in FREEZE_WORKSPACES for w in json.loads(out))
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False


def show_frozen(path):
    """Video → un frame como imagen; gif → sin transición y pausado
    (pausar a media transición lo dejaría congelado a medias)."""
    kill_mpvpaper()
    ensure_awww_daemon()
    # Pausado, awww acepta el `img` pero no avanza la transición: el
    # fondo nuevo nunca se veía (el gif de antes queda pausado por freeze).
    subprocess.run(["awww", "unpause"], check=False)
    if is_video(path):
        subprocess.run(["ffmpegthumbnailer", "-i", path, "-o", FROZEN_FRAME, "-s", "0"], check=False)
        show_fitted(path, FROZEN_FRAME, AWWW_BASE)
    elif is_gif(path):
        show_image_now(path)
        subprocess.run(["awww", "pause"], check=False)
    else:
        show_image(path)


def freeze():
    path = current_path()
    if path and is_video(path) and os.path.isfile(path):
        show_frozen(path)
    elif path and is_gif(path):
        subprocess.run(["awww", "pause"], check=False)
    open(FROZEN_MARKER, "w").close()


def thaw():
    if os.path.exists(FROZEN_MARKER):
        os.remove(FROZEN_MARKER)
    path = current_path()
    if path and is_video(path) and os.path.isfile(path):
        apply(path)
    else:
        subprocess.run(["awww", "unpause"], check=False)


def set_wallpaper(path):
    path = os.path.expanduser(path)
    if not os.path.isfile(path):
        # Tema copiado de otra máquina sin su fondo.
        path = DEMO_WALLPAPER
    (show_frozen if freeze_active() else apply)(path)
    common.atomic_write(STATE_FILE, json.dumps({"path": _collapse_home(path)}) + "\n")


def restore():
    """Al iniciar sesión: sin transición, y un video arranca con su frame
    en caché para que no se vea el fondo vacío mientras carga mpvpaper."""
    path = current_path()
    if path and not os.path.isfile(path):
        path = DEMO_WALLPAPER
    ensure_awww_daemon()
    if not path:
        return
    if is_video(path):
        apply(path)
    else:
        show_image_now(path)


def adjust_hint():
    """Aviso de que SUPER+R ajusta el fondo (solo la acción de Thunar, con
    --hint; no la rotación ni los temas). Una vez cada HINT_INTERVAL: quien
    prueba varios fondos seguidos no lo ve en cada uno."""
    try:
        if time.time() - os.path.getmtime(HINT_STAMP) < HINT_INTERVAL:
            return
    except OSError:
        pass
    from i18n import t
    os.makedirs(os.path.dirname(HINT_STAMP), exist_ok=True)
    open(HINT_STAMP, "w").close()
    subprocess.run(["notify-send", "-a", "flipfrog", "-i", "preferences-desktop-wallpaper",
                    t("fondo", "aviso_titulo"), t("fondo", "aviso_ajustar")], check=False)


def main():
    args = sys.argv[1:]
    if args[:1] == ["set"] and len(args) == 3 and args[1] == "--hint":
        set_wallpaper(args[2])
        adjust_hint()
    elif args[:1] == ["set"] and len(args) == 2:
        set_wallpaper(args[1])
    elif args == ["restore"]:
        restore()
    elif args == ["current"]:
        print(current_path(expand=False) or "")
    elif args == ["freeze"]:
        freeze()
    elif args == ["thaw"]:
        thaw()
    else:
        sys.exit("uso: wallpaper.py set [--hint] <ruta> | restore | current | freeze | thaw")


if __name__ == "__main__":
    main()
