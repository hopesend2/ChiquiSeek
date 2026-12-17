"""EventBus: suscripción a eventos del núcleo (sin Qt). La UI se suscribe; el núcleo emite."""
from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)


@dataclass
class IndexProgress:
    chat_id: int
    kind: str
    count: int  # archivos indexados en esta pasada para (chat, tipo)


@dataclass
class IndexDone:
    chat_id: int
    total: int  # archivos del chat en la base de datos


@dataclass
class IndexPaused:
    seconds: int  # FloodWait largo: el indexador espera y continúa


@dataclass
class SharesChanged:
    """El índice o la selección de chats cambió: hay que reconstruir el árbol."""

    chat_id: int | None = None


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[type, list[Callable[[Any], Any]]] = {}
        self._tasks: set[asyncio.Task] = set()

    def subscribe(self, event_type: type, cb: Callable[[Any], Any]) -> Callable[[], None]:
        """Registra `cb` (función normal o corrutina). Devuelve la función para darse de baja."""
        self._subs.setdefault(event_type, []).append(cb)
        return lambda: self._subs[event_type].remove(cb)

    def emit(self, event: Any) -> None:
        for cb in list(self._subs.get(type(event), ())):
            try:
                res = cb(event)
                if inspect.isawaitable(res):
                    task = asyncio.ensure_future(res)
                    self._tasks.add(task)
                    task.add_done_callback(self._tasks.discard)
            except Exception:
                log.exception("fallo en un suscriptor de %s", type(event).__name__)
