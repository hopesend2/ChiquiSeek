"""Piezas de prueba compartidas."""
from __future__ import annotations

from tgshare.client.telegram.source import TgChat

CHAT = TgChat(-1001, "Música", "channel", False, 3)


class FakeClock:
    """Reloj manual para probar caducidades sin esperar."""

    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt
