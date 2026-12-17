"""Abrir una conexión con un peer: directa → inversa → relay (PLAN.md 6.3).

`connect()` devuelve `PeerConn(reader, writer, modo)` con el `hello` ya enviado y oculta los tres casos.
También atiende los avisos del hub cuando recibimos nosotros (U): `connect_in`, `reverse_in`, `relay_in`.
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass

from ...common import protocol as P
from ...common.framing import recv, send
from ...common.secure import SecureError, SecureReader, SecureWriter, open_channel
from .hub_client import HubClient
from .peer_auth import ACCEPTOR, OPENER, IdentityError, PeerAuth
from .peer_listener import PeerListener

log = logging.getLogger(__name__)

MODES = ("direct", "reverse", "relay")


class PeerOffline(Exception):
    """El usuario no está conectado al hub."""


class ConnectFailed(Exception):
    """Ningún modo consiguió abrir la conexión."""


@dataclass
class PeerConn:
    reader: SecureReader
    writer: SecureWriter
    mode: str  # direct | reverse | relay


class Connector:
    def __init__(
        self,
        hub: HubClient,
        listener: PeerListener,
        *,
        info_timeout: float = 10.0,
        direct_timeout: float = 5.0,
        reverse_timeout: float = 8.0,
        relay_timeout: float = 10.0,
        auth: PeerAuth | None = None,
    ):
        self.hub, self.listener, self.auth = hub, listener, auth
        self.info_timeout, self.direct_timeout = info_timeout, direct_timeout
        self.reverse_timeout, self.relay_timeout = reverse_timeout, relay_timeout
        self._info: dict[str, deque[asyncio.Future]] = {}
        self._relay: dict[str, asyncio.Future] = {}
        self._tasks: set[asyncio.Task] = set()
        hub.on_message(P.ConnectInfo, self._on_connect_info)
        hub.on_message(P.ConnectIn, self._on_connect_in)
        hub.on_message(P.ReverseIn, self._on_reverse_in)
        hub.on_message(P.RelayIn, self._on_relay_in)
        hub.on_message(P.Error, self._on_error)

    @property
    def me(self) -> str:
        return self.hub.user or self.hub.username

    # ───────────── somos D: queremos bajar de `user` ─────────────
    async def connect(self, user: str, modes: tuple[str, ...] = MODES) -> PeerConn:
        info = await self._request_info(user)
        if not info.online:
            raise PeerOffline(user)
        tok = info.tok

        if "direct" in modes and info.port > 0:
            try:
                opening = asyncio.open_connection(info.ip, info.port)
                r, w = await asyncio.wait_for(opening, self.direct_timeout)
                return PeerConn(*await self._secure(r, w, tok, info.user), "direct")
            except (OSError, TimeoutError, SecureError, asyncio.IncompleteReadError) as e:
                log.info("conexión directa con %s fallida: %s", user, e)

        if "reverse" in modes and self.listener.port > 0:
            fut = self.listener.expect_reverse(tok, info.user)
            await self.hub.send(P.Reverse(tok))
            try:
                r, w = await asyncio.wait_for(fut, self.reverse_timeout)
                return PeerConn(r, w, "reverse")
            except IdentityError:
                self.listener.forget(tok)
                raise
            except (TimeoutError, asyncio.CancelledError) as e:
                if isinstance(e, asyncio.CancelledError) and not fut.cancelled():
                    raise
                self.listener.forget(tok)
                log.info("conexión inversa con %s fallida", user)

        if "relay" in modes:
            fut = asyncio.get_running_loop().create_future()
            self._relay[tok] = fut
            try:
                await self.hub.send(P.Relay(tok))
                host, port = await asyncio.wait_for(fut, self.relay_timeout)
                r, w = await asyncio.wait_for(asyncio.open_connection(host, port), self.direct_timeout)
                await send(w, P.RelayHello(tok, "D").to_dict())
                return PeerConn(*await self._secure(r, w, tok, info.user, self.relay_timeout), "relay")
            except (OSError, TimeoutError, ConnectFailed, SecureError, asyncio.IncompleteReadError) as e:
                log.info("relay con %s fallido: %s", user, e)
            finally:
                self._relay.pop(tok, None)

        raise ConnectFailed(user)

    async def _secure(self, r: asyncio.StreamReader, w: asyncio.StreamWriter, tok: str, user: str,
                      timeout: float | None = None,  # noqa: ASYNC109
                      ) -> tuple[SecureReader, SecureWriter]:
        """Abre el canal cifrado (ligado al token), manda el `hello` dentro y cierra el socket si falla."""
        try:
            sr, sw = await (open_channel(r, w, tok) if timeout is None else open_channel(r, w, tok, timeout))
            ident = self.auth.sign(OPENER, sr.binding) if self.auth else ("", "")
            await send(sw, P.Hello(P.PROTOCOL_VERSION, self.me, tok, *ident).to_dict())
            if self.auth is not None:  # el otro extremo también tiene que demostrar quién es
                try:
                    msg = P.parse_peer(await asyncio.wait_for(recv(sr), self.direct_timeout + 5))
                except (P.ProtocolError, ValueError) as e:
                    raise IdentityError(user, "missing") from e
                if not isinstance(msg, P.Auth):
                    raise IdentityError(user, "missing")
                await self.auth.verify(user, ACCEPTOR, sr.binding, msg.id, msg.sig)
            return sr, sw
        except BaseException:
            w.close()
            raise

    async def _request_info(self, user: str) -> P.ConnectInfo:
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        waiters = self._info.setdefault(user.lower(), deque())
        waiters.append(fut)
        try:
            await self.hub.send(P.Connect(user))
            return await asyncio.wait_for(fut, self.info_timeout)
        except TimeoutError as e:
            raise ConnectFailed(f"el hub no respondió sobre {user}") from e
        finally:
            if fut in waiters:
                waiters.remove(fut)

    # ───────────── avisos del hub ─────────────
    def _on_connect_info(self, m: P.ConnectInfo) -> None:
        waiters = self._info.get(m.user.lower())
        while waiters:
            fut = waiters.popleft()
            if not fut.done():
                fut.set_result(m)
                return

    def _on_connect_in(self, m: P.ConnectIn) -> None:
        """Somos U: `from` va a conectarse con este token (directo, tras reverse o por relay)."""
        self.listener.expect_inbound(m.tok, m.from_)

    def _on_reverse_in(self, m: P.ReverseIn) -> None:
        """Somos U y la conexión directa de D falló: conectamos nosotros a D y nos presentamos."""
        if not self.listener.take_inbound(m.tok, m.from_):
            return  # token que no esperábamos

        async def run() -> None:
            try:
                r, w = await asyncio.wait_for(asyncio.open_connection(m.ip, m.port), self.direct_timeout)
            except (OSError, TimeoutError) as e:
                log.info("no pude conectar con %s para la conexión inversa: %s", m.from_, e)
                return
            try:
                sr, sw = await self._secure(r, w, m.tok, m.from_)
                await self.listener.on_peer(sr, sw, m.from_)
            except IdentityError as e:
                log.warning("identidad rechazada (%s)", e)
            except (OSError, ConnectionError, TimeoutError, asyncio.IncompleteReadError):
                pass
            finally:
                w.close()

        self._spawn(run())

    def _on_relay_in(self, m: P.RelayIn) -> None:
        fut = self._relay.get(m.tok)
        if fut is not None:  # somos D
            if not fut.done():
                fut.set_result((m.host, m.port))
            return
        if not self.listener.has_inbound(m.tok):
            return

        async def run() -> None:  # somos U: nos presentamos al relay y esperamos el hello de D
            try:
                r, w = await asyncio.wait_for(asyncio.open_connection(m.host, m.port), self.direct_timeout)
                await send(w, P.RelayHello(m.tok, "U").to_dict())
            except (OSError, TimeoutError) as e:
                log.info("no pude conectar con el relay: %s", e)
                return
            await self.listener.handle_connection(r, w)

        self._spawn(run())

    def _on_error(self, m: P.Error) -> None:
        if m.ref_t == "relay":  # relay desactivado, token caducado…: no esperar al timeout
            for fut in self._relay.values():
                if not fut.done():
                    fut.set_exception(ConnectFailed(m.reason))

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
