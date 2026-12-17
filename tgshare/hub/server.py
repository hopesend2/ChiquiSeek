"""Hub: sesiones WebSocket, login, búsquedas, browse, conexiones y relay (PLAN.md 6.1, 6.3, 7.9).

Estado solo en memoria (sesiones y tokens). El hub no guarda búsquedas, listados ni IPs en disco.
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from argon2 import PasswordHasher
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from ..common import protocol as P
from ..common.protocol import Message, ProtocolError
from .config import HubConfig
from .ratelimit import UserLimits
from .relay import Relay
from .users import AuthError, UserStore

log = logging.getLogger(__name__)

PRESENCE_BATCH_ABOVE = 25  # salas con más miembros agrupan las entradas/salidas
PRESENCE_DELAY = 0.3  # segundos que se acumulan antes de enviar el grupo
OUT_QUEUE_MAX = 1000  # mensajes pendientes por cliente; si no los lee, se le desconecta
MAX_PROTOCOL_ERRORS = 5
PURGE_ABOVE = 1000  # nº de tokens a partir del cual se purgan los caducados

# Qué cubo de rate limit gasta cada mensaje (además del general de 50/s)
RATE_KIND: dict[type[Message], str] = {
    P.Search: "search", P.Browse: "browse", P.Connect: "connect",
    P.Pm: "chat", P.Say: "chat", P.Join: "chat", P.Leave: "chat",
}


@dataclass
class Session:
    user: str
    ws: ServerConnection
    ip: str
    port: int
    limits: UserLimits
    last_seen: float
    files: int = 0
    folders: int = 0
    protocol_errors: int = 0
    out: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(OUT_QUEUE_MAX))
    tasks: list[asyncio.Task] = field(default_factory=list)
    rooms: set[str] = field(default_factory=set)  # claves (minúsculas) de las salas en las que está

    @property
    def key(self) -> str:
        return self.user.lower()

    def send(self, msg: Message | str) -> None:
        """Encola un mensaje (o un JSON ya serializado, para difundir sin repetir el trabajo).

        Un cliente que no lee (cola llena) se desconecta."""
        try:
            self.out.put_nowait(msg if isinstance(msg, str) else msg.to_dict())
        except asyncio.QueueFull:
            log.warning("cola llena: se desconecta a un cliente lento")
            self.close(1008, "slow consumer")

    def close(self, code: int = 1000, reason: str = "") -> None:
        task = asyncio.ensure_future(self.ws.close(code, reason))
        self.tasks.append(task)


class HubServer:
    def __init__(self, cfg: HubConfig, users: UserStore, clock: Callable[[], float] = time.monotonic):
        self.cfg, self.users, self.clock = cfg, users, clock
        self.sessions: dict[str, Session] = {}
        self.searches: dict[str, tuple[str, float]] = {}  # tok -> (buscador, caducidad)
        self.browses: dict[str, tuple[str, str, float]] = {}  # tok -> (solicitante, objetivo, caducidad)
        self.browse_next: dict[str, int] = {}  # tok -> siguiente parte esperada (listados en varias partes)
        self.connects: dict[str, tuple[str, str, float]] = {}  # tok -> (A, B, caducidad)
        self.rooms: dict[str, tuple[str, set[str]]] = {}  # clave -> (nombre visible, usuarios (claves))
        self._pending: dict[str, tuple[str, dict[str, None], dict[str, None]]] = {}  # presencia por enviar
        self._flushing: set[str] = set()
        self.relay: Relay | None = None
        self._server: Server | None = None
        self._owns_users = False
        self._dispatch: dict[type[Message], Callable[[Session, Any], Awaitable[None] | None]] = {
            P.Status: self._on_status, P.Search: self._on_search, P.Results: self._on_results,
            P.Browse: self._on_browse, P.BrowseData: self._on_browse_data, P.Connect: self._on_connect,
            P.Reverse: self._on_reverse, P.Relay: self._on_relay, P.Ping: self._on_ping,
            P.Pong: lambda s, m: None, P.Pm: self._on_pm, P.Join: self._on_join, P.Leave: self._on_leave,
            P.Say: self._on_say, P.ListRooms: self._on_list_rooms,
        }

    @classmethod
    async def create(cls, cfg: HubConfig) -> HubServer:
        hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1) if cfg.argon2_fast else None
        hub = cls(cfg, await UserStore.open(cfg.db_path, hasher))
        hub._owns_users = True
        return hub

    # ───────────── ciclo de vida ─────────────
    @property
    def port(self) -> int:
        return self._server.sockets[0].getsockname()[1]

    async def start(self) -> None:
        if self.cfg.relay_enabled:
            self.relay = Relay(self.cfg.relay_host, self.cfg.relay_port, self.cfg.relay_rate_bps,
                               self.cfg.relay_max_pairs, self.cfg.relay_wait, clock=self.clock)
            await self.relay.start()
        self._server = await serve(
            self._handler, self.cfg.host, self.cfg.port,
            max_size=self.cfg.max_message, ping_interval=None, compression=None,
        )
        log.info("hub escuchando en %s:%s", self.cfg.host, self.port)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            for s in list(self.sessions.values()):
                s.close(1001, "hub detenido")
            await self._server.wait_closed()
        if self.relay:
            await self.relay.stop()
        if self._owns_users:
            await self.users.close()

    # ───────────── conexión ─────────────
    def _client_ip(self, ws: ServerConnection) -> str:
        peer = ws.remote_address[0] if ws.remote_address else ""
        if self.cfg.trusted_proxy and peer == self.cfg.trusted_proxy:
            xff = ws.request.headers.get("X-Forwarded-For") if ws.request else None
            if xff:  # el último elemento es el que añadió nuestro proxy
                return xff.split(",")[-1].strip()
        return peer

    async def _handler(self, ws: ServerConnection) -> None:
        sess: Session | None = None
        try:
            sess = await self._login(ws)
            if sess is not None:
                await self._run(sess)
        except ConnectionClosed:
            pass
        except Exception:
            log.exception("error inesperado en una sesión")
        finally:
            if sess is not None:
                for t in sess.tasks:
                    t.cancel()
                if self.sessions.get(sess.key) is sess:  # una sesión reemplazada no borra a la nueva
                    del self.sessions[sess.key]
                    for room in list(sess.rooms):
                        self._leave(sess, room)

    async def _login(self, ws: ServerConnection) -> Session | None:
        try:
            raw = await asyncio.wait_for(ws.recv(), self.cfg.login_timeout)
            msg = P.parse_hub(json.loads(raw))
        except (TimeoutError, ValueError, ProtocolError, TypeError):
            await ws.close(1008, "login requerido")
            return None
        if not isinstance(msg, P.Login):
            await ws.close(1008, "login requerido")
            return None

        async def reject(reason: str) -> None:
            await ws.send(json.dumps(P.LoginErr(reason).to_dict()))
            await ws.close(1000, reason)

        if msg.ver != P.PROTOCOL_VERSION:
            await reject("version")
            return None
        try:
            name = await self.users.authenticate(msg.user, msg.pw, msg.register)
        except AuthError as e:
            await reject(e.reason)
            return None

        sess = Session(user=name, ws=ws, ip=self._client_ip(ws), port=msg.port,
                       limits=UserLimits(self.clock), last_seen=self.clock())
        old = self.sessions.get(sess.key)
        self.sessions[sess.key] = sess  # sesión única: el login nuevo cierra la anterior
        if old is not None:
            old.close(4000, "sesión abierta en otro sitio")
        sess.tasks.append(asyncio.ensure_future(self._writer(sess)))
        sess.send(P.LoginOk(sess.ip))
        log.info("login de %s", name)
        return sess

    async def _writer(self, sess: Session) -> None:
        try:
            while True:
                item = await sess.out.get()
                await sess.ws.send(item if isinstance(item, str) else json.dumps(item, ensure_ascii=False))
        except (ConnectionClosed, asyncio.CancelledError):
            pass

    async def _watchdog(self, sess: Session) -> None:
        """Si hay silencio, ping; si sigue, desconectar (90 s por defecto)."""
        while True:
            await asyncio.sleep(self.cfg.ping_interval)
            idle = self.clock() - sess.last_seen
            if idle > self.cfg.idle_timeout:
                sess.close(1001, "inactividad")
                return
            if idle >= self.cfg.ping_interval:
                sess.send(P.Ping())

    async def _drop(self, sess: Session, code: int, reason: str) -> None:
        """Desconectar a un cliente que se porta mal, sin esperar a que lea lo que tenga pendiente."""
        sess.out = asyncio.Queue(OUT_QUEUE_MAX)  # lo que no se envió ya no importa
        try:
            await asyncio.wait_for(sess.ws.close(code, reason), 2.0)
        except TimeoutError:
            sess.ws.transport.abort()

    async def _run(self, sess: Session) -> None:
        sess.tasks.append(asyncio.ensure_future(self._watchdog(sess)))
        async for raw in sess.ws:
            sess.last_seen = self.clock()
            try:
                if not isinstance(raw, str):
                    raise ProtocolError("se esperaba texto")
                msg = P.parse_hub(json.loads(raw))
                handler = self._dispatch.get(type(msg))
                if handler is None:
                    raise ProtocolError("mensaje no permitido en este sentido")
            except (ValueError, ProtocolError, TypeError) as e:
                ref = ""
                if isinstance(raw, str):
                    try:
                        t = json.loads(raw).get("t")
                        ref = t if isinstance(t, str) else ""
                    except (ValueError, AttributeError):
                        pass
                sess.send(P.Error("protocol", ref))
                sess.protocol_errors += 1
                log.debug("mensaje inválido de %s: %s", sess.user, e)
                if sess.protocol_errors >= MAX_PROTOCOL_ERRORS:
                    await self._drop(sess, 1008, "demasiados errores de protocolo")
                    return
                continue
            if not sess.limits.allow(RATE_KIND.get(type(msg), "any")):
                sess.send(P.Error("rate_limit", msg.T))
                if sess.limits.strike():
                    await self._drop(sess, 1008, "rate limit")
                    return
                continue
            res = handler(sess, msg)
            if asyncio.iscoroutine(res):
                await res

    # ───────────── tokens ─────────────
    def _purge(self) -> None:
        now = self.clock()
        self.searches = {k: v for k, v in self.searches.items() if v[1] > now}
        self.browses = {k: v for k, v in self.browses.items() if v[2] > now}
        self.browse_next = {k: v for k, v in self.browse_next.items() if k in self.browses}
        self.connects = {k: v for k, v in self.connects.items() if v[2] > now}

    def _register(self, table: dict, tok: str, value: tuple) -> bool:
        """Guarda un token nuevo. False si ya existe uno vivo con ese nombre."""
        if len(table) > PURGE_ABOVE:
            self._purge()
        old = table.get(tok)
        if old is not None and old[-1] > self.clock():
            return False
        table[tok] = (*value, self.clock() + self.cfg.token_ttl)
        return True

    def _live(self, table: dict, tok: str) -> tuple | None:
        entry = table.get(tok)
        if entry is None:
            return None
        if entry[-1] <= self.clock():
            del table[tok]
            return None
        return entry

    def _find(self, name: str) -> Session | None:
        return self.sessions.get(name.lower())

    # ───────────── manejadores ─────────────
    def _on_status(self, sess: Session, m: P.Status) -> None:
        sess.files, sess.folders = max(0, m.files), max(0, m.folders)

    def _on_ping(self, sess: Session, m: P.Ping) -> None:
        sess.send(P.Pong())

    def _on_search(self, sess: Session, m: P.Search) -> None:
        if not self._register(self.searches, m.tok, (sess.key,)):
            sess.send(P.Error("bad_token", "search"))
            return
        # se serializa una sola vez para todos los destinatarios
        out = json.dumps(P.SearchIn(m.tok, sess.user, m.q).to_dict(), ensure_ascii=False)
        for other in self.sessions.values():
            if other is not sess:
                other.send(out)

    def _on_results(self, sess: Session, m: P.Results) -> None:
        entry = self._live(self.searches, m.tok)
        if entry is None or entry[0] != m.to.lower() or entry[0] == sess.key:
            return  # token desconocido, caducado, de otro destinatario o de uno mismo: se descarta
        target = self._find(m.to)
        if target is not None:
            target.send(P.ResultsIn(m.tok, sess.user, m.items, m.slots, m.queue))

    # ───────────── chat (Fase 9): todo en memoria, sin historial ─────────────
    def _on_pm(self, sess: Session, m: P.Pm) -> None:
        target = self._find(m.to)
        if target is None or target is sess:
            sess.send(P.Error("user_offline", "pm"))
            return
        target.send(P.PmIn(sess.user, m.text))

    def _members(self, key: str) -> list[Session]:
        entry = self.rooms.get(key)
        return [s for u in (entry[1] if entry else ()) if (s := self.sessions.get(u)) is not None]

    def _on_join(self, sess: Session, m: P.Join) -> None:
        key = m.room.lower()
        if key in sess.rooms:
            return
        entry = self.rooms.get(key)
        if len(sess.rooms) >= P.MAX_ROOMS_PER_USER or (entry and len(entry[1]) >= P.MAX_ROOM_USERS):
            sess.send(P.Error("room_limit", "join"))
            return
        if entry is None:
            entry = self.rooms[key] = (m.room, set())
        entry[1].add(sess.key)
        sess.rooms.add(key)
        names = sorted(self.sessions[u].user for u in entry[1] if u in self.sessions)
        sess.send(P.RoomUsers(entry[0], names))
        self._announce(key, entry[0], sess, True)

    def _leave(self, sess: Session, key: str) -> None:
        entry = self.rooms.get(key)
        sess.rooms.discard(key)
        if entry is None:
            return
        entry[1].discard(sess.key)
        if not entry[1]:
            del self.rooms[key]  # una sala vacía desaparece
            return
        self._announce(key, entry[0], sess, False)

    def _announce(self, key: str, room: str, sess: Session, joined: bool) -> None:
        """Avisa a la sala de una entrada/salida. En las grandes se agrupan: avisar de una en una cuesta N²
        mensajes (1000 usuarios entrando a la vez bloqueaban el hub casi un minuto)."""
        members = self._members(key)
        if len(members) <= PRESENCE_BATCH_ABOVE and key not in self._pending:
            out = json.dumps(P.RoomPresence(room, sess.user, joined).to_dict(), ensure_ascii=False)
            for other in members:
                if other is not sess:
                    other.send(out)
            return
        joins, lefts = self._pending.setdefault(key, (room, {}, {}))[1:]
        if joined:
            lefts.pop(sess.user, None)
            joins[sess.user] = None
        else:
            joins.pop(sess.user, None)
            lefts[sess.user] = None
        if key not in self._flushing:
            self._flushing.add(key)
            asyncio.get_running_loop().call_later(PRESENCE_DELAY, self._flush_presence, key)

    def _flush_presence(self, key: str) -> None:
        self._flushing.discard(key)
        pending = self._pending.pop(key, None)
        if pending is None:
            return
        room, joins, lefts = pending
        out = json.dumps(P.RoomDelta(room, list(joins), list(lefts)).to_dict(), ensure_ascii=False)
        for member in self._members(key):
            member.send(out)

    def _on_leave(self, sess: Session, m: P.Leave) -> None:
        self._leave(sess, m.room.lower())

    def _on_say(self, sess: Session, m: P.Say) -> None:
        key = m.room.lower()
        if key not in sess.rooms:
            sess.send(P.Error("not_in_room", "say"))
            return
        out = json.dumps(P.RoomIn(self.rooms[key][0], sess.user, m.text).to_dict(), ensure_ascii=False)
        for member in self._members(key):  # incluido el que habla: todos ven el mismo orden
            member.send(out)

    def _on_list_rooms(self, sess: Session, m: P.ListRooms) -> None:
        top = sorted(self.rooms.values(), key=lambda e: -len(e[1]))[:100]
        sess.send(P.RoomList([{"name": name, "users": len(users)} for name, users in top]))

    def _on_browse(self, sess: Session, m: P.Browse) -> None:
        target = self._find(m.to)
        if target is None or target is sess:
            sess.send(P.Error("user_offline", "browse"))
            return
        if not self._register(self.browses, m.tok, (sess.key, target.key)):
            sess.send(P.Error("bad_token", "browse"))
            return
        target.send(P.BrowseIn(m.tok, sess.user))

    def _on_browse_data(self, sess: Session, m: P.BrowseData) -> None:
        entry = self._live(self.browses, m.tok)
        if entry is None or entry[1] != sess.key or entry[0] != m.to.lower():
            sess.send(P.Error("bad_token", "browse_data"))
            return
        if m.part != self.browse_next.get(m.tok, 0):  # las partes llegan en orden y una sola vez
            sess.send(P.Error("bad_token", "browse_data"))
            return
        if m.part + 1 >= m.parts:
            del self.browses[m.tok]  # una respuesta por petición (con todas sus partes)
            self.browse_next.pop(m.tok, None)
        else:
            self.browse_next[m.tok] = m.part + 1
        requester = self._find(m.to)
        if requester is not None:
            requester.send(P.BrowseDataIn(m.tok, sess.user, m.data, m.total, m.part, m.parts))

    def _on_connect(self, sess: Session, m: P.Connect) -> None:
        target = self._find(m.to)
        if target is sess:
            sess.send(P.Error("bad_target", "connect"))
            return
        if target is None:
            sess.send(P.ConnectInfo("", m.to, "", 0, False))
            return
        tok = secrets.token_hex(16)  # también es la sal del canal cifrado entre peers: 128 bits
        self._register(self.connects, tok, (sess.key, target.key))
        target.send(P.ConnectIn(tok, sess.user, sess.ip, sess.port))  # antes: que U espere a D, no al revés
        sess.send(P.ConnectInfo(tok, target.user, target.ip, target.port, True))

    def _pair(self, sess: Session, tok: str, ref: str) -> Session | None:
        """El token debe estar vivo y haberlo creado `sess` (D) para hablar con B. Devuelve B."""
        entry = self._live(self.connects, tok)
        if entry is None or entry[0] != sess.key:
            sess.send(P.Error("bad_token", ref))
            return None
        other = self.sessions.get(entry[1])
        if other is None:
            sess.send(P.Error("user_offline", ref))
        return other

    def _on_reverse(self, sess: Session, m: P.Reverse) -> None:
        other = self._pair(sess, m.tok, "reverse")
        if other is None:
            return
        if sess.port == 0:
            sess.send(P.Error("no_listener", "reverse"))
            return
        other.send(P.ReverseIn(m.tok, sess.user, sess.ip, sess.port))

    def _on_relay(self, sess: Session, m: P.Relay) -> None:
        if self.relay is None:
            sess.send(P.Error("relay_disabled", "relay"))
            return
        other = self._pair(sess, m.tok, "relay")
        if other is None:
            return
        self.relay.allow(m.tok, self.cfg.token_ttl)
        port = self.cfg.relay_public_port or self.relay.port
        msg = P.RelayIn(m.tok, self.cfg.relay_public_host, port)
        sess.send(msg)
        other.send(msg)
