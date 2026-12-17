"""Rate limiting (token bucket) por usuario (PLAN.md 7.9)."""
from __future__ import annotations

import time
from collections.abc import Callable


class TokenBucket:
    """`rate` fichas por segundo, hasta `burst` acumuladas. `take()` consume una si hay."""

    def __init__(self, rate: float, burst: float, clock: Callable[[], float] = time.monotonic):
        self.rate, self.burst, self._clock = rate, burst, clock
        self._tokens = float(burst)
        self._last = clock()

    def take(self, n: float = 1.0) -> bool:
        now = self._clock()
        self._tokens = min(self.burst, self._tokens + (now - self._last) * self.rate)
        self._last = now
        if self._tokens >= n:
            self._tokens -= n
            return True
        return False


# Límites del hub: (fichas por segundo, ráfaga). Búsquedas 1/2 s, browse 1/5 s, connect 5/s, cualquiera 50/s.
LIMITS: dict[str, tuple[float, float]] = {
    "any": (50.0, 50.0),
    "search": (0.5, 1.0),
    "browse": (0.2, 1.0),
    "connect": (5.0, 5.0),
    "chat": (1.0, 5.0),  # mensajes privados, mensajes de sala, entrar/salir
}


class UserLimits:
    """Los cubos de un usuario, más un contador de «reincidencia» para decidir si se le desconecta."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, max_strikes: int = 20,
                 strike_window: float = 10.0):
        self._clock = clock
        self.buckets = {k: TokenBucket(r, b, clock) for k, (r, b) in LIMITS.items()}
        self.max_strikes, self.strike_window = max_strikes, strike_window
        self._strikes = 0
        self._last_strike = 0.0

    def allow(self, kind: str) -> bool:
        """Cada mensaje gasta del cubo «any» y, si tiene, del suyo."""
        if not self.buckets["any"].take():
            return False
        bucket = self.buckets.get(kind) if kind != "any" else None
        return bucket is None or bucket.take()

    def strike(self) -> bool:
        """Anota una infracción. Devuelve True si ya insiste demasiado (hay que desconectar)."""
        now = self._clock()
        if now - self._last_strike > self.strike_window:
            self._strikes = 0
        self._last_strike = now
        self._strikes += 1
        return self._strikes >= self.max_strikes
