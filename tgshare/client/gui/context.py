"""Contexto compartido por las vistas: núcleo, puente asyncio y textos de error (sin GTK)."""
from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from ..core import App, IgnoredUser
from ..slsk.net import LoginRejected as SlskLoginRejected
from ..telegram.source import BadCode, BadPassword, TelegramUnavailable
from .bridge import AsyncBridge

SLSK_ERRORS = {
    "INVALIDPASS": "Contraseña de Soulseek incorrecta (si ese nombre ya existe, tiene otra contraseña).",
    "INVALIDUSERNAME": "Nombre de usuario no válido para Soulseek.",
    "INVALIDVERSION": "El servidor de Soulseek rechazó la versión de este cliente.",
}


def error_text(exc: BaseException) -> str:
    """Mensaje en español para mostrar al usuario."""
    if isinstance(exc, SlskLoginRejected):
        return SLSK_ERRORS.get(exc.reason, f"Soulseek rechazó el acceso ({exc.reason}).")
    if isinstance(exc, BadCode):
        return "Código incorrecto o caducado."
    if isinstance(exc, BadPassword):
        return "Contraseña de verificación en dos pasos incorrecta."
    if isinstance(exc, TelegramUnavailable):
        return f"Sin conexión con Telegram: {exc}"
    if isinstance(exc, IgnoredUser):
        return f"Has ignorado a {exc}."
    if isinstance(exc, TimeoutError):
        return "Soulseek no responde."
    if isinstance(exc, ConnectionError):
        return "Sin conexión con Soulseek."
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

    def on_coalesced(self, event_type: type, handler: Callable[[Any], None], key: Callable[[Any], Any],
                     interval: float = 0.15) -> None:
        self.bridge.on_coalesced(self.app.bus, event_type, handler, key, interval)
