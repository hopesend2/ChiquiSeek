"""Contexto compartido por las vistas: núcleo, puente asyncio y textos de error (sin GTK)."""
from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from ..core import App, InsecureHubUrl
from ..net.connector import ConnectFailed, PeerOffline
from ..net.hub_client import LoginRejected
from ..slsk.net import LoginRejected as SlskLoginRejected
from ..telegram.source import BadCode, BadPassword, TelegramUnavailable
from ..transfers.downloads import IgnoredUser
from .bridge import AsyncBridge

LOGIN_ERRORS = {
    "bad_credentials": "Usuario o contraseña incorrectos.",
    "taken": "Ese nombre de usuario ya existe (con otra contraseña).",
    "invalid_name": "Nombre no válido: 3–24 caracteres entre letras, números, «_», «.» y «-».",
    "banned": "Este usuario ha sido expulsado de la red.",
    "version": "Esta versión de ChiquiSeek es demasiado antigua o nueva para el hub.",
}
HUB_ERRORS = {
    "rate_limit": "Demasiadas peticiones; espera un momento.",
    "user_offline": "Ese usuario no está conectado.",
    "relay_disabled": "El hub no permite el relé de transferencias.",
    "bad_listing": "La lista de archivos recibida no es válida.",
}


SLSK_ERRORS = {
    "INVALIDPASS": "Contraseña de Soulseek incorrecta (si ese nombre ya existe, tiene otra contraseña).",
    "INVALIDUSERNAME": "Nombre de usuario no válido para Soulseek.",
    "INVALIDVERSION": "El servidor de Soulseek rechazó la versión de este cliente.",
}


def error_text(exc: BaseException) -> str:
    """Mensaje en español para mostrar al usuario."""
    if isinstance(exc, SlskLoginRejected):
        return SLSK_ERRORS.get(exc.reason, f"Soulseek rechazó el acceso ({exc.reason}).")
    if isinstance(exc, LoginRejected):
        return LOGIN_ERRORS.get(exc.reason, f"El hub rechazó el acceso ({exc.reason}).")
    if isinstance(exc, BadCode):
        return "Código incorrecto o caducado."
    if isinstance(exc, BadPassword):
        return "Contraseña de verificación en dos pasos incorrecta."
    if isinstance(exc, TelegramUnavailable):
        return f"Sin conexión con Telegram: {exc}"
    if isinstance(exc, PeerOffline):
        return f"{exc} no está conectado."
    if isinstance(exc, ConnectFailed):
        return "No se pudo conectar con ese usuario."
    if isinstance(exc, IgnoredUser):
        return f"Has ignorado a {exc}."
    if isinstance(exc, InsecureHubUrl):
        return str(exc)
    if isinstance(exc, TimeoutError):
        return "El hub no responde (¿URL correcta y hub en marcha?)."
    if isinstance(exc, ConnectionError):
        return "Sin conexión con el hub."
    if isinstance(exc, OSError):
        return f"No se pudo conectar: {exc}"
    return f"Error inesperado: {exc}"


@dataclass
class GuiContext:
    app: App
    bridge: AsyncBridge
    toast: Callable[[str], None] = lambda _msg: None

    def run(self, coro: Coroutine, ok: Callable[[Any], None] | None = None,
            err: Callable[[BaseException], None] | None = None) -> None:
        """Lanza `coro` en el hilo asyncio; `ok`/`err` se llaman en el hilo de la GUI.

        Sin `err`, el error se muestra como aviso."""
        self.bridge.submit(coro, ok, err or (lambda e: self.toast(error_text(e))))

    def on(self, event_type: type, handler: Callable[[Any], None]) -> None:
        self.bridge.on(self.app.bus, event_type, handler)
