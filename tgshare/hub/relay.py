"""Relay TCP de respaldo (PLAN.md 6.3 paso 4, 7.9).

Cada extremo se conecta, manda un frame RelayHello{tok, role} y el relay empareja por `tok` (un D y un U),
copiando bytes en ambos sentidos con un límite de velocidad compartido por el par. Solo acepta tokens que el
hub haya autorizado al enviar `relay_in`. Registra únicamente contadores, nunca contenido ni direcciones.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

from ..common.framing import FrameTooLarge, recv
from ..common.protocol import ProtocolError, RelayHello

log = logging.getLogger(__name__)

HELLO_TIMEOUT = 5.0
_Waiting = tuple[asyncio.StreamReader, asyncio.StreamWriter, asyncio.Event]
CHUNK = 16 * 1024


class Throttle:
    """Límite de bytes/s compartido por ambos sentidos de un par. `rate=0` = sin límite."""

    def __init__(self, rate: int):
        self.rate = rate
        self._next = time.monotonic()

    async def consume(self, n: int) -> None:
        if not self.rate:
            return
        now = time.monotonic()
        self._next = max(self._next, now) + n / self.rate
        delay = self._next - now - 1.0  # permite una ráfaga de ~1 s
        if delay > 0:
            await asyncio.sleep(delay)


class Relay:
    def __init__(self, host: str = "127.0.0.1", port: int = 0, rate_bps: int = 0, max_pairs: int = 20,
                 wait: float = 15.0, idle: float = 300.0, clock: Callable[[], float] = time.monotonic):
        self.host, self.port, self.rate_bps, self.max_pairs, self.wait = host, port, rate_bps, max_pairs, wait
        self.idle = idle  # un par sin tráfico durante tanto tiempo se corta
        self._clock = clock
        self._allowed: dict[str, float] = {}  # tok -> caducidad
        self._waiting: dict[tuple[str, str], _Waiting] = {}
        self.pairs_active = 0
        self.pairs_total = 0
        self.bytes_total = 0
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task] = set()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, self.host, self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def allow(self, tok: str, ttl: float) -> None:
        """El hub autoriza este token (lo llama al enviar relay_in)."""
        now = self._clock()
        self._allowed = {t: exp for t, exp in self._allowed.items() if exp > now}
        self._allowed[tok] = now + ttl

    async def _handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._tasks.add(task)
        try:
            await self._serve(r, w)
        except (asyncio.CancelledError, ConnectionError, OSError):
            pass
        finally:
            self._tasks.discard(task)
            w.close()

    async def _serve(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            hello = RelayHello.from_dict(await asyncio.wait_for(recv(r), HELLO_TIMEOUT))
        except (TimeoutError, asyncio.IncompleteReadError, FrameTooLarge, ProtocolError, ValueError):
            return
        now = self._clock()
        if self._allowed.get(hello.tok, 0) <= now:
            return  # token desconocido o caducado
        mine, other = (hello.tok, hello.role), (hello.tok, "U" if hello.role == "D" else "D")
        if mine in self._waiting:
            return  # ese rol ya está conectado
        if other in self._waiting:  # el otro extremo ya estaba esperando: emparejar
            if self.pairs_active >= self.max_pairs:
                return
            or_, ow, done = self._waiting.pop(other)
            del self._allowed[hello.tok]  # un token vale para un solo par
            self.pairs_active += 1
            self.pairs_total += 1
            try:
                throttle = Throttle(self.rate_bps)
                await asyncio.gather(self._pipe(r, ow, throttle), self._pipe(or_, w, throttle))
            finally:
                self.pairs_active -= 1
                ow.close()
                done.set()
            return
        done = asyncio.Event()
        self._waiting[mine] = (r, w, done)
        try:
            await asyncio.wait_for(done.wait(), self.wait)
        except TimeoutError:
            pass
        finally:
            self._waiting.pop(mine, None)

    async def _pipe(self, src: asyncio.StreamReader, dst: asyncio.StreamWriter, throttle: Throttle) -> None:
        try:
            while data := await asyncio.wait_for(src.read(CHUNK), self.idle):
                await throttle.consume(len(data))
                dst.write(data)
                await asyncio.wait_for(dst.drain(), self.idle)  # un extremo que no lee no atasca el par
                self.bytes_total += len(data)
        except (ConnectionError, OSError, TimeoutError):
            pass
        finally:  # cuando un sentido acaba, se cierra el otro extremo para que el par termine
            if dst.can_write_eof():
                try:
                    dst.write_eof()
                except OSError:
                    pass
            else:
                dst.close()
