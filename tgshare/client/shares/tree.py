"""Árbol virtual de archivos compartidos (PLAN.md 7.5).

Una sola función genera el árbol de «Compartidos», el `browse_data` y el `path` de los resultados:
    <alias o título saneado>/<Tipo>/<nombre>
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Any

from ..db import Database, folder_name
from ..events import EventBus, SharesChanged

TYPE_FOLDERS = {"document": "Documentos", "audio": "Audio", "video": "Vídeo", "photo": "Fotos"}


def make_item(row: Any, path: str) -> dict[str, Any]:
    keys = row.keys() if hasattr(row, "keys") else ()
    return {"id": row["id"], "path": path, "size": row["size"], "kind": row["kind"],
            "dur": row["duration"], "key": row["key"],
            "local": row["path"] if "path" in keys else None,  # ruta en disco (carpetas locales)
            "mtime": row["mtime"] if "mtime" in keys else None}


def row_path(row: Any) -> str:
    """Ruta sin resolver duplicados (para resultados de búsqueda)."""
    folder = folder_name(row["chat_alias"], row["chat_title"])
    keys = row.keys() if hasattr(row, "keys") else ()
    if "subdir" in keys and row["subdir"] is not None:  # carpeta local: se conserva su estructura
        return "/".join(p for p in (folder, row["subdir"], row["name"]) if p)
    return "/".join((folder, TYPE_FOLDERS[row["kind"]], row["name"]))


def build_items(rows: list[Any]) -> list[dict[str, Any]]:
    """Convierte filas de `Database.shared_files()` en items con ruta única.

    Si dos archivos de la misma carpeta se llaman igual, el que llegó después recibe « (msg_id)»
    antes de la extensión (así añadir archivos nuevos nunca renombra los anteriores).
    """
    used: set[str] = set()
    items = []
    for r in rows:
        base = row_path(r)
        path = base
        if path.casefold() in used:
            stem, ext = os.path.splitext(r["name"])
            prefix = base[: len(base) - len(r["name"])]
            path = f"{prefix}{stem} ({r['msg_id']}){ext}"
            n = 2
            while path.casefold() in used:  # casi imposible, pero determinista
                path = f"{prefix}{stem} ({r['msg_id']}-{n}){ext}"
                n += 1
        used.add(path.casefold())
        items.append(make_item(r, path))
    return items


@dataclass
class TreeNode:
    name: str
    children: dict[str, TreeNode] = field(default_factory=dict)
    item: dict[str, Any] | None = None  # None = carpeta

    @property
    def is_dir(self) -> bool:
        return self.item is None

    def sorted_children(self) -> list[TreeNode]:
        """Carpetas primero, luego archivos; ambos por nombre sin distinguir mayúsculas."""
        return sorted(self.children.values(), key=lambda n: (not n.is_dir, n.name.casefold()))


@dataclass
class Totals:
    files: int = 0
    folders: int = 0
    size: int = 0


def build_tree(items: list[dict[str, Any]]) -> TreeNode:
    root = TreeNode("")
    for it in items:
        node = root
        *dirs, name = it["path"].split("/")
        for d in dirs:
            node = node.children.setdefault(d, TreeNode(d))
        node.children[name] = TreeNode(name, item=it)
    return root


def totals(items: list[dict[str, Any]]) -> Totals:
    folders: set[str] = set()
    for it in items:
        parts = it["path"].split("/")[:-1]
        folders.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    return Totals(len(items), len(folders), sum(it["size"] for it in items))


class ShareTree:
    """Items y árbol en memoria; se invalidan al cambiar el índice o la selección de chats."""

    def __init__(self, db: Database, bus: EventBus | None = None):
        self.db = db
        self._items: list[dict[str, Any]] | None = None
        self._tree: TreeNode | None = None
        self._by_id: dict[int, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()
        self._version = 0
        if bus is not None:
            bus.subscribe(SharesChanged, lambda _e: self.invalidate())

    def invalidate(self) -> None:
        self._items = self._tree = self._by_id = None
        self._version += 1

    async def items(self) -> list[dict[str, Any]]:
        if self._items is not None:
            return self._items
        async with self._lock:  # varios a la vez (GUI, Soulseek…) comparten una sola carga
            while self._items is None:
                version = self._version
                items = build_items(await self.db.shared_files())
                if version == self._version:  # si cambió mientras se leía, se vuelve a leer
                    self._items = items
            return self._items

    async def item_by_id(self, file_id: int) -> dict[str, Any] | None:
        """El item (con su ruta única) de un archivo visible; para que resultados y árbol coincidan."""
        if self._by_id is None:
            self._by_id = {it["id"]: it for it in await self.items()}
        return self._by_id.get(file_id)

    async def tree(self) -> TreeNode:
        if self._tree is None:
            self._tree = build_tree(await self.items())
        return self._tree

    async def totals(self) -> Totals:
        return totals(await self.items())
