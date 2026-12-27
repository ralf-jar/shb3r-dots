"""¿Hubo teclado, mouse o control desde la última consulta? Sin GTK, sin
root y sin leer qué se teclea.

Teclado/mouse/touch: el compositor avisa por ext-idle-notify-v1 cuándo
empieza y termina la actividad (cliente mínimo del protocolo de Wayland,
para no sumar una dependencia). Los controles no pasan por el compositor:
se leen de /dev/input/js*, que cualquier usuario puede leer."""

import glob
import os
import select
import socket
import struct

IDLE_MS = 1000
CONNECT_TIMEOUT = 3

BTN_GAMEPAD = 0x130
JS_EVENT = struct.Struct("IhBB")
JS_INIT = 0x80
JS_BUTTON = 0x01
# Movimiento mínimo de una palanca (de 32767): deja fuera la vibración y
# el desgaste, que mandan eventos sin que nadie toque el control.
AXIS_DELTA = 6000


class SeatActivity:
    DISPLAY, REGISTRY, SYNC, SEAT, NOTIFIER, NOTIFICATION = 1, 2, 3, 4, 5, 6

    def __init__(self):
        path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"),
                            os.environ.get("WAYLAND_DISPLAY", "wayland-1"))
        self._buf = b""
        self._globals = {}
        self._synced = False
        # Con actividad continua desde el inicio no llega ningún evento:
        # se supone activo hasta el primer "idled".
        self._active = True
        self._touched = False
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._sock.settimeout(CONNECT_TIMEOUT)
            self._sock.connect(path)
            self._setup()
        except BaseException:
            self._sock.close()
            raise

    def _send(self, obj, opcode, payload=b""):
        self._sock.sendall(struct.pack("=II", obj, (8 + len(payload)) << 16 | opcode) + payload)

    def _bind(self, interface, max_version, new_id):
        name, version = self._globals[interface]
        version = min(version, max_version)
        raw = interface.encode() + b"\0"
        self._send(self.REGISTRY, 0, struct.pack("=II", name, len(raw)) + raw
                   + b"\0" * (-len(raw) % 4) + struct.pack("=II", version, new_id))
        return version

    def _setup(self):
        self._send(self.DISPLAY, 1, struct.pack("=I", self.REGISTRY))
        self._send(self.DISPLAY, 0, struct.pack("=I", self.SYNC))
        while not self._synced:
            self._receive()
        if not {"wl_seat", "ext_idle_notifier_v1"} <= self._globals.keys():
            raise OSError("el compositor no ofrece ext-idle-notify-v1")
        self._bind("wl_seat", 1, self.SEAT)
        version = self._bind("ext_idle_notifier_v1", 2, self.NOTIFIER)
        # La v2 (opcode 2) ignora los inhibidores: un juego que evita que
        # se apague la pantalla contaría siempre como actividad.
        self._send(self.NOTIFIER, 2 if version >= 2 else 1,
                   struct.pack("=III", self.NOTIFICATION, IDLE_MS, self.SEAT))

    def _receive(self):
        chunk = self._sock.recv(65536)
        if not chunk:
            raise OSError("Wayland cerró la conexión")
        self._buf += chunk
        while len(self._buf) >= 8:
            obj, word = struct.unpack_from("=II", self._buf)
            size = word >> 16
            if len(self._buf) < size:
                break
            self._event(obj, word & 0xFFFF, self._buf[8:size])
            self._buf = self._buf[size:]

    def _event(self, obj, opcode, body):
        if obj == self.DISPLAY and opcode == 0:
            raise OSError(f"error de Wayland: {body!r}")
        if obj == self.REGISTRY and opcode == 0:
            name, length = struct.unpack_from("=II", body)
            interface = body[8:8 + length - 1].decode()
            version, = struct.unpack_from("=I", body, 8 + length + (-length % 4))
            self._globals.setdefault(interface, (name, version))
        elif obj == self.SYNC:
            self._synced = True
        elif obj == self.NOTIFICATION:
            self._active = opcode == 1
            self._touched |= self._active

    def poll(self):
        while select.select([self._sock], [], [], 0)[0]:
            self._receive()
        touched = self._touched or self._active
        self._touched = False
        return touched

    def close(self):
        self._sock.close()


def _is_gamepad(js_path):
    """Una pantalla táctil también puede crear un js*: solo cuentan los
    que tienen botones de control."""
    caps = f"/sys/class/input/{os.path.basename(js_path)}/device/capabilities/key"
    try:
        with open(caps) as f:
            words = [int(w, 16) for w in f.read().split()]
    except (OSError, ValueError):
        return False
    bits = struct.calcsize("l") * 8
    index = len(words) - 1 - BTN_GAMEPAD // bits
    return index >= 0 and bool(words[index] >> (BTN_GAMEPAD % bits) & 0xFFFF)


class GamepadActivity:
    def __init__(self):
        self._pads = {}

    def poll(self):
        """Lee lo acumulado de todos los controles, conectados o no al
        empezar. Compara contra el último valor visto en vez de contar
        eventos: si el búfer se llena, el kernel reenvía el estado actual."""
        paths = set(glob.glob("/dev/input/js*"))
        for path in self._pads.keys() - paths:
            self._drop(path)
        for path in paths - self._pads.keys():
            if _is_gamepad(path):
                try:
                    self._pads[path] = (os.open(path, os.O_RDONLY | os.O_NONBLOCK), {})
                except OSError:
                    pass
        # Lista y no any(...): hay que vaciar todos.
        return any([self._drain(path) for path in list(self._pads)])

    def _drain(self, path):
        fd, state = self._pads[path]
        moved = False
        while True:
            try:
                data = os.read(fd, JS_EVENT.size * 64)
            except BlockingIOError:
                return moved
            except OSError:
                self._drop(path)
                return moved
            if not data:
                return moved
            for _time, value, kind, number in JS_EVENT.iter_unpack(data):
                kind &= ~JS_INIT
                key = (kind, number)
                if key not in state:
                    state[key] = value
                elif abs(value - state[key]) >= (1 if kind == JS_BUTTON else AXIS_DELTA):
                    state[key] = value
                    moved = True

    def _drop(self, path):
        fd, _state = self._pads.pop(path)
        os.close(fd)

    def close(self):
        for path in list(self._pads):
            self._drop(path)


class InputActivity:
    def __init__(self):
        self._sources = (SeatActivity(), GamepadActivity())

    def poll(self):
        return any([source.poll() for source in self._sources])

    def close(self):
        for source in self._sources:
            source.close()
