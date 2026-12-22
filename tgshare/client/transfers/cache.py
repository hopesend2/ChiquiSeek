"""Caché LRU en disco de archivos ya bajados de Telegram (PLAN.md D4, 7.7).

Un archivo completo vive en `<root>/<key>` (con su hash en `<key>.sha256`); mientras se descarga, en
`<key>.part`. «Último acceso» = fecha de modificación del archivo, que se actualiza al leerlo.
El límite se aplica a las entradas completas (archivo + hash): los `.part` no cuentan. El tamaño total se
lleva en memoria (se calcula una vez al arrancar, en `cleanup`) y la expulsión corre en un hilo, con una
copia de lo que está en uso para no leer estructuras que el bucle modifica.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Collection
from pathlib import Path

log = logging.getLogger(__name__)

KEY_RE = re.compile(r"^tg-[dp]\d+$")
HASH_CHUNK = 1 << 20


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(HASH_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _check_key(key: str) -> str:
    if not KEY_RE.match(key):
        raise ValueError(f"clave de caché no válida: {key!r}")
    return key


class Lease:
    """Un lector tiene el archivo en uso: no se puede expulsar de la caché hasta soltarlo."""

    def __init__(self, cache: FileCache, key: str, path: Path):
        self._cache, self.key, self.path = cache, key, path
        self._released = False

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._cache._leases[self.key] -= 1
            if not self._cache._leases[self.key]:
                del self._cache._leases[self.key]

    def __enter__(self) -> Lease:
        return self

    def __exit__(self, *exc) -> None:
        self.release()


class CacheWriter:
    """Escribe un archivo en `<key>.part`; `finish()` lo convierte en entrada de la caché."""

    def __init__(self, cache: FileCache, key: str, expected_size: int):
        self._cache, self.key, self.expected_size = cache, key, expected_size
        self.part = cache._part(key)
        self._f = open(self.part, "wb")  # noqa: SIM115 - se cierra en finish/abort
        self.written = 0
        self._closed = False

    def _write_flush(self, chunk: bytes) -> None:
        self._f.write(chunk)
        self._f.flush()  # otros lectores del `.part` (lector compartido) deben ver lo escrito

    async def write(self, chunk: bytes) -> None:
        await asyncio.to_thread(self._write_flush, chunk)
        self.written += len(chunk)

    async def finish(self) -> bool:
        """Cierra, comprueba el tamaño, renombra, calcula sha256 y expulsa lo más antiguo si hace falta."""
        if self._closed:
            return False
        self._close()
        if self.written != self.expected_size:
            self.abort()
            return False
        final = self._cache._final(self.key)
        await asyncio.to_thread(self._publish, final)
        self._cache._writing.discard(self.key)
        await self._cache.evict_async(protect={self.key})
        return True

    def _publish(self, final: Path) -> None:
        """Renombra, calcula el hash y lo guarda (en un hilo)."""
        os.replace(self.part, final)
        digest = sha256_file(final)
        sha = self._cache._sha_path(self.key)
        sha.write_text(digest, encoding="ascii")
        self._cache._touch(final)
        self._cache._add_total(final.stat().st_size + sha.stat().st_size)

    def abort(self) -> None:
        """Descarta lo escrito. Se puede llamar varias veces."""
        self._close()
        try:
            self.part.unlink(missing_ok=True)
        except OSError:  # p. ej. en Windows, otro lector lo tiene abierto: lo borra `cleanup` al arrancar
            log.warning("no se pudo borrar %s", self.part)
        self._cache._writing.discard(self.key)

    def _close(self) -> None:
        if not self._closed:
            self._closed = True
            self._f.close()


class FileCache:
    def __init__(self, root: Path | str, max_bytes: int, clock: Callable[[], float] = time.time):
        self.root = Path(root)
        self.max_bytes = max_bytes
        self._clock = clock
        self._leases: dict[str, int] = {}
        self._writing: set[str] = set()
        self._total: int | None = None  # bytes de entradas completas; None = sin calcular
        self._total_lock = threading.Lock()  # `_remove` y `finish` actualizan el total desde hilos
        self.root.mkdir(parents=True, exist_ok=True)

    # ---- rutas ----
    def _final(self, key: str) -> Path:
        return self.root / _check_key(key)

    def _part(self, key: str) -> Path:
        return self.root / (_check_key(key) + ".part")

    def _sha_path(self, key: str) -> Path:
        return self.root / (_check_key(key) + ".sha256")

    def _touch(self, path: Path) -> None:
        t = self._clock()
        os.utime(path, (t, t))

    # ---- lectura ----
    def acquire(self, key: str) -> Lease | None:
        """Si el archivo completo está en caché: lo marca como usado ahora y devuelve un Lease."""
        final = self._final(key)
        if not final.is_file():
            return None
        self._touch(final)
        self._leases[key] = self._leases.get(key, 0) + 1
        return Lease(self, key, final)

    def contains(self, key: str) -> bool:
        """¿Está completo en caché? (no cuenta como uso ni lo bloquea)."""
        return self._final(key).is_file()

    def sha256(self, key: str) -> str | None:
        """Hash del archivo completo cacheado, o None."""
        if not self._final(key).is_file():
            return None
        try:
            return self._sha_path(key).read_text(encoding="ascii").strip() or None
        except OSError:
            return None

    def discard(self, key: str) -> bool:
        """Borra una entrada (si nadie la está leyendo)."""
        if self._leases.get(key):
            return False
        self._remove(key)
        return True

    # ---- escritura ----
    def begin_write(self, key: str, size: int) -> CacheWriter | None:
        """None si ya está en caché, si otro la está escribiendo o si no cabe nunca en la caché."""
        if key in self._writing or self._final(key).is_file() or size > self.max_bytes:
            return None
        self._writing.add(key)
        try:
            return CacheWriter(self, key, size)
        except OSError:
            self._writing.discard(key)
            raise

    # ---- mantenimiento ----
    def total_size(self) -> int:
        """Bytes de entradas completas (sin `.part`). Recorre el directorio solo la primera vez."""
        with self._total_lock:
            if self._total is None:
                self._total = sum(e.stat().st_size for e in os.scandir(self.root)
                                  if e.is_file() and not e.name.endswith(".part"))
            return self._total

    def _add_total(self, delta: int) -> None:
        with self._total_lock:
            if self._total is not None:
                self._total += delta

    def _remove(self, key: str) -> None:
        for p in (self._final(key), self._sha_path(key)):
            try:
                size = p.stat().st_size
                p.unlink()
            except FileNotFoundError:
                continue
            except OSError:  # p. ej. archivo abierto en Windows: se reintentará en la próxima limpieza
                log.warning("no se pudo borrar %s de la caché", p)
                continue
            self._add_total(-size)

    def evict(self, protect: Collection[str] = ()) -> int:
        """Expulsa los archivos con acceso más antiguo hasta cumplir max_bytes. Devuelve los bytes liberados.

        Nunca toca archivos en uso (leases), en escritura ni los de `protect`.
        """
        return self._evict(self._busy(protect))

    async def evict_async(self, protect: Collection[str] = ()) -> int:
        """Como `evict`, pero en un hilo. La copia de lo que está en uso se hace aquí, en el bucle."""
        busy = self._busy(protect)
        return await asyncio.to_thread(self._evict, busy)

    def _busy(self, protect: Collection[str]) -> frozenset[str]:
        return frozenset(self._writing) | frozenset(protect) | {k for k, n in self._leases.items() if n}

    def _evict(self, busy: frozenset[str]) -> int:
        total = self.total_size()
        if total <= self.max_bytes:
            return 0
        candidates = []
        for e in os.scandir(self.root):
            if e.is_file() and KEY_RE.match(e.name):
                candidates.append((e.stat().st_mtime, e.name))
        candidates.sort()
        freed = 0
        for _, key in candidates:
            if total - freed <= self.max_bytes:
                break
            if key in busy or key in self._writing or self._leases.get(key):  # copia + comprobación en vivo
                continue
            size = self._final(key).stat().st_size
            sha = self._sha_path(key)
            size += sha.stat().st_size if sha.exists() else 0
            self._remove(key)
            freed += size
        return freed

    def cleanup(self) -> None:
        """Al arrancar: borra restos de descargas cortadas (`.part`) y aplica el límite de tamaño."""
        with self._total_lock:
            self._total = None  # se vuelve a calcular con el disco
        for e in os.scandir(self.root):
            if e.name.endswith(".part") and e.name[:-5] not in self._writing:
                Path(e.path).unlink(missing_ok=True)
            elif e.name.endswith(".sha256") and not (self.root / e.name[:-7]).is_file():
                Path(e.path).unlink(missing_ok=True)  # hash huérfano
        self.evict()
