"""Fuente única de verdad del protocolo (PLAN.md sección 6).

Una dataclass por mensaje, con `to_dict()` / `from_dict()` que validan tipos y lanzan `ProtocolError`.
Si cambias un mensaje: actualiza PLAN.md sección 6 y sube PROTOCOL_VERSION.
"""
from __future__ import annotations

import types
import typing
from dataclasses import MISSING, dataclass, field, fields
from typing import Any, ClassVar

PROTOCOL_VERSION = 1

MAX_QUERY = 200
MAX_TEXT = 500          # mensajes de chat
MAX_ROOM = 32           # nombre de sala
MAX_ROOMS_PER_USER = 10
MAX_ROOM_USERS = 1000
MAX_ITEMS = 100
MAX_BROWSE_DATA = 4 * 1024 * 1024  # bytes del campo `data` (base64)
MAX_BROWSE_PARTS = 8  # un listado grande se envía en varias partes, cada una dentro de ese tope
KINDS = ("document", "audio", "video", "photo")
DENY_REASONS = ("not_shared", "gone", "ignored", "too_big")
LOGIN_ERRORS = ("bad_credentials", "banned", "version", "taken", "invalid_name")


class ProtocolError(ValueError):
    """Mensaje mal formado o con tipos/valores inválidos."""


MAX_TOK = 64
MAX_KEY = 128  # clave pública / firma Ed25519 en base64
MAX_NAME = 24


def _check_tok(tok: str) -> None:
    if not 1 <= len(tok) <= MAX_TOK:
        raise ProtocolError("tok inválido")


def _check_name(name: str) -> None:
    if not 1 <= len(name) <= MAX_NAME:
        raise ProtocolError("nombre de usuario inválido")


def _alias(name: str) -> dict[str, Any]:
    """Campo cuyo nombre en el JSON no es un identificador válido de Python (`from`)."""
    return field(metadata={"json": name})


def _type_ok(value: Any, tp: Any) -> bool:
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        return any(_type_ok(value, a) for a in typing.get_args(tp))
    if tp is type(None):
        return value is None
    if tp is bool:
        return isinstance(value, bool)
    if tp is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if tp is str:
        return isinstance(value, str)
    if origin is list:
        (inner,) = typing.get_args(tp)
        return isinstance(value, list) and all(_type_ok(v, inner) for v in value)
    if origin is dict or tp is dict:
        return isinstance(value, dict)
    raise TypeError(f"tipo no soportado en el protocolo: {tp!r}")


def _jname(f: Any) -> str:
    return f.metadata.get("json", f.name)


@dataclass
class Message:
    T: ClassVar[str | None] = None  # valor del campo "t"

    def validate(self) -> None:
        """Validaciones de valor adicionales (las de tipo ya las hace from_dict/to_dict)."""

    def _check_types(self) -> None:
        hints = typing.get_type_hints(type(self))
        for f in fields(self):
            if not _type_ok(getattr(self, f.name), hints[f.name]):
                raise ProtocolError(f"{type(self).__name__}.{_jname(f)}: tipo inválido")
        self.validate()

    def to_dict(self) -> dict[str, Any]:
        self._check_types()
        d: dict[str, Any] = {} if self.T is None else {"t": self.T}
        for f in fields(self):
            d[_jname(f)] = getattr(self, f.name)
        return d

    @classmethod
    def from_dict(cls, d: Any) -> Message:
        if not isinstance(d, dict):
            raise ProtocolError("el mensaje debe ser un objeto JSON")
        if cls.T is not None and d.get("t") != cls.T:
            raise ProtocolError(f"se esperaba t={cls.T!r}, llegó {d.get('t')!r}")
        kwargs: dict[str, Any] = {}
        for f in fields(cls):
            key = _jname(f)
            if key in d:
                kwargs[f.name] = d[key]
            elif f.default is MISSING and f.default_factory is MISSING:
                raise ProtocolError(f"{cls.__name__}: falta el campo {key!r}")
        try:
            msg = cls(**kwargs)
        except TypeError as e:  # pragma: no cover - defensivo
            raise ProtocolError(str(e)) from e
        msg._check_types()
        return msg


