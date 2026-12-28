"""Traduce los errores de bluetoothctl/BlueZ a un mensaje entendible. Sin GTK."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))
from i18n import t

# Fragmento del error (minúsculas) -> código de i18n. Gana el primero que
# aparezca: lo específico va antes que lo genérico.
ERRORS = (
    ("no default controller", "no_adapter"),
    ("rfkill", "error_bloqueado"),
    ("error.blocked", "error_bloqueado"),
    ("key-missing", "error_clave"),
    ("page-timeout", "error_no_responde"),
    ("host is down", "error_no_responde"),
    ("connection-timeout", "error_no_responde"),
    ("connectionattemptfailed", "error_no_responde"),
    ("profile-unavailable", "error_perfil"),
    ("protocol not available", "error_perfil"),
    ("not-powered", "error_apagado"),
    ("notready", "error_apagado"),
    ("authenticationtimeout", "error_sin_confirmar"),
    ("authenticationcanceled", "error_sin_confirmar"),
    ("authenticationrejected", "error_rechazado"),
    ("authenticationfailed", "error_clave"),
    ("refused", "error_rechazado"),
    ("abort", "error_interrumpido"),
    ("canceled", "error_interrumpido"),
    ("inprogress", "error_ocupado"),
    ("busy", "error_ocupado"),
    ("alreadyexists", "error_ya_emparejado"),
    ("alreadyconnected", "error_ya_conectado"),
    ("notconnected", "error_no_conectado"),
    ("not available", "error_no_encontrado"),
    ("doesnotexist", "error_no_encontrado"),
    ("timed out", "error_tiempo"),
)


def error_code(msg):
    low = msg.lower()
    return next((code for fragment, code in ERRORS if fragment in low), None)


def error_text(msg, name=None):
    """(texto, detalle original). `name` es el dispositivo, si hay uno."""
    code = error_code(msg) or "error_desconocido"
    return t("bluetooth", code, name=name or t("bluetooth", "error_dispositivo")), msg
