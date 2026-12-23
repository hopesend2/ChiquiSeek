"""`SlskNet`: la red Soulseek como una red más de tgshare (PLAN.md 11.4).

Envuelve un `SoulSeekClient` de aioslsk con nuestros gestores de compartidos y de transferencias, y traduce
sus eventos a los del `EventBus` de tgshare (con `net="slsk"`). No guarda la contraseña.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import time
from collections.abc import Callable
from typing import Any

from aioslsk import events as E
from aioslsk.client import SoulSeekClient
from aioslsk.commands import (
    GetRoomListCommand,
    JoinRoomCommand,
    LeaveRoomCommand,
    PeerGetSharesCommand,
    PrivateMessageCommand,
    RoomMessageCommand,
)
from aioslsk.exceptions import AuthenticationError, PeerConnectionError
from aioslsk.network.network import Network
from aioslsk.settings import Settings
from aioslsk.transfer.cache import TransferShelveCache
from aioslsk.transfer.model import Transfer, TransferDirection
from aioslsk.transfer.state import TransferState

from ..config import Config, Paths, save_config
from ..events import (
    BrowseResult,
    EventBus,
    PmReceived,
    RoomListEvent,
    RoomMessage,
    RoomPresenceEvent,
    RoomUsersEvent,
    SearchResults,
    SlskStatus,
    TransferUpdate,
)
from ..shares.tree import ShareTree
from . import _compat, mapping
from .shares import DbSharesManager
from .transfers import TgTransferManager

log = logging.getLogger(__name__)

NET = mapping.NET
SLSK_ID_BASE = 1_000_000_000
DOWNLOAD_STALL_SECS = 150  # descarga «en curso» sin recibir ni un byte durante tanto → se corta (reanudable)
PEER_ADDRESS_TIMEOUT = 20  # espera máxima a que el servidor diga la dirección de un par
QUEUE_POLL_SECS = 30  # cada cuánto se pregunta a los pares nuestro puesto en su cola


class LoginRejected(Exception):
    """El servidor de Soulseek rechazó el acceso. `reason` = INVALIDPASS, INVALIDUSERNAME, INVALIDVERSION…"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def split_server(spec: str) -> tuple[str, int]:
    host, _, port = spec.rpartition(":")
    return (host, int(port)) if host and port.isdigit() else (spec, 2416)


class TgNetwork(Network):
    """`Network` que no completa respuestas esperadas que ya terminaron.

    En aioslsk, si un waiter ya estaba cancelado (timeout) o resuelto, `set_result` lanza
    `InvalidStateError`, se aborta el bucle y el resto de waiters de esa respuesta se queda sin completar
    (conexiones que «fallan»)."""

    async def on_message_received(self, message, connection):
        if message.__class__ in self._MESSAGE_MAP:
            await self._MESSAGE_MAP[message.__class__](message, connection)
        await self._event_bus.emit(E.MessageReceivedEvent(message, connection))
        for expected in list(self._expected_response_futures):
            if not expected.done() and expected.matches(connection, message):
                expected.set_result((connection, message))

    async def _get_peer_address(self, username):
        """aioslsk espera la respuesta sin límite: si el servidor no contesta (o se reconecta), la tarea que
        responde a esa búsqueda se queda para siempre en memoria con todos sus resultados."""
        try:
            async with asyncio.timeout(PEER_ADDRESS_TIMEOUT):
                return await super()._get_peer_address(username)
        except TimeoutError as e:
            raise PeerConnectionError(f"no address reply for user : {username}") from e


class TgSoulSeekClient(SoulSeekClient):
    """`SoulSeekClient` con los gestores de tgshare (compartidos desde la BD, subidas desde Telegram)."""

    def __init__(self, settings: Settings, *, net: SlskNet, transfer_cache):
        _compat.install()  # parches globales de aioslsk (idempotente)
        self._tg = net  # los create_* se llaman desde el constructor base
        super().__init__(settings, transfer_cache=transfer_cache)

    def create_network(self):
        return TgNetwork(self.settings, self.events)

    def create_shares_manager(self, cache, executor_factory=None):
        n = self._tg
        return DbSharesManager(
            self.settings, self.events, self.network, db=n.db, tree=n.tree, bus=n.bus,
            cache=cache, executor_factory=executor_factory)

    def create_transfer_manager(self, cache):
        n = self._tg
        return TgTransferManager(
            self.settings, self.events, self.users, self.shares, self.network, cache=cache,
            db=n.db, streamer=n.streamer, uploads=n.uploads, bus=n.bus)


ClientFactory = Callable[[Settings, "SlskNet"], Any]