def _check_items(items: list[dict]) -> None:
    if len(items) > MAX_ITEMS:
        raise ProtocolError("demasiados items")
    for it in items:
        check_item(it)


def check_item(it: dict) -> None:
    """Item de resultado/listado: {id, path, size, kind, dur?, key}."""
    for k, tp in (("id", int), ("path", str), ("size", int), ("kind", str), ("key", str)):
        if k not in it or not _type_ok(it[k], tp):
            raise ProtocolError(f"item.{k} inválido")
    if it["kind"] not in KINDS:
        raise ProtocolError("item.kind inválido")
    if it.get("dur") is not None and not _type_ok(it["dur"], int):
        raise ProtocolError("item.dur inválido")
    if it["size"] < 0:
        raise ProtocolError("item.size negativo")


# ───────────────────────── Cliente ↔ Hub ─────────────────────────

@dataclass
class Login(Message):
    T: ClassVar[str] = "login"
    user: str
    pw: str
    ver: int
    port: int
    register: bool = False

    def validate(self) -> None:
        if not 0 <= self.port <= 65535:
            raise ProtocolError("port fuera de rango")


@dataclass
class LoginOk(Message):
    T: ClassVar[str] = "login_ok"
    ip: str


@dataclass
class LoginErr(Message):
    T: ClassVar[str] = "login_err"
    reason: str

    def validate(self) -> None:
        if self.reason not in LOGIN_ERRORS:
            raise ProtocolError("reason inválido")


@dataclass
class Status(Message):
    T: ClassVar[str] = "status"
    files: int
    folders: int


@dataclass
class Search(Message):
    T: ClassVar[str] = "search"
    tok: str
    q: str

    def validate(self) -> None:
        _check_tok(self.tok)
        if not self.q.strip() or len(self.q) > MAX_QUERY:
            raise ProtocolError("q vacía o demasiado larga")


@dataclass
class SearchIn(Message):
    T: ClassVar[str] = "search_in"
    tok: str
    from_: str = _alias("from")
    q: str = ""

    def validate(self) -> None:
        if len(self.q) > MAX_QUERY:
            raise ProtocolError("q demasiado larga")


@dataclass
class Results(Message):
    T: ClassVar[str] = "results"
    tok: str
    to: str
    items: list[dict]
    slots: int
    queue: int

    def validate(self) -> None:
        _check_tok(self.tok)
        _check_name(self.to)
        _check_items(self.items)


@dataclass
class ResultsIn(Message):
    T: ClassVar[str] = "results_in"
    tok: str
    from_: str = _alias("from")
    items: list[dict] = field(default_factory=list)
    slots: int = 0
    queue: int = 0

    def validate(self) -> None:
        _check_items(self.items)


@dataclass
class Browse(Message):
    T: ClassVar[str] = "browse"
    tok: str
    to: str

    def validate(self) -> None:
        _check_tok(self.tok)
        _check_name(self.to)


@dataclass
class BrowseIn(Message):
    T: ClassVar[str] = "browse_in"
    tok: str
    from_: str = _alias("from")


@dataclass
class BrowseData(Message):
    T: ClassVar[str] = "browse_data"
    tok: str
    to: str
    data: str  # base64(zlib(JSON lista de items))
    total: int = 0  # archivos que tiene en realidad (si es más que los enviados, la lista va recortada)
    part: int = 0   # número de parte (desde 0) y total de partes de este listado
    parts: int = 1

    def validate(self) -> None:
        _check_tok(self.tok)
        _check_name(self.to)
        if len(self.data) > MAX_BROWSE_DATA:
            raise ProtocolError("data supera 4 MB")
        if not 1 <= self.parts <= MAX_BROWSE_PARTS or not 0 <= self.part < self.parts:
            raise ProtocolError("partes inválidas")


