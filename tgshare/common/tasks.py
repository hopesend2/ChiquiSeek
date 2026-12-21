"""Tareas en segundo plano con referencia fuerte y errores al log."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable

log = logging.getLogger(__name__)
_live: set[asyncio.Future] = set()


def spawn(aw: Awaitable, *, name: str | None = None, owner: set | None = None) -> asyncio.Future:
    """Lanza `aw` en el bucle actual. La tarea se guarda en `owner` (o en un conjunto global) hasta que
    termina, porque asyncio solo guarda referencias débiles. Si falla se registra con su traza; la
    cancelación no se registra."""
    task = asyncio.ensure_future(aw)
    if name and isinstance(task, asyncio.Task):
        task.set_name(name)
    bucket = _live if owner is None else owner
    bucket.add(task)

    def done(t: asyncio.Future) -> None:
        bucket.discard(t)
        if not t.cancelled() and (exc := t.exception()) is not None:
            log.error("fallo en la tarea %s", getattr(t, "get_name", lambda: "?")(), exc_info=exc)

    task.add_done_callback(done)
    return task
