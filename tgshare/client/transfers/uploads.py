"""Subidas: atender `xfer` de otros peers (PLAN.md 6.2, 7.7).

- Solo se aceptan ids de `files` visibles (chat compartido y disponible, no borrado, tipo seleccionado).
  Nunca se acepta un `chat_id`/`msg_id` que mande el peer.
- Huecos: `max_uploads` globales y 1 por usuario. Cola FIFO: quien no tiene hueco recibe `queued pos` y debe
  volver a preguntar; si no vuelve en 180 s sale de la cola.
- Límite diario de bajada desde Telegram (por defecto 20 GB): al superarlo → `denied too_big`.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import time
from collections.abc import Callable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ...common import protocol as P
from ...common.framing import FrameTooLarge, recv, send
from ..db import Database
from ..events import DailyLimitReached, EventBus, TransferUpdate
from ..telegram.source import FileGone, TelegramUnavailable
from .streamer import Streamer
from .throttle import RateLimiter

log = logging.getLogger(__name__)

GB = 1024**3
XFER_TIMEOUT = 30.0
DRAIN_TIMEOUT = 60.0
QUEUE_TTL = 180.0
UPDATE_EVERY = 0.25  # s entre TransferUpdate de una misma subida


@dataclass
class QueueEntry:
    first: float
    last: float


class UploadManager:
    def __init__(
        self,
        db: Database,
        streamer: Streamer,
        bus: EventBus | None = None,
        *,
        max_uploads: int = 2,
        daily_limit_bytes: int = 20 * GB,
        speed_kbps: int = 0,
        queue_ttl: float = QUEUE_TTL,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], str] = lambda: datetime.now(UTC).date().isoformat(),
    ):
        self.db, self.streamer, self.bus = db, streamer, bus or EventBus()
        self.max_uploads, self.daily_limit = max_uploads, daily_limit_bytes
        self.limiter = RateLimiter(speed_kbps * 1024)
        self.queue_ttl, self._clock, self._today = queue_ttl, clock, today
        self._queue: dict[tuple[str, int], QueueEntry] = {}
        self._active: dict[int, str] = {}  # id interno -> usuario
        self._ids = itertools.count(1)
        self._day: str | None = None
        self._used = 0  # bytes bajados de Telegram hoy
        self._unsaved = False
        streamer.on_telegram_bytes = self._count_bytes

    # ───────────── estado para el hub y la UI ─────────────
    @property
    def active(self) -> int:
        return len(self._active)

    def slots_free(self) -> int:
        return max(0, self.max_uploads - self.active)

    def queue_len(self) -> int:
        self._purge()
        return len(self._queue)

    def queue_position(self, user: str, file_id: int) -> int | None:
        keys = list(self._queue)
        key = (user.lower(), file_id)
        return keys.index(key) + 1 if key in self._queue else None

    # ───────────── límite diario ─────────────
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
        """Guarda el contador diario (lo usan también las subidas de la red Soulseek)."""
        await self._save_usage()

    async def used_today(self) -> int:
        if self._day != self._today():
            await self.load_usage()
        return self._used

    # ───────────── cola ─────────────
    def _purge(self) -> None:
        now = self._clock()
        for key in [k for k, e in self._queue.items() if now - e.last > self.queue_ttl]:
            del self._queue[key]

    def _next_key(self) -> tuple[str, int] | None:
        busy = {u.lower() for u in self._active.values()}
        return next((k for k in self._queue if k[0] not in busy), None)

    def _admit(self, user: str, file_id: int) -> int | None:
        """None = puede empezar ya (se reserva el hueco); n = va en la posición n de la cola."""
        self._purge()
        key, now = (user.lower(), file_id), self._clock()
        entry = self._queue.get(key)
        if entry is None:
            self._queue[key] = QueueEntry(now, now)
        else:
            entry.last = now
        if self.active < self.max_uploads and self._next_key() == key:
            del self._queue[key]
            return None
        return list(self._queue).index(key) + 1

    # ───────────── atención a un peer ─────────────
    async def serve(self, r: asyncio.StreamReader, w: asyncio.StreamWriter, user: str) -> None:
        """Atiende una petición `xfer` de `user` (llamado por el listener tras validar el `hello`)."""
        try:
            msg = P.parse_peer(await asyncio.wait_for(recv(r), XFER_TIMEOUT))
        except (TimeoutError, asyncio.IncompleteReadError, FrameTooLarge, P.ProtocolError, ValueError,
                ConnectionError):
            return
        if not isinstance(msg, P.Xfer):
            return
        try:
            await self._handle_xfer(w, user, msg)
        except (ConnectionError, OSError, TimeoutError):
            log.info("conexión con %s cortada durante una subida", user)

    async def _deny(self, w: asyncio.StreamWriter, reason: str) -> None:
        await send(w, P.Denied(reason).to_dict())

    async def _handle_xfer(self, w: asyncio.StreamWriter, user: str, msg: P.Xfer) -> None:
        if user.lower() in await self.db.list_ignored():
            return await self._deny(w, "ignored")
        row = await self.db.get_file(msg.id)
        if row is None:
            return await self._deny(w, "not_shared")
        if row["deleted"]:
            return await self._deny(w, "gone")
        if await self.db.get_shared_file(msg.id) is None:  # chat no compartido, no disponible o tipo oculto
            return await self._deny(w, "not_shared")
        if msg.offset > row["size"]:
            return await self._deny(w, "gone")
        local = "path" in row.keys() and row["path"]  # noqa: SIM118 (sqlite3.Row)
        if not local and not self.streamer.cache.contains(row["key"]):  # saldrá de Telegram: ¿límite diario?
            used = await self.used_today()
            if used + (row["size"] - msg.offset) > self.daily_limit:
                self.bus.emit(DailyLimitReached(used, self.daily_limit))
                return await self._deny(w, "too_big")

        pos = self._admit(user, msg.id)
        if pos is not None:
            self.bus.emit(TransferUpdate("up", 0, user, row["name"], row["size"], 0, "queued", pos=pos))
            return await send(w, P.Queued(pos).to_dict())

        uid = next(self._ids)
        self._active[uid] = user
        try:
            await self._send_file(w, uid, user, row, msg.offset)
        finally:
            self._active.pop(uid, None)
            await self._save_usage()

    async def _send_file(self, w: asyncio.StreamWriter, uid: int, user: str, row: Any, offset: int) -> None:
        name, size = row["name"], row["size"]
        done = offset
        try:
            async with aclosing(self.streamer.read(row, offset)) as chunks:
                try:
                    first = await anext(chunks, b"")  # aquí falla FileGone, antes de prometer nada
                except FileGone:
                    return await self._deny(w, "gone")
                except (TelegramUnavailable, ValueError):
                    return await self._deny(w, "gone")
                sha = None if row["path"] else self.streamer.cache.sha256(row["key"])  # local: sin caché
                await send(w, P.Ready(size, name, sha).to_dict())
                self.bus.emit(TransferUpdate("up", uid, user, name, size, done, "transferring"))
                last_emit, last_done, chunk = time.monotonic(), done, first
                while chunk:
                    await self.limiter.acquire(len(chunk))
                    w.write(chunk)
                    await asyncio.wait_for(w.drain(), DRAIN_TIMEOUT)
                    done += len(chunk)
                    now = time.monotonic()
                    if now - last_emit >= UPDATE_EVERY:
                        speed = (done - last_done) / (now - last_emit)
                        self.bus.emit(
                            TransferUpdate("up", uid, user, name, size, done, "transferring", speed)
                        )
                        last_emit, last_done = now, done
                    chunk = await anext(chunks, b"")
            self.bus.emit(TransferUpdate("up", uid, user, name, size, done, "done"))
        except (ConnectionError, OSError, TimeoutError):
            self.bus.emit(
                TransferUpdate("up", uid, user, name, size, done, "failed", error="conexión cortada")
            )
            raise
        except FileGone:  # desapareció a mitad: el streamer ya lo marcó como borrado
            self.bus.emit(TransferUpdate("up", uid, user, name, size, done, "failed", error="gone"))