@dataclass
class BrowseDataIn(Message):
    T: ClassVar[str] = "browse_data_in"
    tok: str
    from_: str = _alias("from")
    data: str = ""
    total: int = 0
    part: int = 0
    parts: int = 1

    def validate(self) -> None:
        if len(self.data) > MAX_BROWSE_DATA:
            raise ProtocolError("data supera 4 MB")
        if not 1 <= self.parts <= MAX_BROWSE_PARTS or not 0 <= self.part < self.parts:
            raise ProtocolError("partes inválidas")


@dataclass
class Connect(Message):
    T: ClassVar[str] = "connect"
    to: str

    def validate(self) -> None:
        _check_name(self.to)


@dataclass
class ConnectInfo(Message):
    T: ClassVar[str] = "connect_info"
    tok: str
    user: str
    ip: str
    port: int
    online: bool


@dataclass
class ConnectIn(Message):
    T: ClassVar[str] = "connect_in"
    tok: str
    from_: str = _alias("from")
    ip: str = ""
    port: int = 0


@dataclass
class Reverse(Message):
    T: ClassVar[str] = "reverse"
    tok: str

    def validate(self) -> None:
        _check_tok(self.tok)


@dataclass
class ReverseIn(Message):
    T: ClassVar[str] = "reverse_in"
    tok: str
    from_: str = _alias("from")
    ip: str = ""
    port: int = 0


@dataclass
class Relay(Message):
    T: ClassVar[str] = "relay"
    tok: str

    def validate(self) -> None:
        _check_tok(self.tok)


@dataclass
class RelayIn(Message):
    T: ClassVar[str] = "relay_in"
    tok: str
    host: str
    port: int


def _check_room(room: str) -> None:
    if not 1 <= len(room) <= MAX_ROOM or room != room.strip() or not room.isprintable():
        raise ProtocolError("nombre de sala inválido")


def _check_text(text: str) -> None:
    if not text.strip() or len(text) > MAX_TEXT:
        raise ProtocolError("texto vacío o demasiado largo")


# ── mensajes privados y salas (Fase 9). Nada se guarda en el hub: solo se reenvía a los conectados ──
@dataclass
class Pm(Message):
    T: ClassVar[str] = "pm"
    to: str
    text: str

    def validate(self) -> None:
        _check_name(self.to)
        _check_text(self.text)


@dataclass
class PmIn(Message):
    T: ClassVar[str] = "pm_in"
    from_: str = _alias("from")
    text: str = ""


@dataclass
class Join(Message):
    T: ClassVar[str] = "join"
    room: str

    def validate(self) -> None:
        _check_room(self.room)


@dataclass
class Leave(Message):
    T: ClassVar[str] = "leave"
    room: str

    def validate(self) -> None:
        _check_room(self.room)


@dataclass
class Say(Message):
    T: ClassVar[str] = "say"
    room: str
    text: str

    def validate(self) -> None:
        _check_room(self.room)
        _check_text(self.text)


@dataclass
class RoomIn(Message):
    T: ClassVar[str] = "room_in"
    room: str
    from_: str = _alias("from")
    text: str = ""


@dataclass
class RoomUsers(Message):
    """Al entrar en una sala: quién hay (incluido tú)."""

    T: ClassVar[str] = "room_users"
    room: str
    users: list[str]


@dataclass
class RoomPresence(Message):
    T: ClassVar[str] = "room_presence"
    room: str
    user: str
    joined: bool


@dataclass
class RoomDelta(Message):
    """Entradas y salidas agrupadas de una sala grande (en las pequeñas, `room_presence` al instante)."""

    T: ClassVar[str] = "room_delta"
    room: str
    joined: list[str]
    left: list[str]

    def validate(self) -> None:
        if len(self.joined) > MAX_ROOM_USERS or len(self.left) > MAX_ROOM_USERS:
            raise ProtocolError("demasiados nombres")


