"""Fase 9: lista de deseos (búsquedas automáticas periódicas)."""
from __future__ import annotations

import asyncio
import time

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


async def test_wish_on_soulseek_only_new_and_rate_limited(tmp_path):
    from test_core import FakeSlsk

    from tgshare.client.events import SearchResults

    app = make_app(tmp_path, "solo")
    await app.start()
    try:
        app.slsk = FakeSlsk()
        app.slsk_wish_gap = 0.2
        await app.add_wish("tema")
        await app.add_wish("otra")
        hits: list[WishHit] = []
        app.bus.subscribe(WishHit, hits.append)
        t0 = time.monotonic()
        assert await app.run_wishes(gap=0.0) == 2  # sin hub, solo Soulseek
        assert time.monotonic() - t0 >= 0.2  # entre dos búsquedas de Soulseek hay una espera mínima
        assert [c for c in app.slsk.calls if c[0] == "search"] == [("search", "tema"), ("search", "otra")]
        item = {"net": "slsk", "id": "@@x\\a.mp3", "size": 5, "kind": "audio", "dur": None, "key": ""}
        res = SearchResults("slsk:7", "bob", [item], 1, 0, net="slsk")
        app.bus.emit(res)
        app.bus.emit(res)  # lo mismo otra vez: ya visto
        await asyncio.sleep(0.3)
        assert len(hits) == 1 and hits[0].user == "bob"
    finally:
        await app.stop()
