"""Subir a Soulseek los archivos de Telegram a la vez que se bajan de Telegram (PLAN.md 11.3, D4).

Telegram entrega los archivos por trozos; en lugar de bajar el archivo entero antes de subirlo, cada trozo se
reenvía al que descarga según llega. `StreamReaderFile` hace de «archivo» para `PeerConnection.send_file`
(solo necesita `await read(n)`), apoyándose en el `Streamer` (caché → Telegram, alineado de offsets, escritura
en caché cuando `offset == 0`).
"""
from __future__ import annotations

import asyncio
import logging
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

from ..events import DailyLimitReached, EventBus
from ..telegram.source import FileGone, FloodWait, TelegramUnavailable
from ..transfers.streamer import Streamer
from ..transfers.uploads import UploadManager
from .shares import file_id_from_tg_path, is_tg_path

log = logging.getLogger(__name__)

# sha256 de inspect.getsource(TransferManager._upload_file) en aioslsk 1.7.3: `TgTransferManager._upload_file`
# es una copia suya con dos líneas cambiadas. Si alguien actualiza aioslsk, el test lo detecta.
UPSTREAM_UPLOAD_FILE_SHA256 = "dfe4566c3a5a428ec393ab31ffb6098438d9f3aa1dc7da459b7837ab1e74ad62"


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

    async def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            parts = []
            while chunk := await self.read(256 * 1024):
                parts.append(chunk)
            return b"".join(parts)
        while self._pos >= len(self._buf) and not self._done:
            try:
                self._buf, self._pos = await anext(self._gen), 0
            except StopAsyncIteration:
                self._done = True
                break
            if self._over_limit is not None and self._over_limit():
                raise DailyLimitExceeded
        out = self._buf[self._pos:self._pos + n]
        self._pos += len(out)
        return out

    async def aclose(self) -> None:
        self._done = True
        await self._gen.aclose()  # type: ignore[attr-defined]


class TgTransferManager(TransferManager):
    def __init__(self, *args, db, streamer: Streamer, uploads: UploadManager, bus: EventBus, **kwargs):
        super().__init__(*args, **kwargs)
        self.db, self.streamer, self.uploads, self.bus = db, streamer, uploads, bus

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

        try:
            if not transfer.local_path:
                raise AioSlskException(
                    f"attempted to upload a transfer that doesn't have a local path set : {transfer}")

            row = await self.db.get_file(file_id_from_tg_path(transfer.local_path))
            if row is None or row["deleted"]:
                raise AioSlskException(f"file no longer shared : {transfer}")
            if not self.streamer.cache.contains(row["key"]):  # saldrá de Telegram: ¿límite diario?
                used = await self.uploads.used_today()
                if used + (row["size"] - transfer.bytes_transfered) > self.uploads.daily_limit:
                    raise DailyLimitExceeded

            handle = StreamReaderFile(self.streamer, row, transfer.bytes_transfered, self._tg_over_limit())
            async with aclosing(handle):
                await connection.send_file(
                    handle,
                    transfer._transfer_progress_callback
                )

        except (DailyLimitExceeded, TelegramUnavailable, FloodWait, OSError) as e:
            if isinstance(e, DailyLimitExceeded):
                self.bus.emit(DailyLimitReached(self.uploads.used_now(), self.uploads.daily_limit))
            log.warning("error leyendo de Telegram (%s) : %s", type(e).__name__, transfer)
            await transfer.state.fail(reason=FailReason.FILE_READ_ERROR)
            await connection.disconnect(CloseReason.REQUESTED)

        except ConnectionWriteError:
            log.warning("error writing to socket for transfer : %s", transfer)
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
            await connection.disconnect(CloseReason.REQUESTED)
            raise

        except (FileGone, AioSlskException):
            log.warning("archivo de Telegram ya no disponible : %s", transfer)
            await transfer.state.fail(FailReason.FILE_NOT_SHARED)

            await connection.disconnect(CloseReason.REQUESTED)

            try:
                await self._network.send_peer_messages(
                    transfer.username,
                    PeerUploadFailed.Request(transfer.remote_path)
                )

            except PeerConnectionError:
                log.debug("failed to send PeerUploadFailed message (possibly peer went offline)")

        else:
            await connection.receive_until_eof(raise_exception=False)
            if transfer.is_transfered():
                await transfer.state.complete()
            else:
                await transfer.state.fail()
        finally:
            await self.uploads.flush_usage()
