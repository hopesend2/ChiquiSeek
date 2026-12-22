"""Contexto compartido por las vistas: núcleo, puente asyncio y textos de error (sin GTK)."""
from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from ...common.i18n import _
from ..core import App, IgnoredUser
from ..slsk.net import LoginRejected as SlskLoginRejected
from ..telegram.source import BadCode, BadPassword, TelegramUnavailable
from .bridge import AsyncBridge


def slsk_error(reason: str) -> str:
    """Texto para un rechazo de acceso de Soulseek (se traduce al usarlo, no al importar)."""
    if reason == "INVALIDPASS":
        return _("Contraseña de Soulseek incorrecta (si ese nombre ya existe, tiene otra contraseña).")
    if reason == "INVALIDUSERNAME":
        return _("Nombre de usuario no válido para Soulseek.")
    if reason == "INVALIDVERSION":
        return _("El servidor de Soulseek rechazó la versión de este cliente.")
    return _("Soulseek rechazó el acceso ({reason}).", reason=reason)


def error_text(exc: BaseException) -> str:
    """Mensaje para mostrar al usuario, en el idioma activo."""
    if isinstance(exc, SlskLoginRejected):
        return slsk_error(exc.reason)
    if isinstance(exc, BadCode):
        return _("Código incorrecto o caducado.")
    if isinstance(exc, BadPassword):
        return _("Contraseña de verificación en dos pasos incorrecta.")
    if isinstance(exc, TelegramUnavailable):
        return _("Sin conexión con Telegram: {error}", error=exc)
    if isinstance(exc, IgnoredUser):
        return _("Has ignorado a {user}.", user=exc)
    if isinstance(exc, TimeoutError):
        return _("Soulseek no responde.")
    if isinstance(exc, ConnectionError):
        return _("Sin conexión con Soulseek.")
    if isinstance(exc, OSError):
        return _("No se pudo conectar: {error}", error=exc)
    return _("Error inesperado: {error}", error=exc)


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
