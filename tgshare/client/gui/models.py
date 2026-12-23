"""Modelos de las tablas y árboles de la GUI. Lógica pura: sin GTK, así se prueba sin pantalla (PLAN.md 7.10)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...common.i18n import _, fmt_decimal, tn
from ..cli import format_duration, format_size
from ..events import SearchResults, TransferUpdate
from ..shares.tree import TreeNode


def state_text(state: str) -> str:
    """Texto de un estado de transferencia (se traduce al usarlo, no al importar)."""
    return {
        "queued_local": _("En cola"), "connecting": _("Conectando…"), "queued_remote": _("En la cola del otro"),
        "transferring": _("Transfiriendo"), "done": _("Completada"), "failed": _("Fallida"),
        "cancelled": _("Cancelada"), "paused": _("Pausada"), "queued": _("En cola"),
    }.get(state, state)

# estado → (icono simbólico, nivel de color); el color nunca es el único canal (sistema visual «papel»)
STATE_STYLE = {
    "queued_local": ("content-loading-symbolic", "muted"), "queued": ("content-loading-symbolic", "muted"),
    "connecting": ("content-loading-symbolic", "muted"), "queued_remote": ("content-loading-symbolic", "muted"),
    "transferring": ("media-playback-start-symbolic", "info"), "paused": ("media-playback-pause-symbolic", "warn"),
    "done": ("emblem-ok-symbolic", "ok"), "failed": ("dialog-error-symbolic", "err"),
    "cancelled": ("process-stop-symbolic", "muted"),
}
ACTIVE_STATES = {"queued_local", "connecting", "queued_remote", "transferring", "queued"}
NET_TEXT = {"slsk": "Soulseek"}


def kind_filters() -> dict[str, str]:
    """Filtro por tipo de archivo del buscador: valor interno → texto mostrado."""
    return {"": _("Todos"), "audio": _("Audio"), "video": _("Vídeo"), "document": _("Documentos"),
            "photo": _("Fotos")}


def type_label(kind: str) -> str:
    """Nombre mostrado de un tipo de archivo (la carpeta del árbol compartido sigue en español)."""
    return {"document": _("Documentos"), "audio": _("Audio"), "video": _("Vídeo"),
            "photo": _("Fotos")}.get(kind, kind)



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
    pos: int | None = None
    net: str = "slsk"

    @property
    def percent(self) -> int:
        return 100 if self.state == "done" else min(100, self.done * 100 // self.size) if self.size else 0

    @property
    def percent_text(self) -> str:
        """Porcentaje con un decimal: en archivos de GB el entero se queda en «0 %» durante minutos."""
        if self.state == "done":
            return "100 %"
        if not self.size:
            return "0 %"
        return fmt_decimal(min(100.0, self.done * 100 / self.size)) + " %"

    @property
    def state_text(self) -> str:
        text = state_text(self.state)
        if self.state == "queued_remote" and self.pos:
            text += " " + _("(puesto {pos})", pos=self.pos)
        if self.state == "failed" and self.error:
            text += f": {self.error}"
        return text

    @property
    def style(self) -> tuple[str, str]:
        icon, level = STATE_STYLE.get(self.state, ("content-loading-symbolic", "muted"))
        if self.state == "transferring" and self.direction == "up":
            icon = "go-up-symbolic"
        return icon, level

    @property
    def status_text(self) -> str:
        return self.state_text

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
        # las subidas también se pueden cancelar: es la única forma de liberar un slot atascado
        return self.state not in ("done", "cancelled", "failed") if self.direction == "up" \
            else self.state not in ("done", "cancelled")

    def cells(self) -> list[str]:
        return ["↓" if self.direction == "down" else "↑", self.name, self.peer, format_size(self.size),
                self.percent_text, self.state_text, format_speed(self.speed),
                NET_TEXT.get(self.net, self.net)]


class TransfersModel:
    """Una fila por transferencia; `apply` devuelve la fila y si es nueva."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, int], TransferRow] = {}

    def apply(self, u: TransferUpdate) -> tuple[TransferRow, bool]:
        key = (u.direction, u.id)
        new = key not in self.rows
        row = TransferRow(u.direction, u.id, u.peer, u.name, u.size, u.done, u.state, u.speed, u.error,
                          u.pos, u.net)
        self.rows[key] = row
        return row, new

    def ordered(self) -> list[TransferRow]:
        return sorted(self.rows.values(), key=lambda r: (r.direction != "down", r.id))

    def clear_finished(self) -> None:
        self.rows = {k: r for k, r in self.rows.items() if r.active or r.state == "paused"}

    def finished(self) -> list[TransferRow]:
        """Filas que ya no hacen nada: terminadas, canceladas o fallidas."""
        return [r for r in self.rows.values() if not r.active and r.state != "paused"]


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
    net: str = "slsk"

    def cells(self) -> list[str]:
        return [self.user, self.folder, self.name, format_size(self.size), format_duration(self.dur),
                str(self.slots), str(self.queue), NET_TEXT.get(self.net, self.net)]


