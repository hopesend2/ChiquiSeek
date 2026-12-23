"""Recuerda la contraseña de Soulseek entre arranques, sin dejarla nunca en claro en el disco.

En Windows se cifra con DPAPI: solo la descifra el mismo usuario en el mismo equipo. En otros sistemas no
hay almacén implementado (`available()` es False) y la aplicación la pide en cada arranque.
"""
from __future__ import annotations

import ctypes
import json
import logging
import sys

from .config import Paths

log = logging.getLogger(__name__)

_ENTROPY = b"ChiquiSeek/soulseek"  # separa estos datos de los de otros programas; no es un secreto
_UI_FORBIDDEN = 0x1


def available() -> bool:
    return sys.platform == "win32"


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(function: str, data: bytes) -> bytes:
    def blob(raw: bytes) -> _Blob:
        return _Blob(len(raw), ctypes.cast(ctypes.create_string_buffer(raw, len(raw)),
                                           ctypes.POINTER(ctypes.c_char)))

    fn = getattr(ctypes.WinDLL("crypt32", use_last_error=True), function)
    fn.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob), ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Blob)]
    fn.restype = ctypes.c_int
    source, entropy, out = blob(data), blob(_ENTROPY), _Blob()
    if not fn(source, None, entropy, None, None, _UI_FORBIDDEN, out):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes, free.restype = [ctypes.c_void_p], ctypes.c_void_p
        free(ctypes.cast(out.data, ctypes.c_void_p))


def save_password(paths: Paths, username: str, password: str) -> bool:
    """Guarda la contraseña de `username` (sustituye a la anterior). False si no se pudo."""
    if not available():
        return False
    try:
        raw = _dpapi("CryptProtectData", json.dumps([username, password]).encode("utf-8"))
        tmp = paths.credentials.with_suffix(".tmp")
        tmp.write_bytes(raw)
        tmp.replace(paths.credentials)
        return True
    except OSError as e:  # recordarla es una comodidad: no debe impedir entrar
        log.warning("no se pudo recordar la contraseña de Soulseek (%s)", type(e).__name__)
        return False


def load_password(paths: Paths, username: str) -> str | None:
    """La contraseña guardada de `username`, o None si no hay, es de otro usuario o no se puede descifrar."""
    if not available() or not username:
        return None
    try:
        user, saved = json.loads(_dpapi("CryptUnprotectData", paths.credentials.read_bytes()))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as e:  # copiada de otro equipo o dañada
        log.warning("no se pudo leer la contraseña guardada de Soulseek (%s)", type(e).__name__)
        return None
    return saved if user == username else None


def forget_password(paths: Paths) -> None:
    try:
        paths.credentials.unlink(missing_ok=True)
    except OSError:
        log.warning("no se pudo borrar la contraseña guardada de Soulseek")
