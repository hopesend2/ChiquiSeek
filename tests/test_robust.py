"""Fase 7: migración de grupo a supergrupo y reintentos de Telegram."""
from __future__ import annotations

import asyncio

from nodeutil import CHAT

from tgshare.client.config import Config, Paths
from tgshare.client.core import App
from tgshare.client.db import Database
from tgshare.client.events import SharesChanged, TelegramStatus
from tgshare.client.shares.indexer import Indexer
from tgshare.client.telegram.fake_source import FakeTelegramSource, make_file
from tgshare.client.telegram.source import TgChat

OLD = TgChat(-500, "Familia", "group", False, 4, migrated_to=-1009)
NEW = TgChat(-1009, "Familia", "supergroup", False, 4)


async def test_migracion_traslada_lo_compartido(tmp_path):
    db = await Database.open(tmp_path / "t.db")
    try:
        src = FakeTelegramSource([OLD.__class__(-500, "Familia", "group", False, 4)], [], authorized=True)
        await src.connect()
        ix = Indexer(db, src)
        await ix.refresh_chats()
        await db.set_shared(-500, True, alias="Fotos fam", types=["photo", "video"])
        # Telegram migra el grupo: aparece el supergrupo y el viejo apunta a él
        src.chats = [OLD, NEW]
        src.files[(-1009, 1)] = make_file(-1009, 1, "photo", name="a.jpg", size=10)
        await ix.refresh_chats()
        old, new = await db.get_chat(-500), await db.get_chat(-1009)
        assert not old["shared"] and new["shared"]
        assert new["alias"] == "Fotos fam" and new["types"] == "photo,video"
        await ix.index_all()
        assert await db.count_files(-1009) == 1
        # idempotente: otra pasada no vuelve a mover nada
        await db.set_shared(-1009, False)
        await ix.refresh_chats()
        assert not (await db.get_chat(-1009))["shared"]
    finally:
        await db.close()


async def test_migracion_ignora_protegido_o_no_compartido(tmp_path):
    db = await Database.open(tmp_path / "t.db")
    try:
        src = FakeTelegramSource([OLD, NEW], [], authorized=True)
        await src.connect()
        ix = Indexer(db, src)
        bus_events = []
        ix.bus.subscribe(SharesChanged, bus_events.append)
        await ix.refresh_chats()  # el viejo no estaba compartido
        assert not (await db.get_chat(-1009))["shared"] and not bus_events
    finally:
        await db.close()


async def test_telegram_reintenta_hasta_conectar(tmp_path):
    src = FakeTelegramSource([CHAT], [], authorized=True)
    src.available = False
    app = App(Paths(tmp_path / "a"), Config(api_id=1, api_hash="h"), lambda *_: src, tg_retry=(0.05, 0.1),
              upnp_factory=lambda port, **kw: _NoUpnp())
    states: list[str] = []
    app.bus.subscribe(TelegramStatus, lambda e: states.append(e.state))
    await app.start()
    try:
        assert app.tg_state == "offline"
        src.available = True
        for _ in range(100):
            if app.tg_state == "connected":
                break
            await asyncio.sleep(0.05)
        assert app.tg_state == "connected" and states[0] == "offline"
    finally:
        await app.stop()


class _NoUpnp:
    status = "disabled"

    async def open(self):
        return self.status

    async def close(self):
        pass