class SearchModel:
    """Resultados de una búsqueda (llegan de varios usuarios) con filtros locales."""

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
                                 r.slots, r.queue, it, r.net))
        self.rows += new
        return new

    def visible(self) -> list[SearchRow]:
        return [r for r in self.rows if r.size >= self.min_size and (not self.kind or r.kind == self.kind)]

    @property
    def title(self) -> str:
        return self.query if len(self.query) <= 20 else self.query[:19] + "…"

    def passes(self, r: SearchRow) -> bool:
        return r.size >= self.min_size and (not self.kind or r.kind == self.kind)

    def tree(self) -> SearchNode:
        return search_tree(self.visible())


@dataclass
class SearchNode(TreeNode):
    """Nodo del árbol de resultados: nivel 0 = usuario, 1 = carpeta, 2 = archivo. `n` = archivos que cuelgan."""

    level: int = 0
    user: str = ""
    slots: int = 0
    queue: int = 0
    n: int = 0


def add_to_tree(root: SearchNode, r: SearchRow) -> tuple[tuple[SearchNode, SearchNode] | None, list[SearchNode]]:
    """Mete un resultado en el árbol Usuario → Carpeta → Archivo. Devuelve:
    - `(padre, nodo)` del nodo NUEVO más alto (lo único que hay que insertar en la vista; sus descendientes
      cuelgan ya de él), o None si el archivo ya estaba;
    - los ancestros cuyo contador de archivos ha cambiado."""
    created: tuple[SearchNode, SearchNode] | None = None
    u = root.children.get(r.user.casefold())
    if u is None:
        u = root.children[r.user.casefold()] = SearchNode(r.user, level=0, user=r.user, slots=r.slots,
                                                          queue=r.queue)
        created = (root, u)
    f = u.children.get(r.folder)
    if f is None:
        f = u.children[r.folder] = SearchNode(r.folder or _("(sin carpeta)"), level=1, user=r.user)
        created = created or (u, f)
    if r.item["id"] in f.children:
        return None, []
    f.children[r.item["id"]] = SearchNode(r.name, item={**r.item, "_user": r.user}, level=2, user=r.user,
                                          slots=r.slots, queue=r.queue)
    created = created or (f, f.children[r.item["id"]])
    u.n += 1
    f.n += 1
    return created, [u, f]


def search_tree(rows: list[SearchRow]) -> SearchNode:
    """Resultados como árbol Usuario → Carpeta → Archivo (como SoulseekQt). Cada archivo lleva en su `item` el
    usuario que lo tiene (`_user`), de modo que se puede descargar sin más contexto."""
    root = SearchNode("", level=-1)
    for r in rows:
        add_to_tree(root, r)
    return root


def kbps_text(v: int | None) -> str:
    return f"{v} kbps" if v else ""


