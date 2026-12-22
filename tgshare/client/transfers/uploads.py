"""Contador diario de bajada desde Telegram (PLAN.md 6.2, 7.7).

Las subidas a otros usuarios las atiende Soulseek (`slsk/transfers.py`); este módulo solo lleva la cuenta
de los bytes que se descargan de Telegram al servir un archivo y aplica el límite diario (por defecto 20 GB).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from ..db import Database
from ..events import EventBus
from .streamer import Streamer

log = logging.getLogger(__name__)

GB = 1024**3
KEEP_DAYS = 7  # días de contador diario que se conservan en `meta`


class UploadManager:
    def __init__(
        self,
        db: Database,
        streamer: Streamer,
        bus: EventBus | None = None,
        *,
        daily_limit_bytes: int = 20 * GB,
        today: Callable[[], str] = lambda: datetime.now(UTC).date().isoformat(),
    ):
        self.db, self.streamer, self.bus = db, streamer, bus or EventBus()
        self.daily_limit = daily_limit_bytes
        self._today = today
        self._day: str | None = None
        self._used = 0  # bytes bajados de Telegram hoy
        self._unsaved = False
        self._pending_day: list[tuple[str, int]] = []  # días ya cerrados que aún no se han guardado
        streamer.on_telegram_bytes = self.count_bytes

    async def load_usage(self) -> None:
        self._roll_day()
        await self.flush_usage()
        cutoff = date.fromisoformat(self._today()) - timedelta(days=KEEP_DAYS)
        await self.db.prune_daily_usage(cutoff.isoformat())
        self._day = self._today()
        self._used = int(await self.db.get_meta(f"tg_bytes:{self._day}", "0") or 0)
        self._unsaved = False

    def _roll_day(self) -> None:
        """Al cambiar de día (UTC) se guarda el contador del día anterior antes de reiniciarlo."""
        today = self._today()
        if self._day is None:
            self._day = today
        elif today != self._day:
            if self._unsaved:
                self._pending_day.append((self._day, self._used))
            self._day, self._used, self._unsaved = today, 0, False

    def count_bytes(self, n: int) -> None:
        self._roll_day()
        self._used += n
        self._unsaved = True

    async def save_usage(self) -> None:
        pending, self._pending_day = self._pending_day, []
        for day, used in pending:
            await self.db.set_meta(f"tg_bytes:{day}", used)
        if self._unsaved and self._day:
            self._unsaved = False
            await self.db.set_meta(f"tg_bytes:{self._day}", self._used)

    def used_now(self) -> int:
        """Bytes bajados de Telegram hoy, sin tocar la BD (para comprobar el límite por trozo)."""
        return self._used

    async def flush_usage(self) -> None:
        """Guarda el contador diario (lo llaman las subidas de la red Soulseek al terminar)."""
        await self.save_usage()

    async def used_today(self) -> int:
        if self._day != self._today():
            await self.load_usage()
        return self._used
