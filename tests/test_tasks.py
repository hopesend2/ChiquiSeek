"""`spawn`: las tareas en segundo plano no se pierden y sus errores llegan al log."""
from __future__ import annotations

import asyncio
import logging

from tgshare.client.events import EventBus, SharesChanged
from tgshare.common.tasks import spawn


async def _settle() -> None:
    for _ in range(3):
        await asyncio.sleep(0)


async def test_error_en_la_tarea_se_registra(caplog):
    async def boom():
        raise ValueError("kaput")

    with caplog.at_level(logging.ERROR):
        spawn(boom(), name="prueba")
        await _settle()
    rec = [r for r in caplog.records if "fallo en la tarea prueba" in r.getMessage()]
    assert rec and rec[0].exc_info and rec[0].exc_info[0] is ValueError


async def test_cancelada_no_se_registra(caplog):
    async def forever():
        await asyncio.sleep(60)

    with caplog.at_level(logging.ERROR):
        t = spawn(forever())
        await asyncio.sleep(0)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        await _settle()
    assert not caplog.records


async def test_owner_guarda_la_tarea_mientras_corre():
    owner: set = set()
    gate = asyncio.Event()

    async def wait():
        await gate.wait()

    t = spawn(wait(), owner=owner)
    await asyncio.sleep(0)
    assert t in owner
    gate.set()
    await _settle()
    assert t not in owner


async def test_suscriptor_async_que_falla_se_registra(caplog):
    bus = EventBus()

    async def bad(_e):
        raise RuntimeError("suscriptor roto")

    bus.subscribe(SharesChanged, bad)
    with caplog.at_level(logging.ERROR):
        bus.emit(SharesChanged())
        await _settle()
    assert any(r.exc_info and r.exc_info[0] is RuntimeError for r in caplog.records)
