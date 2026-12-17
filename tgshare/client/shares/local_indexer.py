"""Carpetas locales compartidas (Fase 9): se indexan como un «chat» más de tipo `folder`.

Se conserva la estructura de subcarpetas. Solo metadatos (el contenido se lee del disco al subirlo). Un nuevo
escaneo detecta archivos nuevos, cambiados y borrados.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from ..db import Database, folder_name
from ..events import EventBus, IndexDone, IndexProgress, SharesChanged

log = logging.getLogger(__name__)

EXTENSIONS = {
    "audio": {"mp3", "flac", "ogg", "opus", "m4a", "wav", "aac", "wma", "aiff", "ape"},
    "video": {"mp4", "mkv", "avi", "mov", "webm", "wmv", "m4v", "mpg", "mpeg", "flv"},
    "photo": {"jpg", "jpeg", "png", "gif", "webp", "bmp", "heic", "tiff"},
}
KIND_BY_EXT = {ext: kind for kind, exts in EXTENSIONS.items() for ext in exts}


@dataclass
class LocalFile:
    path: str      # absoluta
    subdir: str    # carpetas relativas a la raíz, separadas por «/» ("" si está en la raíz)
    name: str
    size: int
    mtime: int
    kind: str

    @property
    def key(self) -> str:
        return "lf-" + hashlib.sha1(f"{self.path}|{self.size}".encode()).hexdigest()[:20]


def scan_folder(root: Path | str) -> list[LocalFile]:
    """Recorre `root` (sin seguir enlaces simbólicos; se saltan ocultos y archivos vacíos o ilegibles)."""
    root = Path(root)
    out: list[LocalFile] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        rel = Path(dirpath).relative_to(root)
        subdir = "/".join(rel.parts)
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            full = Path(dirpath) / name
            try:
                st = full.stat()
            except OSError:
                continue
            if not full.is_file() or full.is_symlink() or st.st_size <= 0:
                continue
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            out.append(LocalFile(str(full), subdir, name, st.st_size, int(st.st_mtime),
                                 KIND_BY_EXT.get(ext, "document")))
    return out


class LocalIndexer:
    def __init__(self, db: Database, bus: EventBus | None = None):
        self.db, self.bus = db, bus or EventBus()
        self._lock = asyncio.Lock()

    async def add_folder(self, path: str | Path, alias: str | None = None) -> int:
        p = Path(path).resolve()
        if not p.is_dir():
            raise NotADirectoryError(str(p))
        return await self.db.add_folder(str(p), alias)

    async def index_folder(self, chat_id: int) -> tuple[int, int, int]:
        async with self._lock:
            chat = await self.db.get_chat(chat_id)
            if chat is None or chat["kind"] != "folder":
                raise KeyError(chat_id)
            root = Path(chat["path"])
            if not await asyncio.to_thread(root.is_dir):
                await self.db.set_available(chat_id, False)  # disco desmontado, carpeta borrada…
                self.bus.emit(SharesChanged(chat_id))
                return 0, 0, 0
            await self.db.set_available(chat_id, True)
            found = await asyncio.to_thread(scan_folder, root)
            res = await self.db.sync_local_files(chat_id, found, folder_name(chat["alias"], chat["title"]))
            self.bus.emit(IndexProgress(chat_id, "local", len(found)))
            self.bus.emit(IndexDone(chat_id, await self.db.count_files(chat_id)))
            self.bus.emit(SharesChanged(chat_id))
            return res

    async def index_all(self) -> None:
        for chat in await self.db.list_chats(shared_only=True):
            if chat["kind"] == "folder":
                try:
                    await self.index_folder(chat["chat_id"])
                except Exception:
                    log.exception("al escanear %s", chat["path"])
