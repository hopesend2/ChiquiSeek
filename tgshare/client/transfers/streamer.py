"""Leer un archivo compartido: de la caché si está, si no de Telegram (PLAN.md 7.7, D4).

- En caché → se lee del disco.
- Si no y `offset == 0` → streaming desde Telegram escribiendo a la vez en la caché.
- Si no y `offset > 0` → solo streaming (no se cachea un archivo a medias).
- Si dos lectores piden la misma clave a la vez, el segundo lee del `.part` que va escribiendo el primero
  (un solo flujo desde Telegram, un solo gasto del límite diario). Si el primero falla o se cancela,
  el segundo recibe `StreamAborted`: su subida falla y el par la reintenta.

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


class StreamAborted(Exception):
    """El lector que descargaba el archivo para todos se cortó (cancelado o con error)."""


class _Inflight:
    """Descarga en curso de un archivo: el escritor principal publica cuánto lleva en el `.part`.

    Todo ocurre en el bucle asyncio y sin `await` entre comprobar y modificar, así que no hace falta
    un lock."""

    def __init__(self, writer: CacheWriter):
        self.writer = writer
        self.written = 0
        self.done = False
        self.error: BaseException | None = None
        self.finishing = False  # el principal va a renombrar el `.part`: no se abre más
        self.reading = 0        # lectores que tienen el `.part` abierto ahora mismo
        self._waiters: list[asyncio.Future] = []

    def wake(self) -> None:
        waiters, self._waiters = self._waiters, []
        for f in waiters:
            if not f.done():
                f.set_result(None)

    async def wait_change(self) -> None:
        fut = asyncio.get_running_loop().create_future()
        self._waiters.append(fut)
        await fut

    def close(self, error: BaseException | None = None) -> None:
        """Termina la descarga (bien si `error` es None) y avisa a los lectores."""
        if self.done or self.error is not None:
            return
        if error is None:
            self.done = True
        else:
            self.error = error
        self.wake()


def _read_range(path: Any, pos: int, n: int) -> bytes:
    with open(path, "rb") as f:
        f.seek(pos)
        return f.read(n)


class Streamer:
    def __init__(self, source: TelegramSource, cache: FileCache, db: Database | None = None,
                 bus: EventBus | None = None, on_telegram_bytes: Callable[[int], None] | None = None):
        self.source, self.cache, self.db, self.bus = source, cache, db, bus
        # Se llama con los bytes que salen de Telegram (no con los servidos desde caché): límite diario (7.7).
        self.on_telegram_bytes = on_telegram_bytes
        self._inflight: dict[str, _Inflight] = {}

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

        inf = self._inflight.get(key)
        if inf is not None and not inf.done and inf.error is None and offset <= inf.written:
            async for chunk in self._follow(row, inf, offset):
                yield chunk
            return

        writer = self.cache.begin_write(key, size) if offset == 0 else None
        inf = None
        if writer is not None:  # sin `await` entre `begin_write` y el registro: nadie se cuela en medio
            inf = self._inflight[key] = _Inflight(writer)
        failure: BaseException | None = None
        try:
            async for chunk in self.source.open_stream(row["chat_id"], row["msg_id"], offset):
                if self.on_telegram_bytes is not None:
                    self.on_telegram_bytes(len(chunk))
                if writer is not None:
                    writer = await self._write(writer, chunk)
                    if writer is None:  # fallo de disco: se sigue sirviendo sin cachear
                        self._end_inflight(key, inf, StreamAborted(key))
                    else:
                        inf.written = writer.written
                        inf.wake()
                yield chunk
            if writer is not None:
                inf.finishing = True
                while inf.reading:  # que nadie tenga el `.part` abierto al renombrarlo
                    await inf.wait_change()
                ok = await writer.finish()
                if not ok:
                    log.warning("%s: Telegram entregó un tamaño distinto de %s; no se cachea", key, size)
                writer = None
                self._end_inflight(key, inf, None if ok else StreamAborted(key))
        except FileGone as e:
            failure = e
            await self._mark_gone(row)
            raise
        except BaseException as e:
            failure = e
            raise
        finally:
            if writer is not None:  # corte, cancelación o error: no dejar medio archivo en la caché
                err = failure if isinstance(failure, Exception) else StreamAborted(key)
                self._end_inflight(key, inf, err)
                writer.abort()

    def _end_inflight(self, key: str, inf: _Inflight | None, error: BaseException | None) -> None:
        if inf is None:
            return
        if self._inflight.get(key) is inf:
            del self._inflight[key]
        inf.close(error)

    async def _follow(self, row: Any, inf: _Inflight, offset: int) -> AsyncIterator[bytes]:
        """Lee un archivo que otro lector está bajando: del `.part` mientras crece y luego de la caché."""
        size, pos = row["size"], offset
        while pos < size:
            while True:
                if inf.error is not None:
                    raise inf.error
                if inf.done:
                    break
                if not inf.finishing and inf.written > pos:
                    break
                await inf.wait_change()
            if inf.done:
                break
            inf.reading += 1
            try:
                data = await asyncio.to_thread(_read_range, inf.writer.part, pos,
                                               min(inf.written - pos, READ_CHUNK))
            except OSError as e:  # el `.part` desapareció: lo cortaron justo ahora
                if inf.done:
                    break
                raise StreamAborted(row["key"]) from e
            finally:
                inf.reading -= 1
                inf.wake()
            if not data:
                raise StreamAborted(row["key"])
            pos += len(data)
            yield data
        if pos < size:  # terminó la descarga: el resto, de la caché (o, si ya la expulsaron, de Telegram)
            async for chunk in self.read(row, pos):
                yield chunk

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
