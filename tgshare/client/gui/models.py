"""Modelos de las tablas y árboles de la GUI. Lógica pura: sin GTK, así se prueba sin pantalla (PLAN.md 7.10)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..cli import format_duration, format_size
from ..events import SearchResults, TransferUpdate
from ..shares.tree import TYPE_FOLDERS, TreeNode

STATE_TEXT = {
    "queued_local": "En cola", "connecting": "Conectando…", "queued_remote": "En la cola del otro",
    "transferring": "Transfiriendo", "done": "Completada", "failed": "Fallida", "cancelled": "Cancelada",
    "paused": "Pausada", "queued": "En cola",
}
MODE_TEXT = {"direct": "directo", "reverse": "inverso", "relay": "relé"}
ACTIVE_STATES = {"queued_local", "connecting", "queued_remote", "transferring", "queued"}
KIND_FILTERS = {"": "Todos", "audio": "Audio", "video": "Vídeo", "document": "Documentos", "photo": "Fotos"}


def format_speed(bps: float) -> str:
    return "" if bps <= 0 else format_size(int(bps)) + "/s"


# ───────────────────────── transferencias ─────────────────────────

@dataclass
class TransferRow:
    direction: str
    id: int
    peer: str
    name: str
    size: int
    done: int
    state: str
    speed: float = 0.0
    error: str | None = None
    mode: str | None = None
    pos: int | None = None

    @property
    def percent(self) -> int:
        return 100 if self.state == "done" else min(100, self.done * 100 // self.size) if self.size else 0

    @property
    def state_text(self) -> str:
        text = STATE_TEXT.get(self.state, self.state)
        if self.state == "queued_remote" and self.pos:
            text += f" (puesto {self.pos})"
        if self.state == "failed" and self.error:
            text += f": {self.error}"
        return text

    @property
    def active(self) -> bool:
        return self.state in ACTIVE_STATES

    @property
    def can_pause(self) -> bool:
        return self.direction == "down" and self.active

    @property
    def can_resume(self) -> bool:
        return self.direction == "down" and self.state in ("paused", "failed")

    @property
    def can_cancel(self) -> bool:
        return self.direction == "down" and self.state not in ("done", "cancelled")

    def cells(self) -> list[str]:
        mode = f" · {MODE_TEXT[self.mode]}" if self.mode in MODE_TEXT else ""
        return ["↓" if self.direction == "down" else "↑", self.name, self.peer, format_size(self.size),
                f"{self.percent} %", self.state_text + mode, format_speed(self.speed)]


class TransfersModel:
    """Una fila por transferencia; `apply` devuelve la fila y si es nueva."""

    HEADERS = ["", "Archivo", "Usuario", "Tamaño", "Progreso", "Estado", "Velocidad"]

    def __init__(self) -> None:
        self.rows: dict[tuple[str, int], TransferRow] = {}

    def apply(self, u: TransferUpdate) -> tuple[TransferRow, bool]:
        key = (u.direction, u.id)
        new = key not in self.rows
        row = TransferRow(u.direction, u.id, u.peer, u.name, u.size, u.done, u.state, u.speed, u.error,
                          u.mode or (None if new else self.rows[key].mode), u.pos)
        self.rows[key] = row
        return row, new

    def ordered(self) -> list[TransferRow]:
        return sorted(self.rows.values(), key=lambda r: (r.direction != "down", r.id))

    def clear_finished(self) -> None:
        self.rows = {k: r for k, r in self.rows.items() if r.active or r.state in ("paused", "failed")}


# ───────────────────────── búsquedas ─────────────────────────

@dataclass
class SearchRow:
    user: str
    folder: str
    name: str
    size: int
    dur: int | None
    kind: str
    slots: int
    queue: int
    item: dict[str, Any] = field(repr=False)

    def cells(self) -> list[str]:
        return [self.user, self.folder, self.name, format_size(self.size), format_duration(self.dur),
                str(self.slots), str(self.queue)]


class SearchModel:
    """Resultados de una búsqueda (llegan de varios usuarios) con filtros locales."""

    HEADERS = ["Usuario", "Carpeta", "Archivo", "Tamaño", "Duración", "Huecos", "Cola"]

    def __init__(self, tok: str, query: str) -> None:
        self.tok, self.query = tok, query
        self.rows: list[SearchRow] = []
        self.min_size = 0
        self.kind = ""

    def add(self, r: SearchResults) -> list[SearchRow]:
        new = []
        for it in r.items:
            *dirs, name = it["path"].split("/")
            new.append(SearchRow(r.user, "/".join(dirs), name, it["size"], it.get("dur"), it.get("kind", ""),
                                 r.slots, r.queue, it))
        self.rows += new
        return new

    def visible(self) -> list[SearchRow]:
        return [r for r in self.rows if r.size >= self.min_size and (not self.kind or r.kind == self.kind)]

    @property
    def title(self) -> str:
        return self.query if len(self.query) <= 20 else self.query[:19] + "…"


# ───────────────────────── árbol remoto / propio ─────────────────────────

def tree_rows(node: TreeNode) -> list[tuple[TreeNode, list[str]]]:
    """Hijos directos de `node` con el texto de sus columnas (nombre, tamaño, duración)."""
    out = []
    for ch in node.sorted_children():
        if ch.is_dir:
            files = count_files(ch)
            out.append((ch, [ch.name, f"{files} archivos", ""]))
        else:
            out.append((ch, [ch.name, format_size(ch.item["size"]), format_duration(ch.item.get("dur"))]))
    return out


def count_files(node: TreeNode) -> int:
    return 1 if not node.is_dir else sum(count_files(c) for c in node.children.values())


def collect_files(node: TreeNode) -> list[dict[str, Any]]:
    """Todos los archivos bajo `node` (para «descargar carpeta»)."""
    if not node.is_dir:
        return [node.item]
    return [it for c in node.sorted_children() for it in collect_files(c)]


# ───────────────────────── selector de chats ─────────────────────────

ALL_TYPES = ("document", "audio", "video", "photo")
KIND_TEXT = {"group": "Grupo", "supergroup": "Supergrupo", "channel": "Canal"}
PRIVATE_WARNING = ("Estás a punto de compartir un grupo. Su contenido será visible para cualquier usuario "
                   "de tgshare, no solo para los miembros del grupo.")


@dataclass
class ChatEdit:
    chat_id: int
    title: str
    kind: str
    protected: bool
    available: bool
    shared0: bool
    alias0: str
    types0: tuple[str, ...]
    shared: bool
    alias: str
    types: tuple[str, ...]

    @classmethod
    def from_row(cls, r: Any) -> ChatEdit:
        types = tuple(t for t in r["types"].split(",") if t)
        alias = r["alias"] or ""
        return cls(r["chat_id"], r["title"], r["kind"], bool(r["protected"]), bool(r["available"]),
                   bool(r["shared"]), alias, types, bool(r["shared"]), alias, types)

    @property
    def can_share(self) -> bool:
        return not self.protected and self.available

    @property
    def dirty(self) -> bool:
        return (self.shared, self.alias, self.types) != (self.shared0, self.alias0, self.types0)

    @property
    def kind_text(self) -> str:
        return KIND_TEXT.get(self.kind, self.kind)

    @property
    def tooltip(self) -> str:
        if self.protected:
            return "Contenido protegido por su administrador: no se puede compartir."
        if not self.available:
            return "Ya no perteneces a este chat."
        return ""

    @property
    def types_text(self) -> str:
        return ", ".join(TYPE_FOLDERS[t] for t in ALL_TYPES if t in self.types)

    def toggle_type(self, kind: str) -> None:
        cur = set(self.types)
        cur ^= {kind}
        if cur:  # al menos un tipo
            self.types = tuple(t for t in ALL_TYPES if t in cur)


class ChatSelectorModel:
    def __init__(self, rows: list[Any], warned: bool = False) -> None:
        self.edits = [ChatEdit.from_row(r) for r in rows]
        self.warned = warned
        self.filter = ""

    def visible(self) -> list[ChatEdit]:
        f = self.filter.casefold().strip()
        return [e for e in self.edits if not f or f in e.title.casefold() or f in e.alias.casefold()]

    def needs_warning(self, e: ChatEdit) -> bool:
        """Primera vez que se marca un grupo (puede ser privado) en este equipo."""
        return not self.warned and e.kind in ("group", "supergroup") and not e.shared0

    def set_shared(self, e: ChatEdit, value: bool) -> bool:
        """Devuelve False si no se puede (protegido / no disponible)."""
        if value and not e.can_share:
            return False
        e.shared = value
        return True

    def changes(self) -> dict[int, tuple[bool, str | None, list[str] | None]]:
        return {e.chat_id: (e.shared, e.alias.strip() or None, list(e.types)) for e in self.edits if e.dirty}
