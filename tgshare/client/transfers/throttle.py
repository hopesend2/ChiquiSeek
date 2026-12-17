"""Límite de velocidad (bytes/s) para subidas y descargas."""
from __future__ import annotations

import asyncio
import time


class RateLimiter:
    """Deja pasar `rate` bytes/s de media, con una ráfaga de ~1 s. `rate=0` = sin límite."""

    def __init__(self, rate_bps: int = 0):
        self.rate = rate_bps
        self._next = time.monotonic()

    async def acquire(self, n: int) -> None:
        if not self.rate:
            return
        now = time.monotonic()
        self._next = max(self._next, now) + n / self.rate
        delay = self._next - now - 1.0
        if delay > 0:
            await asyncio.sleep(delay)
