"""Puente asyncio ↔ bucle de la GUI.

El núcleo (`core.App`) vive en un hilo propio con su bucle asyncio; la GUI vive en el hilo principal.
Así no dependemos de integraciones bucle-a-bucle (que cambian entre versiones de PyGObject y de Python):

- `submit(coro, ok, err)`: ejecuta una corrutina en el hilo asyncio y entrega el resultado en el hilo de la GUI.
- `on(bus, EventType, handler)`: los eventos del `EventBus` llegan al `handler` en el hilo de la GUI.
- `on_coalesced(...)`: como `on`, pero agrupa los eventos de una misma clave (solo llega el último por intervalo).

`post` es la función que ejecuta un callback en el hilo de la GUI (`GLib.idle_add` en la aplicación real;
en los tests, una cola propia).
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
from collections.abc import Callable, Coroutine, Hashable
from typing import Any

log = logging.getLogger(__name__)


class AsyncBridge:
    def __init__(self, post: Callable[[Callable[[], None]], None]):
        self.post = post
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="tgshare-asyncio", daemon=True)
        self._started = threading.Event()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        from ..trace import asyncio_exception_handler
        self.loop.set_exception_handler(asyncio_exception_handler)
        self.loop.call_soon(self._started.set)
        self.loop.run_forever()

    def start(self) -> None:
        self._thread.start()
        self._started.wait()

    def run_sync(self, coro: Coroutine, timeout: float | None = None) -> Any:
        """Bloquea el hilo llamante hasta terminar (arranque/cierre)."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def submit(self, coro: Coroutine, ok: Callable[[Any], None] | None = None,
               err: Callable[[BaseException], None] | None = None) -> concurrent.futures.Future:
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)

        def done(f: concurrent.futures.Future) -> None:
            if f.cancelled():
                return
            exc = f.exception()

            def deliver() -> None:
                try:
                    if exc is not None:
                        if err is not None:
                            err(exc)
                        else:
                            log.error("fallo no tratado en una tarea de la GUI", exc_info=exc)
                    elif ok is not None:
                        ok(f.result())
                except Exception:
                    log.exception("fallo en un callback de la GUI")

            self.post(deliver)

        fut.add_done_callback(done)
        return fut

    def on(self, bus, event_type: type, handler: Callable[[Any], None]) -> None:
        """Suscribe `handler` al bus; se ejecutará en el hilo de la GUI."""
        def forward(event: Any) -> None:
            def deliver() -> None:
                try:
                    handler(event)
                except Exception:
                    log.exception("fallo en un manejador de %s", event_type.__name__)

            self.post(deliver)

        bus.subscribe(event_type, forward)

    def on_coalesced(self, bus, event_type: type, handler: Callable[[Any], None],
                     key: Callable[[Any], Hashable], interval: float = 0.15) -> None:
        """Como `on`, pero con muchos eventos seguidos solo entrega el último de cada `key` por intervalo.

        Un estado terminal sustituye a los progresos anteriores de su clave, así que nunca se pierde.
        Se entrega con un único `post` por intervalo (no uno por evento) para no saturar la cola de GTK.
        """
        lock = threading.Lock()
        pending: dict[Hashable, Any] = {}
        scheduled = False

        def deliver(events: list[Any]) -> None:
            for event in events:
                try:
                    handler(event)
                except Exception:
                    log.exception("fallo en un manejador de %s", event_type.__name__)

        def flush() -> None:
            nonlocal scheduled
            with lock:
                events = list(pending.values())
                pending.clear()
                scheduled = False
            if events:
                self.post(lambda: deliver(events))

        def arm() -> None:  # siempre en el hilo asyncio
            self.loop.call_later(interval, flush)

        def forward(event: Any) -> None:
            nonlocal scheduled
            with lock:
                pending[key(event)] = event
                need = not scheduled
                scheduled = True
            if need:
                self.loop.call_soon_threadsafe(arm)

        bus.subscribe(event_type, forward)

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=5)
        if not self._thread.is_alive():
            self.loop.close()