class SlskNet:
    def __init__(self, paths: Paths, cfg: Config, db, tree: ShareTree, bus: EventBus, streamer, uploads,
                 client_factory: ClientFactory | None = None):
        self.paths, self.cfg, self.db, self.tree, self.bus = paths, cfg, db, tree, bus
        self.streamer, self.uploads = streamer, uploads
        self._factory = client_factory or self._default_factory
        self.client: Any = None
        self.user: str | None = None
        self._by_n: dict[int, Transfer] = {}
        self._n_of: dict[int, int] = {}  # id(Transfer) -> n
        self._next = 0
        self._queue_task: asyncio.Task | None = None
        self._dl_seen: dict[int, tuple[int, float]] = {}  # id(Transfer) -> (bytes, desde cuándo)

    # ───────────── ciclo de vida ─────────────
    def build_settings(self, username: str, password: str) -> Settings:
        cfg = self.cfg
        if not cfg.slsk_port:  # Soulseek anuncia el puerto al servidor: se elige uno libre y se conserva
            cfg.slsk_port = free_port()
            save_config(self.paths, cfg)
        host, port = split_server(cfg.slsk_server)
        return Settings(
            credentials={"username": username, "password": password},
            network={
                "server": {"hostname": host, "port": port, "reconnect": {"auto": True}},
                "listening": {"port": cfg.slsk_port, "obfuscated_port": cfg.slsk_port + 1},
                "peer": {"obfuscate": False},
                "upnp": {"enabled": cfg.upnp},
                "limits": {"upload_speed_kbps": cfg.upload_speed_kbps,
                           "download_speed_kbps": cfg.download_speed_kbps},
            },
            # los resultados llegan por evento: guardarlos también en aioslsk los retendría toda la sesión
            searches={"send": {"store_results": False}},
            transfers={"limits": {"upload_slots": cfg.max_uploads}},
            shares={"scan_on_start": False, "download": str(self.paths.download_dir(cfg))},
        )

    def _default_factory(self, settings: Settings, net: SlskNet) -> SoulSeekClient:
        folder = self.paths.data_dir / "slsk"
        folder.mkdir(parents=True, exist_ok=True)
        return TgSoulSeekClient(settings, net=net, transfer_cache=TransferShelveCache(str(folder)))

    async def start(self, username: str, password: str) -> None:
        """Conecta y entra en Soulseek. Un nombre libre crea la cuenta. Lanza `LoginRejected`."""
        if self.client is not None:
            await self.stop()
        self.client = self._factory(self.build_settings(username, password), self)
        self._register()
        try:
            await self.client.start()
            await self.client.login()
        except AuthenticationError as e:
            await self._abort_start()
            self.bus.emit(SlskStatus(False, None, "login_err"))
            raise LoginRejected(e.reason or "unknown") from e
        except BaseException:
            await self._abort_start()
            raise
        self.user = username
        self._queue_task = asyncio.create_task(self._poll_queue_places())

    async def _abort_start(self) -> None:
        client, self.client = self.client, None
        if client is not None:
            try:
                await client.stop()
            except Exception:
                log.exception("error al cerrar el cliente de Soulseek tras un fallo")

    async def stop(self) -> None:
        task, self._queue_task = self._queue_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)  # que no siga usando un cliente ya parado
        client, self.client = self.client, None
        if client is not None:
            await client.stop()
        self.user = None
        self._by_n.clear()
        self._n_of.clear()
        self._dl_seen.clear()
        self.bus.emit(SlskStatus(False, None, "desconectado"))

    async def _poll_queue_places(self) -> None:
        """Pregunta periódicamente el puesto en la cola remota de cada descarga en espera."""
        while True:
            await asyncio.sleep(QUEUE_POLL_SECS)
            for job in (self.refresh_queue_places, self.sweep_stalled_downloads):
                try:
                    await job()
                except Exception:
                    log.exception("fallo en el sondeo de transferencias")

    async def sweep_stalled_downloads(self, now: float | None = None) -> None:
        """Corta las descargas que figuran «transfiriendo» pero no reciben datos (par callado con el socket
        abierto): pasan a incompleta y se pueden reanudar. aioslsk tiene un timeout de lectura, pero en la
        práctica una descarga puede quedarse así indefinidamente."""
        client = self.client
        if client is None:
            return
        now = time.monotonic() if now is None else now
        seen: dict[int, tuple[int, float]] = {}
        stalled = []
        for t in list(client.transfers.get_downloading()):
            if t.state.VALUE != TransferState.DOWNLOADING:
                continue
            old = self._dl_seen.get(id(t))
            same = old is not None and old[0] == t.bytes_transfered
            seen[id(t)] = old if same else (t.bytes_transfered, now)
            if now - seen[id(t)][1] >= DOWNLOAD_STALL_SECS:
                stalled.append(t)
        self._dl_seen = seen
        for t in stalled:
            log.warning("descarga atascada sin datos, se corta | usuario=%s remoto=%r recibido=%s",
                        t.username, t.remote_path, t.bytes_transfered)
            self._dl_seen.pop(id(t), None)
            for task in t.cancel_tasks():
                task.cancel()
            await t.state.incomplete()
            self._emit_transfer(t)

    async def refresh_queue_places(self) -> None:
        client = self.client
        if client is None:
            return
        for t in list(self._by_n.values()):
            if (t.direction != TransferDirection.DOWNLOAD or not t.remotely_queued
                    or t.state.VALUE != TransferState.QUEUED):
                continue
            try:
                place = await client.transfers.request_place_in_queue(t)
            except Exception as e:  # par desconectado o sin respuesta: se reintenta en el próximo ciclo
                log.debug("sin puesto en cola de %s: %r", t.remote_path, e)
                continue
            if place is not None:
                self._emit_transfer(t)

    @property
    def connected(self) -> bool:
        return self.client is not None and getattr(self.client, "session", None) is not None

    def apply_cfg(self, cfg: Config) -> None:
        """Ajustes que se pueden cambiar con la sesión abierta (el puerto exige reiniciar)."""
        self.cfg = cfg
        if self.client is None:
            return
        st = self.client.settings
        st.transfers.limits.upload_slots = cfg.max_uploads
        st.network.limits.upload_speed_kbps = cfg.upload_speed_kbps
        st.network.limits.download_speed_kbps = cfg.download_speed_kbps
        st.shares.download = str(self.paths.download_dir(cfg))

    async def refresh_ignored(self) -> None:
        shares = getattr(self.client, "shares", None)
        if hasattr(shares, "refresh_ignored"):
            await shares.refresh_ignored()

    # ───────────── puente de eventos (aioslsk → tgshare) ─────────────
    def _register(self) -> None:
        # aioslsk guarda los oyentes con referencia débil: deben ser métodos de este objeto.
        ev = self.client.events
        for cls, cb in (
            (E.SessionInitializedEvent, self._on_session), (E.SessionDestroyedEvent, self._on_session_end),
            (E.KickedEvent, self._on_kicked), (E.SearchResultEvent, self._on_result),
            (E.UserSharesReplyEvent, self._on_listing), (E.TransferAddedEvent, self._on_transfer_added),
            (E.TransferRemovedEvent, self._on_transfer_removed), (E.TransferProgressEvent, self._on_progress),
            (E.PrivateMessageEvent, self._on_pm), (E.RoomMessageEvent, self._on_room_message),
            (E.RoomJoinedEvent, self._on_room_joined), (E.RoomLeftEvent, self._on_room_left),
            (E.RoomListEvent, self._on_room_list),
        ):
            ev.register(cls, cb)

    async def _on_session(self, e) -> None:
        name = getattr(getattr(e.session, "user", None), "name", None) or self.user
        self.bus.emit(SlskStatus(True, name))

    async def _on_session_end(self, _e) -> None:
        self.bus.emit(SlskStatus(False, self.user, "desconectado"))

    async def _on_kicked(self, _e) -> None:
        self.bus.emit(SlskStatus(False, self.user, "kicked"))

    async def _on_result(self, e) -> None:
        r = e.result
        items = mapping.result_items(r.shared_items)  # los bloqueados (locked_results) no se muestran
        if items:
            self.bus.emit(SearchResults(f"slsk:{e.query.ticket}", r.username, items,
                                        1 if r.has_free_slots else 0, r.queue_size, net=NET))

    async def _on_listing(self, e) -> None:
        items = mapping.listing_items(e.directories)
        self.bus.emit(BrowseResult(f"slsk:b:{e.user.name}", e.user.name, items, len(items), net=NET))

    # transferencias
    def _id_of(self, t: Transfer) -> int:
        n = self._n_of.get(id(t))
        if n is None:
            self._next += 1
            n = SLSK_ID_BASE + self._next
            self._n_of[id(t)] = n
            self._by_n[n] = t
        return n

    def _emit_transfer(self, t: Transfer, state: str | None = None, speed: float = 0.0) -> None:
        mine = t.direction == TransferDirection.UPLOAD
        state = state or mapping.map_state(t.state.VALUE, t.remotely_queued)
        name = t.remote_path.replace("\\", "/").rsplit("/", 1)[-1]
        err = t.fail_reason if state == "failed" else None
        self.bus.emit(TransferUpdate("up" if mine else "down", self._id_of(t), t.username, name,
                                     t.filesize or 0, t.bytes_transfered, state, speed, err,
                                     pos=t.place_in_queue, net=NET))

    async def _on_transfer_added(self, e) -> None:
        self._emit_transfer(e.transfer)

    async def _on_transfer_removed(self, e) -> None:
        self._emit_transfer(e.transfer, "cancelled")

    async def _on_progress(self, e) -> None:
        for t, _before, now in e.updates:
            self._emit_transfer(t, mapping.map_state(now.state, t.remotely_queued), now.speed)

    # chat
    async def _on_pm(self, e) -> None:
        await self._log_pm(e.message.user.name, False, e.message.message)
        self.bus.emit(PmReceived(e.message.user.name, e.message.message, net=NET))

    async def _on_room_message(self, e) -> None:
        m = e.message
        self.bus.emit(RoomMessage(m.room.name, m.user.name, m.message, net=NET))

    async def _on_room_joined(self, e) -> None:
        if e.user is None:  # entramos nosotros: lista completa
            self.bus.emit(RoomUsersEvent(e.room.name, [u.name for u in e.room.users], net=NET))
        else:
            self.bus.emit(RoomPresenceEvent(e.room.name, e.user.name, True, net=NET))

    async def _on_room_left(self, e) -> None:
        if e.user is not None:
            self.bus.emit(RoomPresenceEvent(e.room.name, e.user.name, False, net=NET))

    async def _on_room_list(self, e) -> None:
        self.bus.emit(RoomListEvent([{"name": r.name, "users": r.user_count} for r in e.rooms], net=NET))

    # ───────────── acciones ─────────────
    async def search(self, query: str) -> str:
        req = await self.client.searches.search(query)
        return f"slsk:{req.ticket}"

    def forget_search(self, tok: str) -> None:
        """Deja de aceptar resultados de la búsqueda `tok`."""
        if self.client is not None:
            self.client.searches.requests.pop(int(tok.rsplit(":", 1)[-1]), None)

    async def browse(self, user: str) -> str:
        await self.client.execute(PeerGetSharesCommand(user))
        return f"slsk:b:{user}"

    async def download(self, user: str, item: dict) -> int:
        t = await self.client.transfers.download(user, item["id"])
        return self._id_of(t)

    def _transfer(self, did: int) -> Transfer:
        try:
            return self._by_n[did]
        except KeyError:
            raise KeyError(f"transferencia de Soulseek desconocida: {did}") from None

    async def pause(self, did: int) -> None:
        await self.client.transfers.pause(self._transfer(did))

    async def resume(self, did: int) -> None:
        await self.client.transfers.queue(self._transfer(did))

    async def cancel(self, did: int) -> None:
        await self.client.transfers.abort(self._transfer(did))

    # estados en los que quitar de la lista no cancela nada (aioslsk aborta antes de borrar)
    _REMOVABLE = (TransferState.COMPLETE, TransferState.ABORTED, TransferState.FAILED,
                  TransferState.INCOMPLETE)

    async def remove(self, did: int) -> bool:
        """Quita una transferencia YA terminada, fallida o cancelada de la lista de aioslsk.

        Devuelve False (sin tocar nada) si sigue en cola, en curso o pausada: `remove` la abortaría."""
        t = self._by_n.get(did)
        if t is None:
            return True  # ya no existe: para la GUI es como si estuviera quitada
        if t.state.VALUE not in self._REMOVABLE:
            log.info("no se quita %s de %s: sigue %s", t.remote_path, t.username, t.state.VALUE.name)
            return False
        try:
            await self.client.transfers.remove(t)
        finally:
            self._by_n.pop(did, None)
            self._n_of.pop(id(t), None)
        return True

    async def send_pm(self, user: str, text: str) -> None:
        await self.client.execute(PrivateMessageCommand(user, text))
        await self._log_pm(user, True, text)

    async def _log_pm(self, user: str, mine: bool, text: str) -> None:
        try:
            await self.db.add_pm(user, mine, text)
        except Exception:  # el historial es un extra: no debe romper el chat
            log.exception("no se pudo guardar el mensaje privado")

    async def join_room(self, room: str) -> None:
        await self.client.execute(JoinRoomCommand(room))

    async def leave_room(self, room: str) -> None:
        await self.client.execute(LeaveRoomCommand(room))

    async def say(self, room: str, text: str) -> None:
        await self.client.execute(RoomMessageCommand(room, text))

    async def list_rooms(self) -> None:
        await self.client.execute(GetRoomListCommand())


__all__ = ["SLSK_ID_BASE", "LoginRejected", "SlskNet"]
