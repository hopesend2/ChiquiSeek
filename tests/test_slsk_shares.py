"""Tarea 11.2: compartidos de Soulseek servidos desde la BD (sin red)."""
from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest
from aioslsk.events import EventBus as SlskBus
from aioslsk.settings import Settings
from aioslsk.shares.utils import convert_items_to_file_data

from tgshare.client.db import Database
from tgshare.client.events import EventBus, SharesChanged
from tgshare.client.shares.local_indexer import LocalIndexer
from tgshare.client.shares.tree import ShareTree
from tgshare.client.slsk import _compat
from tgshare.client.slsk.shares import DbSharesManager, TgSharedItem
from tgshare.client.telegram.fake_source import make_file
from tgshare.client.telegram.source import TgChat

CH = TgChat(-1001, "Música", "channel", False, 5)
ALL = ["document", "audio", "video", "photo"]


@pytest.fixture
async def env(tmp_path):
    _compat.install()
    db = await Database.open(tmp_path / "t.db")
    await db.upsert_chats([CH])
    await db.set_shared(CH.chat_id, True, types=["document", "audio"])
    await db.add_files([make_file(-1001, 1, "audio", name="tema azul.mp3", size=4_000_000, duration=200),
                        make_file(-1001, 2, "document", name="tema notas.pdf", size=2000),
                        make_file(-1001, 3, "video", name="tema video.mp4", size=9000)], "Música")
    root = tmp_path / "Mis cosas"
    (root / "Rock").mkdir(parents=True)
    (root / "Rock" / "tema local.flac").write_bytes(b"x" * 777)
    ix = LocalIndexer(db)
    cid = await ix.add_folder(root, alias="Local")
    await db.set_shared(cid, True, types=ALL)
    await ix.index_folder(cid)
    bus = EventBus()
    tree = ShareTree(db, bus)
    mgr = DbSharesManager(Settings(credentials={"username": "u", "password": "p"}), SlskBus(), MagicMock(),
                          db=db, tree=tree, bus=bus, rebuild_delay=0.05)
    await mgr.rebuild()
    yield db, bus, mgr, cid
    await mgr.stop()
    await db.close()


def names(items):
    return sorted(i.get_remote_path() for i in items)


async def test_query_returns_both_kinds_with_alias_paths(env):
    _db, _bus, mgr, _cid = env
    visible, locked = mgr.query("tema", username="bob")
    assert locked == []
    assert names(visible) == [
        "@@Local\\Rock\\tema local.flac",
        "@@Música\\Audio\\tema azul.mp3",
        "@@Música\\Documentos\\tema notas.pdf",
    ]  # el vídeo no está entre los tipos elegidos
    assert mgr.query("noexiste")[0] == []


async def test_excluded_phrases_filter(env):
    mgr = env[2]
    visible, _ = mgr.query("tema", username="bob", excluded_search_phrases=["notas"])
    assert all("notas" not in i.filename for i in visible) and len(visible) == 2


async def test_ignored_user_gets_nothing(env):
    db, _bus, mgr, _cid = env
    await db.set_ignored("Bob")
    await mgr.refresh_ignored()
    assert mgr.query("tema", username="bob") == ([], [])
    assert len(mgr.query("tema", username="ana")[0]) == 3


async def test_telegram_item_not_on_disk_and_size_from_db(env):
    mgr = env[2]
    remote = "@@Música\\Audio\\tema azul.mp3"
    item = await mgr.get_shared_item(remote, "bob")  # no existe en disco y no falla
    assert isinstance(item, TgSharedItem) and item.get_absolute_path().startswith("tg://")
    assert await mgr.get_filesize(item) == 4_000_000
    local = await mgr.get_shared_item("@@Local\\Rock\\tema local.flac")
    assert not isinstance(local, TgSharedItem) and await mgr.get_filesize(local) == 777
    with pytest.raises(Exception, match="not found"):
        await mgr.get_shared_item("@@Música\\Audio\\otro.mp3")


