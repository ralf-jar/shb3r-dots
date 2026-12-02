#!/usr/bin/env python3
"""Revisa el espacio libre de `/` una vez y avisa con UNA notificación al
bajar de LOW_BYTES. No vuelve a avisar hasta que el espacio libre suba
de RESET_BYTES (margen para no repetir el aviso si oscila alrededor del
umbral). Lo corre cada hora un timer transitorio de systemd --user
armado en autostart.lua (sin daemon vivo entre revisiones)."""

import json
import os
import subprocess
import sys

PROCESS_NAME = "ff-disk-check"

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(SCRIPT_DIR))
import common
from i18n import t

ROOT = "/"
GIB = 1024 ** 3
LOW_BYTES = 100 * GIB
RESET_BYTES = 110 * GIB
STATE_FILE = os.path.expanduser("~/.cache/flipfrog-disk-space.json")
POPUP = os.path.join(SCRIPT_DIR, "disk_usage_popup.py")


def load_notified():
    try:
        with open(STATE_FILE) as f:
            return bool(json.load(f).get("notified", False))
    except (OSError, ValueError):
        return False


def notify(free):
    free_text = f"{free / GIB:.0f} GB"
    try:
        result = subprocess.run(
            ["notify-send", "-u", "critical", "-a", "flipfrog", "-i", "drive-harddisk-symbolic",
             "-A", f"open={t('disco', 'ver_uso')}",
             t("disco", "poco_espacio_titulo"), t("disco", "poco_espacio_cuerpo", free=free_text)],
            capture_output=True, text=True,
        )
    except OSError:
        return
    if result.stdout.strip() == "open":
        subprocess.Popen([sys.executable, POPUP], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    common.set_process_name(PROCESS_NAME)
    st = os.statvfs(ROOT)
    free = st.f_bavail * st.f_frsize
    notified = load_notified()

    if free < LOW_BYTES and not notified:
        common.atomic_write(STATE_FILE, json.dumps({"notified": True}))
        notify(free)
    elif free > RESET_BYTES and notified:
        common.atomic_write(STATE_FILE, json.dumps({"notified": False}))


if __name__ == "__main__":
    main()
