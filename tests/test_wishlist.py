"""Fase 9: lista de deseos (búsquedas automáticas periódicas)."""
from __future__ import annotations

import asyncio

import pytest
from test_core import make_app

from tgshare.client.db import Database
from tgshare.client.events import WishHit


@pytest.fixture
async def db(tmp_path):
    d = await Database.open(tmp_path / "t.db")
    yield d
    await d.close()


async def test_wish_crud_and_seen(db):
    a = await db.add_wish("  daft   punk ")
    assert await db.add_wish("DAFT PUNK") == a  # sin duplicados (ni por mayúsculas)
    b = await db.add_wish("jazz")
    assert [w["query"] for w in await db.list_wishes()] == ["daft punk", "jazz"]
    assert await db.wish_mark_seen(a, ["k1", "k2", "k1"]) == ["k1", "k2"]
    assert await db.wish_mark_seen(a, ["k2", "k3"]) == ["k3"]
    await db.set_wish_enabled(b, False)
    assert [w["id"] for w in await db.list_wishes(enabled_only=True)] == [a]
    await db.remove_wish(a)
    assert await db.wish_mark_seen(a, ["k1"]) == ["k1"]  # se olvidó lo visto
    with pytest.raises(ValueError):
        await db.add_wish("   ")


async def test_wish_reports_only_new_results(tmp_path, hub):
    alicia = make_app(tmp_path, "alicia", files=[("tema uno.mp3", 1000)])
    bruno = make_app(tmp_path, "bruno")
    for a in (alicia, bruno):
        a.cfg.hub_url = f"ws://127.0.0.1:{hub.port}"
    await alicia.start()
    await bruno.start()
    try:
        await alicia.connect_hub("alicia", "secreto1", register=True)
        await bruno.connect_hub("bruno", "secreto1", register=True)
        await alicia.list_chats()
        await alicia.apply_selection({-1001: (True, None, None)})
        for _ in range(100):
            if (await alicia.status())["files"] == 1:
                break
            await asyncio.sleep(0.05)
        hits: list[WishHit] = []
        bruno.bus.subscribe(WishHit, hits.append)
        await bruno.add_wish("tema")
        assert await bruno.run_wishes(gap=0.0) == 1
        for _ in range(100):
            if hits:
                break
            await asyncio.sleep(0.05)
        assert len(hits) == 1 and hits[0].user == "alicia" and hits[0].query == "tema"
        # segunda pasada: nada nuevo → ningún aviso
        await bruno.run_wishes(gap=0.0)
        await asyncio.sleep(0.5)
        assert len(hits) == 1
    finally:
        await alicia.stop()
        await bruno.stop()