def search_cells(ch: SearchNode) -> list[str]:
    """Celdas de un nodo: nombre, tamaño, duración, huecos y cola."""
    if ch.level == 2:
        return [ch.name, format_size(ch.item["size"]), format_duration(ch.item.get("dur")),
                kbps_text(ch.item.get("kbps")), str(ch.slots), str(ch.queue)]
    if ch.level == 0:
        return [ch.name, tn("{n} archivo", "{n} archivos", ch.n), "", "", str(ch.slots), str(ch.queue)]
    return [ch.name, tn("{n} archivo", "{n} archivos", ch.n), "", "", "", ""]


def search_key(node: TreeNode) -> tuple[bool, str]:
    """Orden de los hermanos: carpetas/usuarios primero, luego archivos; por nombre."""
    return (not node.is_dir, node.name.casefold())


def search_rows(node: TreeNode) -> list[tuple[TreeNode, list[str]]]:
    """Hijos directos de `node` con sus celdas."""
    return [(ch, search_cells(ch)) for ch in node.sorted_children()]


# ───────────────────────── árbol remoto / propio ─────────────────────────

def tree_rows(node: TreeNode) -> list[tuple[TreeNode, list[str]]]:
    """Hijos directos de `node` con el texto de sus columnas (nombre, tamaño, duración)."""
    out = []
    for ch in node.sorted_children():
        if ch.is_dir:
            files = count_files(ch)
            out.append((ch, [ch.name, tn("{n} archivo", "{n} archivos", files), ""]))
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


def private_warning() -> str:
    return _("Estás a punto de compartir un grupo. Su contenido será visible para cualquier usuario "
             "de ChiquiSeek, no solo para los miembros del grupo.")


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
        return {"group": _("Grupo"), "supergroup": _("Supergrupo"), "channel": _("Canal"),
                "folder": _("Carpeta local")}.get(self.kind, self.kind)

    @property
    def tooltip(self) -> str:
        if self.protected:
            return _("Contenido protegido por su administrador: no se puede compartir.")
        if not self.available:
            return _("Ya no perteneces a este chat.")
        return ""

    @property
    def types_text(self) -> str:
        return ", ".join(type_label(t) for t in ALL_TYPES if t in self.types)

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


# ───────────────────────── lista de deseos ─────────────────────────

@dataclass
class WishHitRow:
    wish: str
    user: str
    name: str
    folder: str
    size: int
    item: dict[str, Any] = field(repr=False)

    def cells(self) -> list[str]:
        return [self.wish, self.user, self.folder, self.name, format_size(self.size)]


class WishHitsModel:
    def __init__(self) -> None:
        self.rows: list[WishHitRow] = []

    def add(self, hit: Any) -> list[WishHitRow]:
        new = []
        for it in hit.items:
            *dirs, name = it["path"].split("/")
            new.append(WishHitRow(hit.query, hit.user, name, "/".join(dirs), it["size"], it))
        self.rows += new
        return new


# ───────────────────────── chat ─────────────────────────

MAX_LINES = 1000


@dataclass
class ChatMsg:
    kind: str    # me | other | system
    stamp: str   # HH:MM (vacío en líneas del sistema)
    user: str
    text: str


@dataclass
class Conversation:
    key: str            # "room:<nombre>" | "pm:<usuario>"
    kind: str           # room | pm
    name: str
    lines: list[str] = field(default_factory=list)
    msgs: list[ChatMsg] = field(default_factory=list)
    users: list[str] = field(default_factory=list)
    unread: int = 0
    total: int = 0      # mensajes añadidos desde que se abrió (`msgs` solo guarda los últimos)

    @property
    def title(self) -> str:
        return ("# " if self.kind == "room" else "@ ") + self.name

    def add(self, line: str, msg: ChatMsg | None = None) -> None:
        self.lines.append(line)
        del self.lines[:-MAX_LINES]
        self.msgs.append(msg or ChatMsg("system", "", "", line.strip("— ").strip()))
        del self.msgs[:-MAX_LINES]
        self.total += 1


def list_splice(old: list[str], new: list[str]) -> tuple[int, int, list[str]]:
    """Cambio mínimo contiguo de `old` a `new`: (posición, cuántos quitar, cuáles poner). Que entre o salga un
    usuario de una sala de cientos toca una sola fila."""
    top = min(len(old), len(new))
    a = 0
    while a < top and old[a] == new[a]:
        a += 1
    b = 0
    while b < top - a and old[-1 - b] == new[-1 - b]:
        b += 1
    return a, len(old) - a - b, new[a:len(new) - b]


