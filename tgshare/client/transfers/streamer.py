"""Leer un archivo compartido: de la caché si está, si no de Telegram (PLAN.md 7.7, D4).

- En caché → se lee del disco.
- Si no y `offset == 0` → streaming desde Telegram escribiendo a la vez en la caché.
- Si no y `offset > 0` → solo streaming (no se cachea un archivo a medias).
- Si dos lectores piden la misma clave a la vez, el segundo hace streaming propio (lo más simple, 7.7).

IMPORTANTE: `read()` es un generador asíncrono; el consumidor debe cerrarlo con `contextlib.aclosing`,
sobre todo si se cancela o sale a medias. Si no, la descarga parcial a la caché no se descarta hasta que
lo cierre el recolector de basura.
"""
from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Callable
from typing import Any

from ..db import Database
from ..events import EventBus, SharesChanged
from ..telegram.source import FileGone, TelegramSource
from .cache import CacheWriter, FileCache

log = logging.getLogger(__name__)

READ_CHUNK = 256 * 1024


class Streamer:
    def __init__(self, source: TelegramSource, cache: FileCache, db: Database | None = None,
                 bus: EventBus | None = None, on_telegram_bytes: Callable[[int], None] | None = None):
        self.source, self.cache, self.db, self.bus = source, cache, db, bus
        # Se llama con los bytes que salen de Telegram (no con los servidos desde caché): límite diario (7.7).
        self.on_telegram_bytes = on_telegram_bytes

    async def read(self, row: Any, offset: int = 0) -> AsyncIterator[bytes]:
        """Bytes del archivo `row` (fila de `files`) desde `offset`. Lanza FileGone si ya no existe."""
        size, key = row["size"], row["key"]
        if not 0 <= offset <= size:
            raise ValueError(f"offset fuera de rango: {offset} (tamaño {size})")

        # archivo de una carpeta local: se lee del disco, sin Telegram ni caché
        local = row["path"] if "path" in row.keys() else None
        if local:
            try:
                if os.stat(local).st_size != size:
                    raise FileGone(key)  # cambió desde el último escaneo; el próximo lo actualizará
            except OSError as e:
                raise FileGone(key) from e
            async for chunk in self._read_file(local, offset):
                yield chunk
            return

        lease = self.cache.acquire(key)
        if lease is not None:
            try:
                if lease.path.stat().st_size == size:
                    async for chunk in self._read_file(lease.path, offset):
                        yield chunk
                    return
                log.warning("%s cacheado con tamaño distinto al esperado: se descarta", key)
            except FileNotFoundError:
                pass  # desapareció entre medias: se pide a Telegram
            finally:
                lease.release()
            self.cache.discard(key)

        writer = self.cache.begin_write(key, size) if offset == 0 else None
        try:
            async for chunk in self.source.open_stream(row["chat_id"], row["msg_id"], offset):
                if self.on_telegram_bytes is not None:
                    self.on_telegram_bytes(len(chunk))
                if writer is not None:
                    writer = await self._write(writer, chunk)
                yield chunk
            if writer is not None:
                if not await writer.finish():
                    log.warning("%s: Telegram entregó un tamaño distinto de %s; no se cachea", key, size)
                writer = None
        except FileGone:
            await self._mark_gone(row)
            raise
        finally:
            if writer is not None:  # corte, cancelación o error: no dejar medio archivo en la caché
                writer.abort()

    @staticmethod
    async def _write(writer: CacheWriter, chunk: bytes) -> CacheWriter | None:
        try:
            await writer.write(chunk)
            return writer
        except OSError:  # disco lleno, etc.: se sigue sirviendo sin cachear
            log.exception("no se pudo escribir en la caché")
            writer.abort()
            return None

    @staticmethod
    async def _read_file(path: Any, offset: int) -> AsyncIterator[bytes]:
        f = await asyncio.to_thread(open, path, "rb")
        try:
            await asyncio.to_thread(f.seek, offset)
            while chunk := await asyncio.to_thread(f.read, READ_CHUNK):
                yield chunk
        finally:
            f.close()

    async def _mark_gone(self, row: Any) -> None:
        if self.db is None:
            return
        async with self.db.transaction():
            n = await self.db.mark_deleted(row["chat_id"], [row["msg_id"]])
        if n and self.bus is not None:
            self.bus.emit(SharesChanged(row["chat_id"]))
