"""Conexión del cliente con el hub: login, reconexión, búsquedas y listados (PLAN.md 6.1, 4.5).

El cliente responde a `search_in` buscando en su índice local y a `browse_in` con su árbol de compartidos.
Los resultados de sus búsquedas y exploraciones salen por el EventBus (`SearchResults`, `BrowseResult`).
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import secrets
import time
import zlib
from collections.abc import Awaitable, Callable
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidURI, WebSocketException

from ...common import protocol as P
from ...common.protocol import Message, ProtocolError
from ..db import Database
from ..events import (
    BrowseResult,
    EventBus,
    HubError,
    HubStatus,
    PmReceived,
    RoomListEvent,
    RoomMessage,
    RoomPresenceEvent,
    RoomUsersEvent,
    SearchResults,
    SharesChanged,
)
from ..shares.tree import ShareTree

log = logging.getLogger(__name__)

TOKEN_TTL = 60.0  # nuestras búsquedas/exploraciones esperan respuestas durante 60 s (igual que el hub)
MAX_LISTING_ITEMS = 500_000
MAX_LISTING_BYTES = 256 * 1024 * 1024  # tope al descomprimir (contra bombas zip)
FATAL_REASONS = {"bad_credentials", "banned", "version", "taken", "invalid_name"}


class LoginRejected(Exception):
    """El hub rechazó el login. `reason` es uno de FATAL_REASONS: no tiene sentido reintentar."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def pack_listing(items: list[dict]) -> str:
    """Items → base64(zlib(JSON)), recortando si no cabe en 4 MB (se pierden los últimos)."""
    while True:
        data = base64.b64encode(zlib.compress(json.dumps(items, ensure_ascii=False).encode())).decode("ascii")
        if len(data) <= P.MAX_BROWSE_DATA or not items:
            return data
        log.warning("listado demasiado grande (%d items): se recorta", len(items))
        items = items[: len(items) // 2]


def pack_listing_parts(items: list[dict]) -> tuple[list[str], int]:
    """Items → varias partes que caben cada una en el tope de 4 MB. Devuelve (partes, items enviados).

    Solo se recorta si ni con MAX_BROWSE_PARTS partes (o MAX_LISTING_ITEMS items) cabe todo."""
    items = items[:MAX_LISTING_ITEMS]
    parts: list[str] = []
    i, n = 0, 100_000
    while i < len(items) and len(parts) < P.MAX_BROWSE_PARTS:
        chunk = items[i:i + n]
        data = _pack(chunk)
        while len(data) > P.MAX_BROWSE_DATA and len(chunk) > 1:
            n = max(1, len(chunk) // 2)
            chunk = items[i:i + n]
            data = _pack(chunk)
        parts.append(data)
        i += len(chunk)
    return (parts or [_pack([])]), i


def _pack(items: list[dict]) -> str:
    return base64.b64encode(zlib.compress(json.dumps(items, ensure_ascii=False).encode())).decode("ascii")


def unpack_listing(data: str) -> list[dict]:
    """Inverso de pack_listing, validando todo lo que llega de otro usuario."""
    try:
        d = zlib.decompressobj()
        raw = d.decompress(base64.b64decode(data, validate=True), MAX_LISTING_BYTES)
        if d.unconsumed_tail:
            raise ProtocolError("listado demasiado grande")
        items = json.loads(raw)
    except (ValueError, zlib.error) as e:
        raise ProtocolError("listado ilegible") from e
    if not isinstance(items, list) or len(items) > MAX_LISTING_ITEMS:
        raise ProtocolError("listado inválido")
    for it in items:
        if not isinstance(it, dict):
            raise ProtocolError("item inválido")
        P.check_item(it)
    return items


class HubClient:
    def __init__(
        self,
        url: str,
        username: str,
        password: str,
        db: Database,
        tree: ShareTree,
        bus: EventBus | None = None,
        *,
        peer_port: int = 0,
        register: bool = False,
        slots: Callable[[], int] = lambda: 0,
        queue: Callable[[], int] = lambda: 0,
        ping_interval: float = 30.0,
        idle_timeout: float = 90.0,
        backoff: tuple[float, float] = (1.0, 60.0),
        clock: Callable[[], float] = time.monotonic,
    ):
        self.url, self.username, self._password = url, username, password
        self.db, self.tree, self.bus = db, tree, bus or EventBus()
        self.peer_port, self.register = peer_port, register
        self._slots, self._queue = slots, queue
        self.ping_interval, self.idle_timeout, self.backoff = ping_interval, idle_timeout, backoff
        self._clock = clock
        self.user: str | None = None  # nombre canónico tras el login
        self.ip: str | None = None
        self.connected = asyncio.Event()
        self.fatal: LoginRejected | None = None
        self._ws: ClientConnection | None = None
        self._task: asyncio.Task | None = None
        self._status_task: asyncio.Task | None = None
        self._searches: dict[str, float] = {}
        self._browses: dict[str, tuple[str, float]] = {}
        self._browse_acc: dict[str, list[dict]] = {}  # partes ya recibidas de un listado grande
        self._parts_seen: dict[str, int] = {}
        self.rooms: dict[str, str] = {}  # clave -> nombre visible; se reentra tras una reconexión
        self._handlers: dict[type[Message], list[Callable[[Message], Awaitable[None] | None]]] = {}
        self._unsub = self.bus.subscribe(SharesChanged, self._on_shares_changed)

    # ───────────── ciclo de vida ─────────────
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._unsub()
        for t in (self._task, self._status_task):
            if t is not None:
                t.cancel()
        await asyncio.gather(*(t for t in (self._task, self._status_task) if t), return_exceptions=True)
        self._task = self._status_task = None
        self.connected.clear()
        if self._ws is not None:
            await self._ws.close()

    async def wait_connected(self, timeout: float | None = 10.0) -> None:  # noqa: ASYNC109
        """Espera al login. Lanza LoginRejected si el hub lo rechaza (no se reintenta)."""
        async def waiter() -> None:
            while not self.connected.is_set():
                if self.fatal is not None:
                    raise self.fatal
                await asyncio.sleep(0.01)

        await asyncio.wait_for(waiter(), timeout)

    def on_message(
        self, msg_type: type[Message], handler: Callable[[Message], Awaitable[None] | None]
    ) -> None:
        """Para otros módulos (p. ej. el conector, fase 5): recibir `connect_info`, `reverse_in`…"""
        self._handlers.setdefault(msg_type, []).append(handler)

    # ───────────── envío ─────────────
    async def send(self, msg: Message) -> None:
        if self._ws is None or not self.connected.is_set():
            raise ConnectionError("sin conexión con el hub")
        await self._ws.send(json.dumps(msg.to_dict(), ensure_ascii=False))

    async def search(self, q: str) -> str:
        tok = secrets.token_hex(8)
        self._expire()
        self._searches[tok] = self._clock() + TOKEN_TTL
        await self.send(P.Search(tok, q))
        return tok

    async def browse(self, user: str) -> str:
        tok = secrets.token_hex(8)
        self._expire()
        self._browses[tok] = (user.lower(), self._clock() + TOKEN_TTL)
        await self.send(P.Browse(tok, user))
        return tok

    # ───────────── chat (Fase 9) ─────────────
    async def send_pm(self, to: str, text: str) -> None:
        await self.send(P.Pm(to, text))

    async def join(self, room: str) -> None:
        self.rooms[room.lower()] = room
        await self.send(P.Join(room))

    async def leave(self, room: str) -> None:
        self.rooms.pop(room.lower(), None)
        await self.send(P.Leave(room))

    async def say(self, room: str, text: str) -> None:
        await self.send(P.Say(room, text))

    async def list_rooms(self) -> None:
        await self.send(P.ListRooms())

    async def send_status(self) -> None:
        t = await self.tree.totals()
        await self.send(P.Status(t.files, t.folders))

    def _expire(self) -> None:
        now = self._clock()
        self._searches = {k: v for k, v in self._searches.items() if v > now}
        self._browses = {k: v for k, v in self._browses.items() if v[1] > now}
        self._browse_acc = {k: v for k, v in self._browse_acc.items() if k in self._browses}
        self._parts_seen = {k: v for k, v in self._parts_seen.items() if k in self._browses}

    # ───────────── bucle principal con reconexión ─────────────
    async def _run(self) -> None:
        delay = self.backoff[0]
        while True:
            try:
                await self._session()
                delay = self.backoff[0]  # la sesión llegó a abrirse: la próxima espera vuelve a empezar
            except LoginRejected as e:
                self.fatal = e
                self.bus.emit(HubStatus(False, reason=e.reason))
                return
            except asyncio.CancelledError:
                raise
            except (OSError, WebSocketException, TimeoutError, InvalidURI, ConnectionError) as e:
                log.info("sin conexión con el hub: %s", e)
                reason = "reconectando"
            else:
                reason = "reconectando"
            self.connected.clear()
            self._ws = None
            self.bus.emit(HubStatus(False, self.user, None, reason))
            await asyncio.sleep(delay)
            delay = min(delay * 2, self.backoff[1])

    async def _session(self) -> None:
        from ...common.protocol import MAX_BROWSE_DATA

        async with connect(self.url, max_size=MAX_BROWSE_DATA + 64 * 1024, ping_interval=None,
                           compression=None, open_timeout=10) as ws:
            self._ws = ws
            await ws.send(json.dumps(P.Login(self.username, self._password, P.PROTOCOL_VERSION,
                                             self.peer_port, self.register).to_dict()))
            first = P.parse_hub(json.loads(await asyncio.wait_for(ws.recv(), 10)))
            if isinstance(first, P.LoginErr):
                if first.reason in FATAL_REASONS:
                    raise LoginRejected(first.reason)
                raise ConnectionError(first.reason)
            if not isinstance(first, P.LoginOk):
                raise ConnectionError("respuesta inesperada al login")
            self.user, self.ip = self.username, first.ip
            self.fatal = None
            self.connected.set()
            self.bus.emit(HubStatus(True, self.user, self.ip))
            keepalive = asyncio.create_task(self._keepalive(ws))
            try:
                await self.send_status()
                for room in list(self.rooms.values()):
                    await ws.send(json.dumps(P.Join(room).to_dict()))
                await self._receive(ws)
            finally:
                keepalive.cancel()

    async def _keepalive(self, ws: ClientConnection) -> None:
        while True:
            await asyncio.sleep(self.ping_interval)
            await ws.send(json.dumps(P.Ping().to_dict()))

    async def _receive(self, ws: ClientConnection) -> None:
        while True:
            try:
                raw = await asyncio.wait_for(ws.recv(), self.idle_timeout)  # 90 s sin nada = desconectado
            except ConnectionClosed:
                return
            try:
                msg = P.parse_hub(json.loads(raw))
            except (ValueError, ProtocolError) as e:
                log.warning("mensaje inválido del hub: %s", e)
                continue
            try:
                await self._dispatch(msg, ws)
            except Exception:
                log.exception("fallo al procesar %s", type(msg).__name__)

    # ───────────── mensajes entrantes ─────────────
    async def _dispatch(self, msg: Message, ws: ClientConnection) -> None:
        match msg:
            case P.Ping():
                await ws.send(json.dumps(P.Pong().to_dict()))
            case P.SearchIn():
                await self._answer_search(msg)
            case P.BrowseIn():
                await self._answer_browse(msg)
            case P.ResultsIn():
                await self._on_results(msg)
            case P.BrowseDataIn():
                await self._on_browse_data(msg)
            case P.Error():
                self.bus.emit(HubError(msg.reason, msg.ref_t))
            case P.PmIn():
                if msg.from_.lower() not in await self.db.list_ignored():
                    self.bus.emit(PmReceived(msg.from_, msg.text))
            case P.RoomIn():
                if msg.from_.lower() not in await self.db.list_ignored():
                    self.bus.emit(RoomMessage(msg.room, msg.from_, msg.text))
            case P.RoomUsers():
                self.bus.emit(RoomUsersEvent(msg.room, msg.users))
            case P.RoomPresence():
                self.bus.emit(RoomPresenceEvent(msg.room, msg.user, msg.joined))
            case P.RoomDelta():
                me = (self.user or "").casefold()
                for u in msg.left:
                    self.bus.emit(RoomPresenceEvent(msg.room, u, False))
                for u in msg.joined:
                    if u.casefold() != me:  # el grupo también nos incluye a nosotros
                        self.bus.emit(RoomPresenceEvent(msg.room, u, True))
            case P.RoomList():
                self.bus.emit(RoomListEvent(msg.rooms))
        for h in self._handlers.get(type(msg), ()):
            res = h(msg)
            if asyncio.iscoroutine(res):
                await res

    async def _answer_search(self, m: P.SearchIn) -> None:
        if m.from_.lower() in await self.db.list_ignored():
            return
        rows = await self.db.search_files(m.q, P.MAX_ITEMS)
        items = []
        for r in rows:
            it = await self.tree.item_by_id(r["id"])  # misma ruta que en el árbol
            if it is not None:
                items.append(it)
        if items:  # sin resultados no se contesta
            await self.send(P.Results(m.tok, m.from_, items, self._slots(), self._queue()))

    async def _answer_browse(self, m: P.BrowseIn) -> None:
        if m.from_.lower() in await self.db.list_ignored():
            return
        items = await self.tree.items()
        parts, _sent = await asyncio.to_thread(pack_listing_parts, items)
        for k, data in enumerate(parts):
            await self.send(P.BrowseData(m.tok, m.from_, data, len(items), k, len(parts)))

    async def _on_results(self, m: P.ResultsIn) -> None:
        self._expire()
        if m.tok not in self._searches or m.from_.lower() in await self.db.list_ignored():
            return  # no es una búsqueda nuestra viva, o es de un usuario ignorado
        self.bus.emit(SearchResults(m.tok, m.from_, m.items, m.slots, m.queue))

    async def _on_browse_data(self, m: P.BrowseDataIn) -> None:
        self._expire()
        entry = self._browses.get(m.tok)
        if entry is None or entry[0] != m.from_.lower():
            return
        acc = self._browse_acc.get(m.tok, [])
        if m.part != self._parts_seen.get(m.tok, 0):
            self._drop_browse(m.tok)  # parte repetida o desordenada
            return
        try:
            items = await asyncio.to_thread(unpack_listing, m.data)
        except ProtocolError as e:
            log.warning("listado inválido de %s: %s", m.from_, e)
            self._drop_browse(m.tok)
            self.bus.emit(HubError("bad_listing", "browse_data"))
            return
        acc = acc + items
        if len(acc) > MAX_LISTING_ITEMS:
            self._drop_browse(m.tok)
            self.bus.emit(HubError("bad_listing", "browse_data"))
            return
        if m.part + 1 < m.parts:  # faltan partes
            self._browse_acc[m.tok] = acc
            self._parts_seen[m.tok] = m.part + 1
            return
        self._drop_browse(m.tok)
        self.bus.emit(BrowseResult(m.tok, m.from_, acc, max(m.total, len(acc))))

    def _drop_browse(self, tok: str) -> None:
        self._browses.pop(tok, None)
        self._browse_acc.pop(tok, None)
        self._parts_seen.pop(tok, None)

    # ───────────── estadísticas ─────────────
    def _on_shares_changed(self, _event: Any) -> None:
        """Avisar al hub de los nuevos totales (con un pequeño retardo para agrupar cambios)."""
        if not self.connected.is_set() or (self._status_task and not self._status_task.done()):
            return

        async def later() -> None:
            await asyncio.sleep(1.0)
            try:
                await self.send_status()
            except (ConnectionError, ConnectionClosed):
                pass

        self._status_task = asyncio.create_task(later())
