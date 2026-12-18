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


@dataclass
class SearchResults:
    tok: str
    user: str
    items: list[dict]
    slots: int
    queue: int
    net: str = "slsk"


@dataclass
class BrowseResult:
    tok: str
    user: str
    items: list[dict]
    total: int = 0  # archivos que tiene el usuario; si es mayor que len(items), la lista llegó recortada
    net: str = "slsk"


@dataclass
class TransferUpdate:
    """Estado de una descarga o subida (la UI lo usa para su tabla de transferencias)."""

    direction: str  # "down" | "up"
    id: int  # contador interno de la transferencia
    peer: str
    name: str
    size: int
    done: int
    state: str  # queued|transferring|paused|done|failed|cancelled…
    speed: float = 0.0  # bytes/s
    error: str | None = None
    pos: int | None = None  # posición en la cola remota
    net: str = "slsk"


@dataclass
class TelegramStatus:
    state: str  # no_api | need_login | connected | offline
    reason: str | None = None


@dataclass
class PmReceived:
    user: str
    text: str
    net: str = "slsk"


@dataclass
class RoomMessage:
    room: str
    user: str
    text: str
    net: str = "slsk"


@dataclass
class RoomUsersEvent:
    room: str
    users: list[str]
    net: str = "slsk"


@dataclass
class RoomPresenceEvent:
    room: str
    user: str
    joined: bool
    net: str = "slsk"


@dataclass
class RoomListEvent:
    rooms: list[dict]
    net: str = "slsk"


@dataclass
class SlskStatus:
    """Estado de la sesión en la red Soulseek."""

    connected: bool
    user: str | None = None
    reason: str | None = None  # login_err, kicked, desconectado…


@dataclass
class WishHit:
    """Una búsqueda de la lista de deseos encontró archivos que no habías visto."""

    wish_id: int
    query: str
    user: str
    items: list[dict]


@dataclass
class DailyLimitReached:
    used: int
    limit: int


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[type, list[Callable[[Any], Any]]] = {}
        self._tasks: set[asyncio.Task] = set()

    def subscribe(self, event_type: type, cb: Callable[[Any], Any]) -> Callable[[], None]:
        """Registra `cb` (función normal o corrutina). Devuelve la función para darse de baja."""
        self._subs.setdefault(event_type, []).append(cb)
        def unsubscribe() -> None:
            if cb in self._subs.get(event_type, ()):  # darse de baja dos veces no es un error
                self._subs[event_type].remove(cb)

        return unsubscribe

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