class ChatModel:
    """Salas y conversaciones privadas de Soulseek abiertas, por nombre. Lógica pura; la vista solo pinta."""

    def __init__(self, me: str = "", clock: Any = None) -> None:
        import time

        self.me = me
        self._clock = clock or time.localtime
        self.convs: dict[str, Conversation] = {}
        self.current: str | None = None

    def _stamp(self) -> str:
        t = self._clock()
        return f"{t.tm_hour:02d}:{t.tm_min:02d}"

    def _msg(self, user: str, text: str) -> ChatMsg:
        me = self.me
        mine = bool(me) and user.casefold() == me.casefold()
        return ChatMsg("me" if mine else "other", self._stamp(), user, text)

    @staticmethod
    def key_for(kind: str, name: str) -> str:
        return f"{kind}:{name.lower()}"

    def _get(self, kind: str, name: str) -> Conversation:
        key = self.key_for(kind, name)
        if key not in self.convs:
            self.convs[key] = Conversation(key, kind, name)
            if self.current is None:
                self.current = key
        return self.convs[key]

    def _touch(self, c: Conversation) -> None:
        if c.key != self.current:
            c.unread += 1

    def open_room(self, name: str) -> Conversation:
        return self._get("room", name)

    def open_pm(self, user: str) -> Conversation:
        return self._get("pm", user)

    def close(self, key: str) -> None:
        self.convs.pop(key, None)
        if self.current == key:
            self.current = next(iter(self.convs), None)

    def select(self, key: str) -> None:
        if key in self.convs:
            self.current = key
            self.convs[key].unread = 0

    def on_room_message(self, room: str, user: str, text: str) -> Conversation:
        c = self._get("room", room)
        c.add(f"[{self._stamp()}] {user}: {text}", self._msg(user, text))
        self._touch(c)
        return c

    def on_pm(self, user: str, text: str) -> Conversation:
        c = self._get("pm", user)
        c.add(f"[{self._stamp()}] {user}: {text}", self._msg(user, text))
        self._touch(c)
        return c

    def on_own_pm(self, user: str, text: str) -> Conversation:
        c = self._get("pm", user)
        me = self.me
        who = me or _("yo")
        c.add(f"[{self._stamp()}] {who}: {text}", ChatMsg("me", self._stamp(), who, text))
        return c

    def load_history(self, rows: list[tuple[str, bool, str, str]]) -> None:
        """Restaura los mensajes privados guardados (sin marcarlos como no leídos). Los de hoy llevan HH:MM;
        los anteriores, «dd/mm HH:MM»."""
        from datetime import datetime

        today = datetime.now().astimezone().date()
        for user, mine, ts, text in rows:
            when = datetime.fromisoformat(ts).astimezone()
            stamp = when.strftime("%H:%M") if when.date() == today else when.strftime("%d/%m %H:%M")
            who = (self.me or _("yo")) if mine else user
            c = self._get("pm", user)
            c.add(f"[{stamp}] {who}: {text}", ChatMsg("me" if mine else "other", stamp, who, text))

    def on_users(self, room: str, users: list[str]) -> Conversation:
        c = self._get("room", room)
        c.users = sorted(users, key=str.casefold)
        c.add(tn("— Entras en «{room}» ({n} usuario) —", "— Entras en «{room}» ({n} usuarios) —",
                  len(users), room=room))
        return c

    def on_presence(self, room: str, user: str, joined: bool) -> Conversation:
        c = self._get("room", room)
        if joined and user in c.users:  # ya estaba en la lista (agrupación de entradas): sin aviso repetido
            return c
        if joined and user not in c.users:
            c.users = sorted([*c.users, user], key=str.casefold)
        if not joined:
            c.users = [u for u in c.users if u != user]
        c.add(_("— {user} entra en la sala —", user=user) if joined
              else _("— {user} sale de la sala —", user=user))
        return c
