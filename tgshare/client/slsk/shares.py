"""Compartidos de Soulseek servidos desde nuestra BD (PLAN.md 11.2).

aioslsk escanea carpetas del disco; aquí **no se escanea nada**: la única fuente de verdad es la misma lista
que ve «Explorar» (`ShareTree.items()`), así se respetan `chats.types`, chats protegidos y borrados.
Cada carpeta de primer nivel (chat de Telegram o carpeta local) es un `SharedDirectory`.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any

from aioslsk.events import ScanCompleteEvent
from aioslsk.naming import chain_strategies
from aioslsk.protocol.primitives import Attribute, FileData
from aioslsk.shares import utils as _slsk_utils
from aioslsk.shares.manager import SharesManager
from aioslsk.shares.model import SharedDirectory, SharedItem
from aioslsk.utils import split_remote_path

from ...common.names import safe_dirname, safe_filename
from ..events import EventBus, SharesChanged
from ..shares.tree import ShareTree

log = logging.getLogger(__name__)

TG_SCHEME = "tg://"
REBUILD_DELAY = 2.0  # segundos: agrupa las ráfagas de SharesChanged del indexado
ATTR_DURATION = 1    # id del atributo «duración» en el protocolo Soulseek


@dataclass(eq=True, unsafe_hash=True)
class DbSharedItem(SharedItem):
    """Archivo compartido que viene de la BD. `local_path` = ruta real si es de una carpeta local."""

    file_id: int = field(default=0, compare=False, hash=False)
    key: str = field(default="", compare=False, hash=False)
    size: int = field(default=0, compare=False, hash=False)
    local_path: str | None = field(default=None, compare=False, hash=False)

    def get_absolute_path(self) -> str:
        return self.local_path or f"{TG_SCHEME}{self.file_id}"


@dataclass(eq=True, unsafe_hash=True)
class TgSharedItem(DbSharedItem):
    """Archivo de Telegram: no existe en disco. Su «ruta» virtual es `tg://<file_id>`; la subida
    (`slsk/transfers.py`, 11.3) lo reconoce por ese prefijo y lo lee por trozos con el `Streamer`."""


def is_tg_path(path: str) -> bool:
    return path.startswith(TG_SCHEME)


def file_id_from_tg_path(path: str) -> int:
    return int(path[len(TG_SCHEME):])


# aioslsk calcula el tamaño de cada resultado con os.path.getsize(<ruta>) y descarta el item si falla
# (ocurriría con todos los de Telegram, que no existen en disco). Se sustituye por una versión que usa el
# tamaño de la BD para ellos y delega en la original para el resto. Es idempotente.
_original_convert = _slsk_utils.convert_item_to_file_data


def _convert_item_to_file_data(shared_item: SharedItem, use_full_path: bool = True) -> FileData:
    if not isinstance(shared_item, TgSharedItem):
        return _original_convert(shared_item, use_full_path=use_full_path)
    return FileData(
        unknown=1,
        filename=shared_item.get_remote_path() if use_full_path else shared_item.filename,
        filesize=shared_item.size,
        extension=os.path.splitext(shared_item.filename)[-1][1:],
        attributes=[Attribute(*a) for a in shared_item.attributes or []],
    )


_slsk_utils.convert_item_to_file_data = _convert_item_to_file_data


def clean_alias(name: str, used: set[str]) -> str:
    """Alias de carpeta de primer nivel: sin `\\`, `/` ni `@@`, y único sin distinguir mayúsculas."""
    base = name.replace("\\", "_").replace("/", "_").replace("@@", "").strip() or "compartido"
    alias, n = base, 2
    while alias.casefold() in used:
        alias = f"{base} ({n})"
        n += 1
    used.add(alias.casefold())
    return alias


class DbSharesManager(SharesManager):
    def __init__(self, settings, event_bus, network, *, db, tree: ShareTree, bus: EventBus,
                 cache=None, executor_factory=None, rebuild_delay: float = REBUILD_DELAY):
        super().__init__(settings, event_bus, network, cache=cache, executor_factory=executor_factory)
        self.db = db
        self.tree = tree
        self.bus = bus
        self.rebuild_delay = rebuild_delay
        self._by_remote: dict[str, SharedItem] = {}
        self._ignored: set[str] = set()
        self._rebuild_lock = asyncio.Lock()
        self._timer: asyncio.TimerHandle | None = None
        self._unsub = bus.subscribe(SharesChanged, self._on_shares_changed)

    # ---------- reconstrucción ----------
    async def refresh_ignored(self) -> None:
        self._ignored = {u.lower() for u in await self.db.list_ignored()}

    async def rebuild(self) -> None:
        async with self._rebuild_lock:
            await self.refresh_ignored()
            rows = {r["id"]: r for r in await self.db.shared_files()}
            items = await self.tree.items()
            dirs: dict[str, SharedDirectory] = {}   # primer componente de la ruta → carpeta
            used: set[str] = set()
            by_remote: dict[str, SharedItem] = {}
            for it in items:
                row = rows.get(it["id"])
                if row is None:  # el árbol pudo quedar un instante por detrás de la BD
                    continue
                first, *mid, name = it["path"].split("/")
                sd = dirs.get(first)
                if sd is None:
                    alias = clean_alias(first, used)
                    sd = dirs[first] = SharedDirectory("", f"db://{alias}", alias)
                local = row["path"] if "path" in row.keys() and row["path"] else None
                cls = DbSharedItem if local else TgSharedItem
                mtime = float(row["mtime"] or 0) if "mtime" in row.keys() else 0.0
                item = cls(sd, "\\".join(mid), name.replace("\\", "_"), mtime,
                           file_id=it["id"], key=it["key"], size=it["size"], local_path=local)
                if it["dur"]:
                    item.attributes = [(ATTR_DURATION, int(it["dur"]))]
                sd.items.add(item)
                by_remote[item.get_remote_path()] = item
            self._shared_directories = list(dirs.values())
            self._by_remote = by_remote
            self.rebuild_term_map()
            folders, files = self.get_stats()
            log.info("compartidos de Soulseek: %d archivos en %d carpetas", files, folders)
            await self._event_bus.emit(ScanCompleteEvent(folders, files))
            await self.report_shares()

    def _on_shares_changed(self, _e: SharesChanged) -> None:
        """El indexado emite muchos: se espera `rebuild_delay` desde el último aviso."""
        if self._timer is not None:
            self._timer.cancel()
        self._timer = asyncio.get_running_loop().call_later(self.rebuild_delay, self._fire_rebuild)

    def _fire_rebuild(self) -> None:
        self._timer = None
        task = asyncio.ensure_future(self.rebuild())
        task.add_done_callback(lambda t: t.cancelled() or t.exception() is None
                               or log.error("fallo al reconstruir los compartidos", exc_info=t.exception()))

    async def stop(self):
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._unsub()
        return await super().stop()

    # ---------- sin escaneo de disco ----------
    async def load_data(self):
        await self.rebuild()

    def load_from_settings(self):
        pass

    def read_cache(self):
        pass

    def write_cache(self):
        pass

    async def store_data(self):
        pass

    async def scan(self):
        await self.rebuild()

    # ---------- descargas ----------
    @staticmethod
    def _source_folder(remote_path: str) -> str | None:
        """Carpeta que contiene el archivo en el origen (solo la última), saneada. None si no hay una
        utilizable: raíz compartida `@@…`, unidad `C:` o componentes como `.`/`..`."""
        parts = split_remote_path(remote_path)
        if len(parts) < 2:
            return None
        folder = parts[-2]
        if folder.startswith("@@") or re.match(r"[a-zA-Z]:", folder) or folder.strip(". ") == "":
            return None
        return safe_dirname(folder)

    def calculate_download_path(self, remote_path: str) -> tuple[str, str]:
        """Se guarda en `shares.download/<carpeta de origen>/<archivo>` (la carpeta se crea al empezar la
        descarga). Los nombres los manda el otro extremo: se sanean y el destino queda dentro de
        `shares.download`."""
        download_dir = self.get_download_directory()
        folder = self._source_folder(remote_path)
        target = os.path.join(download_dir, folder) if folder else download_dir
        local_dir, filename = chain_strategies(self.naming_strategies, remote_path, target)
        try:
            inside = os.path.commonpath([download_dir, os.path.abspath(local_dir)]) == download_dir
        except ValueError:  # otra unidad
            inside = False
        if not inside:
            local_dir = download_dir
        safe = safe_filename(filename)
        if safe != filename and os.path.exists(os.path.join(local_dir, safe)):
            stem, ext = os.path.splitext(safe)
            n = 1
            while os.path.exists(os.path.join(local_dir, f"{stem} ({n}){ext}")):
                n += 1
            safe = f"{stem} ({n}){ext}"
        return local_dir, safe

    # ---------- búsqueda de items ----------
    def get_shared_item_cache(self, remote_path, username=None):
        item = self._by_remote.get(remote_path)
        if item is None:
            # `_by_remote` tiene TODOS los archivos compartidos con la misma clave que usa aioslsk: un fallo aquí es
            # definitivo. El recorrido lineal de `super()` cuesta ~250 ms de CPU con 55 000 archivos y bloquea el
            # bucle asyncio; un par que pide miles de rutas inexistentes dejaba la app sin responder minutos.
            raise FileNotFoundError(f"file name {remote_path} not found in cache")
        if username and self.is_item_locked(item, username):
            from aioslsk.exceptions import FileNotSharedError
            raise FileNotSharedError(f"file is not shared to user {username}")
        return item

    async def get_shared_item(self, remote_path, username=None):
        item = self.get_shared_item_cache(remote_path, username=username)
        if isinstance(item, TgSharedItem):
            return item  # no está en disco: lo lee el Streamer al subirlo
        return await super().get_shared_item(remote_path, username=username)

    async def get_filesize(self, shared_item: SharedItem) -> int:
        if isinstance(shared_item, TgSharedItem):
            return shared_item.size
        return await super().get_filesize(shared_item)

    def query(self, query: Any, username: str | None = None, excluded_search_phrases=None):
        if username and username.lower() in self._ignored:
            return [], []
        return super().query(query, username=username, excluded_search_phrases=excluded_search_phrases)
