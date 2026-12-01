#!/usr/bin/env python3
"""Vigilante de alarmas -- corre como hilo de core/ff_core.py, sondea
alarms.json cada ~20s y dispara notificación crítica + sonido cuando
coincide hora/minuto (y día de semana, si la alarma es recurrente).

`last_fired` (fecha ISO) es el guardia anti-repetición -- sin esto
sonaría varias veces dentro del mismo minuto de polling, y una
recurrente volvería a sonar apenas cambia el minuto otra vez ese mismo
día. Se persiste en alarms.json (dos escritores, ver alarms_store.py).

Sin chequeo de workspace "gaming" a propósito -- a diferencia de los
toggles que reinician Hyprland/Waybar, esto no dispara ningún reload;
es justo el tipo de aviso que el usuario quiere aunque esté jugando."""

import os
import subprocess
import sys
import threading
import time
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(SCRIPT_DIR, ".."))
from i18n import t

import alarms_store

POLL_SECONDS = 20
SOUND_FILE = "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"
SOUND_REPEATS = 3
SOUND_GAP = 1.2
SHUTDOWN_GRACE = 60
POWEROFF_CMD = ["systemctl", "poweroff"]

def _fire(alarm):
    titulo = t("alarmas", "notif_titulo")
    cuerpo = alarm.get("label") or t("alarmas", "notif_cuerpo_default")
    subprocess.run(
        ["notify-send", "-a", "Waybar", "-u", "critical", "-i", "alarm-clock-symbolic", titulo, cuerpo],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if os.path.exists(SOUND_FILE):
        for i in range(SOUND_REPEATS):
            subprocess.Popen(["pw-play", SOUND_FILE], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if i < SOUND_REPEATS - 1:
                time.sleep(SOUND_GAP)


def _alarm_still_armed(alarm_id):
    alarm = next((a for a in alarms_store.load_alarms() if a["id"] == alarm_id), None)
    return bool(alarm and alarm.get("enabled") and alarm.get("shutdown"))


def _finish_one_time(alarm_id):
    alarms = alarms_store.load_alarms()
    for a in alarms:
        if a["id"] == alarm_id and not a.get("days"):
            a["enabled"] = False
            alarms_store.save_alarms(alarms)
            return


def _shutdown_countdown(alarm_id, stop):
    """Apagado con margen: la alarma sigue `enabled` durante la cuenta
    (también las de una vez), así apagarla o borrarla en el popup cancela.
    El botón de la notificación también cancela."""
    proc = subprocess.Popen(
        ["notify-send", "-a", "Waybar", "-u", "critical", "-i", "system-shutdown-symbolic",
         "-p", "-t", str(SHUTDOWN_GRACE * 1000),
         "-A", "cancel=" + t("alarmas", "cancelar_apagado"),
         t("alarmas", "apagado_titulo"), t("alarmas", "apagado_cuerpo", segundos=SHUTDOWN_GRACE)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    notif_id = proc.stdout.readline().strip()
    action = []
    threading.Thread(target=lambda: action.append(proc.stdout.read()), daemon=True).start()

    deadline = time.monotonic() + SHUTDOWN_GRACE
    canceled = False
    while time.monotonic() < deadline:
        if stop.wait(1):
            canceled = True
            break
        if action and "cancel" in action[0]:
            canceled = True
            break
        if not _alarm_still_armed(alarm_id):
            canceled = True
            break

    if proc.poll() is None:
        proc.terminate()
    _finish_one_time(alarm_id)
    if canceled:
        cmd = ["notify-send", "-a", "Waybar", "-i", "system-shutdown-symbolic", t("alarmas", "apagado_cancelado")]
        if notif_id.isdigit():
            cmd[1:1] = ["-r", notif_id]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        return
    subprocess.run(POWEROFF_CMD, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)


def check_alarms(stop=None):
    now = datetime.now()
    today = now.date().isoformat()
    alarms = alarms_store.load_alarms()
    changed = False
    for alarm in alarms:
        if not alarm.get("enabled"):
            continue
        if alarm.get("last_fired") == today:
            continue
        if now.hour != alarm.get("hour") or now.minute != alarm.get("minute"):
            continue
        days = alarm.get("days") or []
        if days and now.weekday() not in days:
            continue
        _fire(alarm)
        alarm["last_fired"] = today
        if alarm.get("shutdown") and stop is not None:
            threading.Thread(target=_shutdown_countdown, args=(alarm["id"], stop), daemon=True).start()
        elif not days:
            alarm["enabled"] = False
        changed = True
    if changed:
        alarms_store.save_alarms(alarms)


def run(stop):
    while not stop.is_set():
        check_alarms(stop)
        stop.wait(POLL_SECONDS)
