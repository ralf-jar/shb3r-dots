"""
wifi_state.py
Lectura de estado Wifi para la sección "Wifi" de la pestaña "Red" del
dashboard -- todo vía `nmcli`, sin privilegios (mismo criterio que
network_info.py). wifi_actions.py hace los cambios.
"""

import os
import subprocess

TIMEOUT = 4

# Redes ocultas de la lista, un SSID por línea (editable a mano). Una
# red oculta con perfil guardado además no se conecta sola.
HIDDEN_FILE = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "..", "..", "..", "waybar", "wifi-hidden.txt")
HIDDEN_HEADER = (
    "# Redes Wifi ocultas en la pestaña \"Red\" del panel, un nombre (SSID) por línea.\n"
    "# Las que tengan contraseña guardada tampoco se conectan solas.\n"
    "# Al quitar una a mano vuelve a la lista, pero la conexión automática\n"
    "# solo regresa al mostrarla desde el panel (o con nmcli).\n"
)


def load_hidden():
    try:
        with open(HIDDEN_FILE, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return set()
    return {l.strip() for l in lines if l.strip() and not l.lstrip().startswith("#")}


def _unescape(value):
    return value.replace("\\:", ":").replace("\\\\", "\\")


def wifi_device():
    """Primer dispositivo TYPE=wifi que reporte nmcli -- no se hardcodea
    el nombre (wlan0 en esta máquina) por si cambia."""
    try:
        result = subprocess.run(
            ["nmcli", "-t", "-f", "DEVICE,TYPE", "device", "status"],
            capture_output=True, text=True, timeout=TIMEOUT,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None
    for line in result.stdout.splitlines():
        parts = line.split(":")
        if len(parts) == 2 and parts[1] == "wifi":
            return parts[0]
    return None


def radio_enabled():
    try:
        result = subprocess.run(
            ["nmcli", "radio", "wifi"], capture_output=True, text=True, timeout=TIMEOUT,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False
    return result.stdout.strip() == "enabled"


def saved_networks():
    """{ssid: uuid} de los perfiles Wifi que NetworkManager ya tiene
    guardados (con su contraseña)."""
    return {ssid: uuid for ssid, uuid, _auto in saved_profiles()}


def saved_profiles():
    """[(ssid, uuid, autoconnect)] de los perfiles Wifi guardados."""
    try:
        r = subprocess.run(
            ["nmcli", "-t", "-f", "UUID,TYPE", "connection", "show"],
            capture_output=True, text=True, timeout=TIMEOUT,
        )
        uuids = [l.split(":")[0] for l in r.stdout.splitlines()
                 if l.endswith(":802-11-wireless")]
        if not uuids:
            return []
        r = subprocess.run(
            ["nmcli", "-g", "802-11-wireless.ssid,connection.autoconnect",
             "connection", "show", *uuids],
            capture_output=True, text=True, timeout=TIMEOUT,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []
    # Un campo por línea, un bloque por perfil separado por línea vacía.
    blocks = [b.split("\n") for b in r.stdout.strip().split("\n\n")]
    if len(blocks) != len(uuids) or any(len(b) != 2 for b in blocks):
        return []
    return [(_unescape(ssid), uuid, auto == "yes")
            for (ssid, auto), uuid in zip(blocks, uuids)]


def _sync_hidden_autoconnect(profiles, hidden):
    """Una red agregada a mano al archivo de ocultas también deja de
    conectarse sola, sin tener que pasar por el panel."""
    for ssid, uuid, auto in profiles:
        if auto and ssid in hidden:
            try:
                subprocess.run(
                    ["nmcli", "connection", "modify", uuid, "connection.autoconnect", "no"],
                    capture_output=True, timeout=TIMEOUT,
                )
            except subprocess.TimeoutExpired:
                pass


def list_networks():
    """Una entrada por SSID (la señal más fuerte si se repite, ej. mesh).
    Redes abiertas (sin SECURITY) quedan afuera por completo -- pedido
    explícito del usuario, no debería ser un click conectarse a una red
    pública sin cifrado."""
    if not radio_enabled():
        return []
    try:
        result = subprocess.run(
            ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY,IN-USE", "device", "wifi", "list"],
            capture_output=True, text=True, timeout=TIMEOUT,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []

    profiles = saved_profiles()
    hidden = load_hidden()
    _sync_hidden_autoconnect(profiles, hidden)
    saved = {ssid: uuid for ssid, uuid, _auto in profiles}
    by_ssid = {}
    for line in result.stdout.splitlines():
        parts = line.split(":")
        if len(parts) < 4:
            continue
        ssid, signal, security, in_use = parts[0], parts[1], parts[2], parts[3]
        if not ssid:
            continue  # red oculta sin nombre -- no hay con qué mostrarla
        if not security:
            continue  # red abierta/pública -- nunca se muestra
        try:
            signal = int(signal)
        except ValueError:
            signal = 0
        existing = by_ssid.get(ssid)
        if existing is None or signal > existing["signal"]:
            by_ssid[ssid] = {
                "ssid": ssid,
                "signal": signal,
                "secured": bool(security),
                "connected": in_use == "*",
                "saved": saved.get(ssid),
                "hidden": ssid in hidden,
            }
    return sorted(by_ssid.values(), key=lambda e: (not e["connected"], -e["signal"]))
