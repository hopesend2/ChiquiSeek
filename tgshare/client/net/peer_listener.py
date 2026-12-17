"""Servidor TCP de entrada para peers y verificación del `hello` (PLAN.md 6.2, 6.3).

El hub avisa de cada conexión esperada (`connect_in` → «`from` va a conectarse contigo con este `tok`»). Un
`hello` solo se acepta si su `tok` y su `user` coinciden con un aviso vivo (60 s); si no, se cierra
sin responder.
`handle_connection` sirve tanto para el listener como para conexiones abiertas hacia el relay.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from ...common.framing import FrameTooLarge, recv, send
from ...common.protocol import PROTOCOL_VERSION, Auth, Hello, ProtocolError, parse_peer
from ...common.secure import SecureError, accept_channel, tok_id
from .peer_auth import ACCEPTOR, OPENER, IdentityError, PeerAuth

log = logging.getLogger(__name__)

HELLO_TIMEOUT = 10.0
EXPECT_WAIT = 3.0  # el `connect_in` del hub puede llegar un poco después que la conexión del peer

PeerHandler = Callable[[asyncio.StreamReader, asyncio.StreamWriter, str], Awaitable[None]]


@dataclass
class Expectation:
    tok: str
    user: str
    kind: str  # "inbound": el peer nos pide archivos | "reverse": nosotros somos D y U conecta de vuelta
    expires: float
    future: asyncio.Future | None = field(default=None, repr=False)
    tid: bytes = field(default=b"", repr=False)

    def __post_init__(self) -> None:
        self.tid = tok_id(self.tok)


class PeerListener:
    def __init__(self, on_peer: PeerHandler, clock: Callable[[], float] = time.monotonic, ttl: float = 60.0,
                 expect_wait: float = EXPECT_WAIT, auth: PeerAuth | None = None):
        self.on_peer, self._clock, self.ttl, self.expect_wait = on_peer, clock, ttl, expect_wait
        self.auth = auth  # sin él no se comprueba la identidad (solo pruebas)
        self._expect: dict[str, Expectation] = {}
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task] = set()
        self.port = 0  # 0 = no hay listener

    # ───────────── avisos del hub ─────────────
    def _purge(self) -> None:
        now = self._clock()
        for tok in [t for t, e in self._expect.items() if e.expires <= now]:
            exp = self._expect.pop(tok)
            if exp.future is not None and not exp.future.done():
                exp.future.cancel()

    def expect_inbound(self, tok: str, user: str) -> None:
        """`connect_in`: `user` va a conectarse con este token (directo o por relay) y nos pedirá archivos."""
        self._purge()
        self._expect[tok] = Expectation(tok, user, "inbound", self._clock() + self.ttl)

    def take_inbound(self, tok: str, user: str) -> bool:
        """`reverse_in`: vamos a conectar nosotros; consume el aviso para que nadie más lo use."""
        exp = self._find(tok, user, "inbound")
        if exp is None:
            return False
        del self._expect[tok]
        return True

    def has_inbound(self, tok: str) -> bool:
        self._purge()
        exp = self._expect.get(tok)
        return exp is not None and exp.kind == "inbound"

    def expect_reverse(self, tok: str, user: str) -> asyncio.Future:
        """Somos D: esperamos que `user` conecte con este token. El futuro da (reader, writer)."""
        self._purge()
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._expect[tok] = Expectation(tok, user, "reverse", self._clock() + self.ttl, fut)
        return fut

    def forget(self, tok: str) -> None:
        exp = self._expect.pop(tok, None)
        if exp is not None and exp.future is not None and not exp.future.done():
            exp.future.cancel()

    def _find(self, tok: str, user: str, kind: str | None = None) -> Expectation | None:
        self._purge()
        exp = self._expect.get(tok)
        if exp is None or exp.user.lower() != user.lower() or (kind and exp.kind != kind):
            return None
        return exp

    # ───────────── servidor ─────────────
    async def start(self, host: str = "0.0.0.0", port: int = 0) -> None:
        self._server = await asyncio.start_server(self._accept, host, port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for tok in list(self._expect):
            self.forget(tok)
        self.port = 0

    async def _accept(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._tasks.add(task)
        try:
            await self.handle_connection(r, w)
        except asyncio.CancelledError:
            w.close()
        finally:
            self._tasks.discard(task)

    async def handle_connection(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        """Cifra el canal, lee el `hello`, lo valida y entrega la conexión (cierra sin responder si falla)."""
        handed_over = False
        try:
            try:
                r, w2, tok = await accept_channel(r, w, self._find_tok)
                hello = parse_peer(await asyncio.wait_for(recv(r), HELLO_TIMEOUT))
            except (TimeoutError, asyncio.IncompleteReadError, FrameTooLarge, ProtocolError, ValueError,
                    SecureError, ConnectionError):
                return
            if not isinstance(hello, Hello) or hello.v != PROTOCOL_VERSION or hello.tok != tok:
                return
            exp = self._find(tok, hello.user)
            if exp is None:
                log.debug("hello con token o usuario que no cuadran: se cierra")
                return
            if self.auth is not None:
                try:
                    await self.auth.verify(exp.user, OPENER, r.binding, hello.id, hello.sig)
                except IdentityError as e:
                    log.warning("identidad rechazada (%s)", e)
                    if exp.kind == "reverse" and exp.future is not None and not exp.future.done():
                        exp.future.set_exception(e)  # que D sepa el motivo sin esperar al tiempo límite
                        self._expect.pop(exp.tok, None)
                    return
                await send(w2, Auth(*self.auth.sign(ACCEPTOR, r.binding)).to_dict())
            del self._expect[exp.tok]  # un token vale para una sola conexión
            if exp.kind == "reverse":
                if exp.future is not None and not exp.future.done():
                    exp.future.set_result((r, w2))
                    handed_over = True  # D se queda con la conexión
                return
            await self.on_peer(r, w2, exp.user)
        except (ConnectionError, OSError):
            pass
        except Exception:
            log.exception("error atendiendo a un peer")
        finally:
            if not handed_over:
                w.close()

    async def _find_tok(self, tid: bytes) -> str | None:
        """Token esperado con identificador `tid` (espera al aviso del hub, que puede llegar tarde)."""
        deadline = self._clock() + self.expect_wait
        while True:
            self._purge()
            for exp in self._expect.values():
                if exp.tid == tid:
                    return exp.tok
            if self._clock() >= deadline:
                return None
            await asyncio.sleep(0.05)