@dataclass
class ListRooms(Message):
    T: ClassVar[str] = "list_rooms"


@dataclass
class RoomList(Message):
    T: ClassVar[str] = "room_list"
    rooms: list[dict]  # [{"name": str, "users": int}]


@dataclass
class Ping(Message):
    T: ClassVar[str] = "ping"


@dataclass
class Pong(Message):
    T: ClassVar[str] = "pong"


@dataclass
class Error(Message):
    T: ClassVar[str] = "error"
    reason: str
    ref_t: str = ""


# ───────────────────────── Peer ↔ Peer ─────────────────────────

@dataclass
class Hello(Message):
    T: ClassVar[str] = "hello"
    v: int
    user: str
    tok: str
    id: str = ""   # clave pública de identidad (base64), Fase 10.4
    sig: str = ""  # firma del canal con esa clave

    def validate(self) -> None:
        if len(self.id) > MAX_KEY or len(self.sig) > MAX_KEY:
            raise ProtocolError("identidad demasiado larga")


@dataclass
class Auth(Message):
    """Respuesta del que ACEPTA el canal: demuestra quién es (misma firma que el hello, con otro rol)."""

    T: ClassVar[str] = "auth"
    id: str
    sig: str

    def validate(self) -> None:
        if not (1 <= len(self.id) <= MAX_KEY and 1 <= len(self.sig) <= MAX_KEY):
            raise ProtocolError("identidad inválida")


@dataclass
class Xfer(Message):
    T: ClassVar[str] = "xfer"
    id: int
    offset: int = 0

    def validate(self) -> None:
        if self.offset < 0:
            raise ProtocolError("offset negativo")


@dataclass
class Denied(Message):
    T: ClassVar[str] = "denied"
    reason: str

    def validate(self) -> None:
        if self.reason not in DENY_REASONS:
            raise ProtocolError("reason inválido")


@dataclass
class Queued(Message):
    T: ClassVar[str] = "queued"
    pos: int


@dataclass
class Ready(Message):
    T: ClassVar[str] = "ready"
    size: int
    name: str
    sha256: str | None = None


@dataclass
class RelayHello(Message):
    """Primer frame hacia el relay TCP (6.3 paso 4). Es el único mensaje sin campo `t`."""

    T: ClassVar[str | None] = None
    tok: str
    role: str

    def validate(self) -> None:
        if self.role not in ("D", "U"):
            raise ProtocolError("role inválido")


HUB_MESSAGES: dict[str, type[Message]] = {
    c.T: c
    for c in (
        Login, LoginOk, LoginErr, Status, Search, SearchIn, Results, ResultsIn, Browse, BrowseIn,
        BrowseData, BrowseDataIn, Connect, ConnectInfo, ConnectIn, Reverse, ReverseIn, Relay, RelayIn,
        Ping, Pong, Error, Pm, PmIn, Join, Leave, Say, RoomIn, RoomUsers, RoomPresence, RoomDelta, ListRooms,
        RoomList,
    )
}
PEER_MESSAGES: dict[str, type[Message]] = {
    c.T: c for c in (Hello, Auth, Xfer, Denied, Queued, Ready)
}


def _parse(registry: dict[str, type[Message]], d: Any) -> Message:
    if not isinstance(d, dict) or not isinstance(d.get("t"), str):
        raise ProtocolError("falta el campo 't'")
    cls = registry.get(d["t"])
    if cls is None:
        raise ProtocolError(f"tipo desconocido: {d['t']!r}")
    return cls.from_dict(d)


def parse_hub(d: Any) -> Message:
    """Interpreta un mensaje cliente↔hub."""
    return _parse(HUB_MESSAGES, d)


def parse_peer(d: Any) -> Message:
    """Interpreta un mensaje peer↔peer."""
    return _parse(PEER_MESSAGES, d)
