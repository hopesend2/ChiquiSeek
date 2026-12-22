"""Subir a Soulseek los archivos de Telegram a la vez que se bajan de Telegram (PLAN.md 11.3, D4).

Telegram entrega los archivos por trozos; en lugar de bajar el archivo entero antes de subirlo, cada trozo se
reenvía al que descarga según llega. `StreamReaderFile` hace de «archivo» para `PeerConnection.send_file`
(solo necesita `await read(n)`), apoyándose en el `Streamer` (caché → Telegram, alineado de offsets, escritura
en caché cuando `offset == 0`).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from typing import Any

from aioslsk.exceptions import (
    AioSlskException,
    ConnectionWriteError,
    PeerConnectionError,
)
from aioslsk.network.connection import CloseReason, PeerConnectionState
from aioslsk.protocol.messages import PeerUploadFailed
from aioslsk.transfer.manager import TransferManager
from aioslsk.transfer.model import FailReason, Transfer

from ...common.tasks import spawn
from ..events import DailyLimitReached, EventBus
from ..telegram.source import FileGone, FloodWait, TelegramUnavailable
from ..transfers.streamer import Streamer
from ..transfers.uploads import UploadManager
from .shares import file_id_from_tg_path, is_tg_path

log = logging.getLogger(__name__)

# Huella (`_compat.fingerprint`, insensible al formato) de TransferManager._upload_file en aioslsk
# 1.7.3/1.7.4: `TgTransferManager._upload_file` es una copia suya con dos líneas cambiadas.
# Si alguien actualiza aioslsk, el test lo detecta.
UPSTREAM_UPLOAD_FILE_SHA256 = "c20c4da506eab7152ad4eefdc549092dc722fd6546c98d532f7e24da27b35a7e"


STALL_SECS = 180   # sin enviar ni un byte durante tanto → se corta la subida y se libera el slot
SWEEP_SECS = 600   # red de seguridad: subida «en curso» sin cambios durante tanto → se da por fallida


class UploadStalled(Exception):
    """La subida no avanzó durante STALL_SECS (Telegram o el receptor dejaron de responder)."""


async def _send_watched(coro, transfer: Transfer, stall: float = STALL_SECS, tick: float = 5.0) -> None:
    """Ejecuta `coro` (el envío) y lo cancela si `transfer.bytes_transfered` no cambia durante `stall` s."""
    task = asyncio.ensure_future(coro)
    last, since = transfer.bytes_transfered, time.monotonic()
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=tick)
            if done:
                return task.result()
            now = time.monotonic()
            if transfer.bytes_transfered != last:
                last, since = transfer.bytes_transfered, now
            elif now - since >= stall:
                raise UploadStalled(f"sin progreso desde hace {now - since:.0f} s")
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class DailyLimitExceeded(Exception):
    """Se superó el límite diario de bajada desde Telegram a mitad de una subida."""


class StreamReaderFile:
    """Adaptador `read(n)` sobre `Streamer.read(row, offset)`. Cerrar siempre con `aclose()`."""

    def __init__(self, streamer: Streamer, row: Any, offset: int = 0,
                 over_limit: Callable[[], bool] | None = None):
        self._gen: AsyncIterator[bytes] = streamer.read(row, offset)
        self._buf = b""
        self._pos = 0
        self._done = False
        self._over_limit = over_limit  # True si el chunk recién llegado de Telegram supera el límite diario
        # métricas de depuración: tiempo esperando al origen (Telegram/caché) y mayor parón
        self.chunks, self.wait_total, self.wait_max, self.last_chunk_at = 0, 0.0, 0.0, time.monotonic()

    async def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            parts = []
            while chunk := await self.read(256 * 1024):
                parts.append(chunk)
            return b"".join(parts)
        while self._pos >= len(self._buf) and not self._done:
            t0 = time.monotonic()
            try:
                self._buf, self._pos = await anext(self._gen), 0
            except StopAsyncIteration:
                self._done = True
                break
            finally:
                w = time.monotonic() - t0
                self.wait_total += w
                self.wait_max = max(self.wait_max, w)
            self.chunks += 1
            self.last_chunk_at = time.monotonic()
            if self._over_limit is not None and self._over_limit():
                raise DailyLimitExceeded
        out = self._buf[self._pos:self._pos + n]
        self._pos += len(out)
        return out

    async def aclose(self) -> None:
        self._done = True
        await self._gen.aclose()  # type: ignore[attr-defined]


def _summary(transfer: Transfer, handle: StreamReaderFile | None, t_start: float, cached: bool | None,
             size: int | None) -> str:
    """Una línea con lo necesario para depurar una subida que acaba mal."""
    dt = max(time.monotonic() - t_start, 1e-6)
    sent = transfer.bytes_transfered or 0
    pct = f"{sent * 100 / size:.1f}%" if size else "?"
    s = (f"usuario={transfer.username} enviado={sent}/{size} ({pct}) duración={dt:.1f}s "
         f"media={sent / dt / 1024:.0f} KiB/s "
         f"origen={'caché' if cached else 'Telegram' if cached is not None else '?'}")
    if handle is not None:
        s += (f" trozos={handle.chunks} espera_origen={handle.wait_total:.1f}s "
              f"parón_máx={handle.wait_max:.1f}s "
              f"último_trozo_hace={time.monotonic() - handle.last_chunk_at:.1f}s")
    return s


class TgTransferManager(TransferManager):
    def __init__(self, *args, db, streamer: Streamer, uploads: UploadManager, bus: EventBus, **kwargs):
        super().__init__(*args, **kwargs)
        self.db, self.streamer, self.uploads, self.bus = db, streamer, uploads, bus

    def manage_transfers(self):
        self._sweep_stuck_uploads()
        super().manage_transfers()

    def _sweep_stuck_uploads(self) -> None:
        """Libera subidas «en curso» sin cambios durante SWEEP_SECS (tarea muerta, conexión zombi…):
        ocupan un slot y bloquean el resto de archivos del mismo usuario."""
        seen, now = getattr(self, "_progress_seen", {}), time.monotonic()
        self._progress_seen = fresh = {}
        for t in self.get_uploading():
            sig = (t.state.VALUE, t.bytes_transfered)
            old = seen.get(id(t))
            fresh[id(t)] = (sig, now) if old is None or old[0] != sig else old
            if now - fresh[id(t)][1] >= SWEEP_SECS:
                log.warning("subida: atascada sin actividad, se libera el slot | usuario=%s remoto=%r "
                            "estado=%s enviado=%s", t.username, t.remote_path, t.state.VALUE.name,
                            t.bytes_transfered)
                fresh.pop(id(t))
                for task in t.cancel_tasks():
                    task.cancel()
                spawn(t.state.fail(), name="fallo de subida atascada")

    def _tg_over_limit(self) -> Callable[[], bool]:
        """True solo si el último trozo salió de Telegram (no de la caché) y ya se pasó del límite."""
        last = [self.uploads.used_now()]

        def check() -> bool:
            now = self.uploads.used_now()
            grew, last[0] = now > last[0], now
            return grew and now > self.uploads.daily_limit

        return check

    async def _upload_file(self, transfer: Transfer, connection):
        if not (transfer.local_path and is_tg_path(transfer.local_path)):
            return await super()._upload_file(transfer, connection)
        # ── Copia de TransferManager._upload_file (aioslsk 1.7.3, GPL-3.0). Cambios: se abre un
        # StreamReaderFile en lugar de aiofiles.open + seek, y se tratan los errores de Telegram. ──
        connection.set_connection_state(PeerConnectionState.TRANSFERRING)
        await transfer.state.start_transferring()
        t_start, handle, cached, size = time.monotonic(), None, None, None
        log.info("subida: inicio %s remoto=%r desde_offset=%s", transfer.username, transfer.remote_path,
                 transfer.bytes_transfered)

        try:
            if not transfer.local_path:
                raise AioSlskException(
                    f"attempted to upload a transfer that doesn't have a local path set : {transfer}")

            row = await self.db.get_file(file_id_from_tg_path(transfer.local_path))
            if row is None or row["deleted"]:
                raise AioSlskException(f"file no longer shared : {transfer}")
            size, cached = row["size"], self.streamer.cache.contains(row["key"])
            if not cached:  # saldrá de Telegram: ¿límite diario?
                used = await self.uploads.used_today()
                if used + (row["size"] - transfer.bytes_transfered) > self.uploads.daily_limit:
                    raise DailyLimitExceeded

            handle = StreamReaderFile(self.streamer, row, transfer.bytes_transfered, self._tg_over_limit())
            async with aclosing(handle):
                await _send_watched(connection.send_file(handle, transfer._transfer_progress_callback),
                                    transfer)

        except (DailyLimitExceeded, TelegramUnavailable, FloodWait, OSError) as e:
            if isinstance(e, DailyLimitExceeded):
                self.bus.emit(DailyLimitReached(self.uploads.used_now(), self.uploads.daily_limit))
            log.warning("error leyendo de Telegram (%s) : %s | %s", type(e).__name__, transfer,
                        _summary(transfer, handle, t_start, cached, size))
            await transfer.state.fail(reason=FailReason.FILE_READ_ERROR)
            await connection.disconnect(CloseReason.REQUESTED)

        except UploadStalled as e:
            log.warning("subida: atascada, se corta para liberar el slot (%s) | %s", e,
                        _summary(transfer, handle, t_start, cached, size))
            await transfer.state.fail()
            await connection.disconnect(CloseReason.REQUESTED)

        except ConnectionWriteError as e:
            log.warning("error writing to socket for transfer : %s | %s | causa=%r", transfer,
                        _summary(transfer, handle, t_start, cached, size), e.__cause__ or e)
            await transfer.state.fail()

            try:
                await self._network.send_peer_messages(
                    transfer.username,
                    PeerUploadFailed.Request(transfer.remote_path)
                )

            except PeerConnectionError:
                log.info("failed to send PeerUploadFailed message (possibly peer went offline)")

        except asyncio.CancelledError:
            # Aborted or program shut down
            log.warning("subida: cancelada | %s", _summary(transfer, handle, t_start, cached, size))
            await connection.disconnect(CloseReason.REQUESTED)
            raise

        except (FileGone, AioSlskException):
            log.warning("archivo de Telegram ya no disponible : %s | %s", transfer,
                        _summary(transfer, handle, t_start, cached, size))
            await transfer.state.fail(FailReason.FILE_NOT_SHARED)

            await connection.disconnect(CloseReason.REQUESTED)

            try:
                await self._network.send_peer_messages(
                    transfer.username,
                    PeerUploadFailed.Request(transfer.remote_path)
                )

            except PeerConnectionError:
                log.debug("failed to send PeerUploadFailed message (possibly peer went offline)")

        except Exception:  # red de seguridad: un error imprevisto nunca debe dejar el slot ocupado
            log.exception("subida: error inesperado | %s", _summary(transfer, handle, t_start, cached, size))
            await transfer.state.fail()
            await connection.disconnect(CloseReason.REQUESTED)

        else:
            await connection.receive_until_eof(raise_exception=False)
            if transfer.is_transfered():
                await transfer.state.complete()
                log.info("subida: completada | %s", _summary(transfer, handle, t_start, cached, size))
            else:
                log.warning("subida: el receptor cerró antes de recibirlo todo | %s",
                            _summary(transfer, handle, t_start, cached, size))
                await transfer.state.fail()
        finally:
            await self.uploads.flush_usage()