async def test_shares_reply_lists_both(env):
    mgr = env[2]
    visible, locked = mgr.create_shares_reply("bob")
    assert locked == []
    files = {d.name: sorted((f.filename, f.filesize) for f in d.files) for d in visible}
    assert files["@@Música\\Audio"] == [("tema azul.mp3", 4_000_000)]
    assert files["@@Local\\Rock"] == [("tema local.flac", 777)]
    assert "@@Música" in files and "@@Local" in files
    # duración como atributo 1 (el item de Telegram no tiene fichero para leerla)
    audio = next(f for d in visible for f in d.files if f.filename == "tema azul.mp3")
    assert [(a.key, a.value) for a in audio.attributes] == [(1, 200)]
    assert [d.files[0].filename for d in mgr.create_directory_reply("@@Música\\Audio")] == ["tema azul.mp3"]


async def test_search_conversion_keeps_telegram_results(env):
    mgr = env[2]
    visible, _ = mgr.query("tema azul", username="bob")
    data = convert_items_to_file_data(visible, use_full_path=True)
    assert [(d.filename, d.filesize) for d in data] == [("@@Música\\Audio\\tema azul.mp3", 4_000_000)]


async def test_unshared_chat_disappears_after_sharesChanged(env):
    db, bus, mgr, _cid = env
    await db.set_shared(CH.chat_id, False)
    bus.emit(SharesChanged(CH.chat_id))
    bus.emit(SharesChanged(CH.chat_id))  # ráfaga: una sola reconstrucción
    assert len(mgr.query("tema")[0]) == 3  # aún no: hay retardo
    await asyncio.sleep(0.4)
    assert names(mgr.query("tema")[0]) == ["@@Local\\Rock\\tema local.flac"]
    assert [d.alias for d in mgr.shared_directories] == ["Local"]


async def test_type_unchecked_not_shown_and_checked_appears(env):
    db, bus, mgr, _cid = env
    await db.set_shared(CH.chat_id, True, types=["document", "audio", "video"])
    bus.emit(SharesChanged(CH.chat_id))
    await asyncio.sleep(0.4)
    assert any("video" in i.filename for i in mgr.query("tema video")[0])


async def test_alias_is_clean_and_unique(tmp_path):
    from tgshare.client.slsk.shares import clean_alias

    assert clean_alias("a\\b@@c/d", set()) == "a_bc_d"
    used: set[str] = set()
    assert [clean_alias("Rock", used), clean_alias("rock", used), clean_alias("", used)] == [
        "Rock", "rock (2)", "compartido"]


async def test_missing_path_is_a_constant_time_miss(env, monkeypatch):
    """Un par que pide miles de rutas inexistentes no puede disparar un recorrido lineal por el índice."""
    from aioslsk.shares.model import SharedDirectory

    mgr = env[2]
    hits = [i for d in mgr._shared_directories for i in d.items]
    assert hits and all(mgr.get_shared_item_cache(i.get_remote_path()) is i for i in hits)

    def scan(*_a, **_k):
        raise AssertionError("recorrido lineal")
    monkeypatch.setattr(SharedDirectory, "get_item_by_remote_path", scan)
    with pytest.raises(FileNotFoundError):
        mgr.get_shared_item_cache("@@comunidad condemor\\audio\\no existe.mp3", "TorMal")


async def test_rebuild_queries_the_db_once(env):
    db, _bus, mgr, _cid = env
    mgr.tree.invalidate()
    calls = 0
    original = db.shared_files

    async def spy():
        nonlocal calls
        calls += 1
        return await original()

    db.shared_files = spy
    try:
        await mgr.rebuild()
    finally:
        del db.shared_files
    assert calls == 1
    assert len(mgr._by_remote) == 3  # 2 de Telegram visibles + 1 local


async def test_concurrent_readers_share_one_load(env):
    db, _bus, mgr, _cid = env
    mgr.tree.invalidate()
    calls = 0
    original = db.shared_files

    async def spy():
        nonlocal calls
        calls += 1
        rows = await original()
        if calls == 1:
            mgr.tree.invalidate()  # cambia mientras se lee: hay que volver a leer
        return rows

    db.shared_files = spy
    try:
        a, b, c = await asyncio.gather(mgr.tree.items(), mgr.tree.items(), mgr.tree.items())
    finally:
        del db.shared_files
    assert a is b is c and calls == 2
