"""Contador diario de bajada desde Telegram (PLAN.md 6.2, 7.7).

Las subidas a otros usuarios las atiende Soulseek (`slsk/transfers.py`); este módulo solo lleva la cuenta
de los bytes que se descargan de Telegram al servir un archivo y aplica el límite diario (por defecto 20 GB).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from ..db import Database
from ..events import EventBus
from .streamer import Streamer

log = logging.getLogger(__name__)

GB = 1024**3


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
        streamer.on_telegram_bytes = self._count_bytes

    async def load_usage(self) -> None:
        self._day = self._today()
        self._used = int(await self.db.get_meta(f"tg_bytes:{self._day}", "0") or 0)

    def _count_bytes(self, n: int) -> None:
        if self._today() != self._day:  # cambio de día (UTC)
            self._day, self._used = self._today(), 0
        self._used += n
        self._unsaved = True

    async def _save_usage(self) -> None:
        if self._unsaved and self._day:
            self._unsaved = False
            await self.db.set_meta(f"tg_bytes:{self._day}", self._used)

    def used_now(self) -> int:
        """Bytes bajados de Telegram hoy, sin tocar la BD (para comprobar el límite por trozo)."""
        return self._used

    async def flush_usage(self) -> None:
        """Guarda el contador diario (lo llaman las subidas de la red Soulseek al terminar)."""
        await self._save_usage()

    async def used_today(self) -> int:
        if self._day != self._today():
            await self.load_usage()
        return self._used
