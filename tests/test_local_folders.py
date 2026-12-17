"""Fase 9: carpetas locales compartidas (como en Soulseek)."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from test_core import make_app

from tgshare.client.db import Database
from tgshare.client.events import SearchResults
from tgshare.client.shares.local_indexer import LocalIndexer, scan_folder


def make_tree(root: Path) -> None:
    (root / "Rock" / "Disco 1").mkdir(parents=True)
    (root / ".oculta").mkdir()
    (root / "Rock" / "Disco 1" / "tema uno.MP3").write_bytes(b"a" * 5000)
    (root / "Rock" / "portada.jpg").write_bytes(b"b" * 300)
    (root / "notas.txt").write_bytes(b"c" * 10)
    (root / "vacio.mp3").write_bytes(b"")
    (root / ".secreto.mp3").write_bytes(b"d" * 10)
    (root / ".oculta" / "x.mp3").write_bytes(b"e" * 10)


def test_scan_skips_hidden_and_empty_and_keeps_structure(tmp_path):
    make_tree(tmp_path)
    found = {(f.subdir, f.name): f for f in scan_folder(tmp_path)}
    assert set(found) == {("Rock/Disco 1", "tema uno.MP3"), ("Rock", "portada.jpg"), ("", "notas.txt")}
    assert found[("Rock/Disco 1", "tema uno.MP3")].kind == "audio"
    assert found[("Rock", "portada.jpg")].kind == "photo"
    assert found[("", "notas.txt")].kind == "document"


@pytest.fixture
async def env(tmp_path):
    db = await Database.open(tmp_path / "t.db")
    root = tmp_path / "Mi música"
    root.mkdir()
    make_tree(root)
    ix = LocalIndexer(db)
    yield db, ix, root
    await db.close()


async def test_index_search_and_incremental_rescan(env):
    db, ix, root = env
    cid = await ix.add_folder(root, alias="Colección")
    assert await ix.add_folder(root) == cid  # idempotente
    await db.set_shared(cid, True, types=["document", "audio", "video", "photo"])
    assert await ix.index_folder(cid) == (3, 0, 0)
    assert [r["name"] for r in await db.search_files("tema")] == ["tema uno.MP3"]
    assert [r["name"] for r in await db.search_files("coleccion")]  # el nombre de carpeta también se busca

    assert await ix.index_folder(cid) == (0, 0, 0)  # nada cambió
    (root / "nuevo.flac").write_bytes(b"n" * 100)
    (root / "notas.txt").write_bytes(b"c" * 99)  # cambia de tamaño
    os.remove(root / "Rock" / "portada.jpg")
    assert await ix.index_folder(cid) == (1, 1, 1)
    assert await db.search_files("portada") == []
    assert [r["name"] for r in await db.search_files("nuevo")] == ["nuevo.flac"]

    (root / "Rock" / "portada.jpg").write_bytes(b"b" * 300)  # reaparece
    assert await ix.index_folder(cid) == (0, 1, 0)
    assert len(await db.search_files("portada")) == 1


async def test_hidden_types_and_unshare(env):
    db, ix, root = env
    cid = await ix.add_folder(root)
    await db.set_shared(cid, True, types=["audio"])
    await ix.index_folder(cid)
    assert [r["name"] for r in await db.shared_files()] == ["tema uno.MP3"]  # solo audio visible
    await db.set_shared(cid, False)
    assert await db.shared_files() == []


async def test_missing_folder_becomes_unavailable_and_recovers(env, tmp_path):
    db, ix, root = env
    cid = await ix.add_folder(root)
    await db.set_shared(cid, True)
    await ix.index_folder(cid)
    moved = tmp_path / "movida"
    root.rename(moved)
    await ix.index_folder(cid)
    assert (await db.get_chat(cid))["available"] == 0 and await db.shared_files() == []
    moved.rename(root)
    await ix.index_folder(cid)
    assert (await db.get_chat(cid))["available"] == 1 and len(await db.shared_files()) == 3


async def test_telegram_refresh_does_not_disable_folders(env):
    from tgshare.client.telegram.source import TgChat

    db, ix, root = env
    cid = await ix.add_folder(root)
    await db.upsert_chats([TgChat(-100, "Canal", "channel", False, 1)])
    assert (await db.get_chat(cid))["available"] == 1


async def test_remove_folder_drops_the_index(env):
    db, ix, root = env
    cid = await ix.add_folder(root)
    await db.set_shared(cid, True)
    await ix.index_folder(cid)
    await db.remove_folder(cid)
    assert await db.get_chat(cid) is None and await db.search_files("tema") == []


async def test_download_a_local_file_through_the_hub(tmp_path, hub):
    alicia, bruno = make_app(tmp_path, "alicia"), make_app(tmp_path, "bruno")
    for a in (alicia, bruno):
        a.cfg.hub_url = f"ws://127.0.0.1:{hub.port}"
    root = tmp_path / "Mi música"
    root.mkdir()
    make_tree(root)
    payload = os.urandom(300_000)
    (root / "Rock" / "grande.mp3").write_bytes(payload)
    await alicia.start()
    await bruno.start()
    try:
        await alicia.connect_hub("alicia", "secreto1", register=True)
        await bruno.connect_hub("bruno", "secreto1", register=True)
        await alicia.add_local_folder(root, alias="Colección")
        for _ in range(100):
            if (await alicia.status())["files"] >= 3:
                break
            await asyncio.sleep(0.05)
        got: list[SearchResults] = []
        bruno.bus.subscribe(SearchResults, got.append)
        await bruno.search("grande")
        for _ in range(100):
            if got:
                break
            await asyncio.sleep(0.05)
        item = got[0].items[0]
        assert item["path"] == "Colección/Rock/grande.mp3"  # estructura de carpetas conservada
        did = await bruno.download("alicia", item)
        assert await bruno.downloads.wait(did, 10) == "done"
        dest = Path((await bruno.db.get_download(did))["local_path"])
        assert await asyncio.to_thread(dest.read_bytes) == payload
        # sin tocar Telegram ni su límite diario
        assert await alicia.uploads.used_today() == 0
    finally:
        await alicia.stop()
        await bruno.stop()


async def test_file_changed_on_disk_is_denied_not_corrupted(tmp_path, hub):
    alicia, bruno = make_app(tmp_path, "alicia"), make_app(tmp_path, "bruno")
    for a in (alicia, bruno):
        a.cfg.hub_url = f"ws://127.0.0.1:{hub.port}"
    root = tmp_path / "carpeta"
    root.mkdir()
    (root / "cambia.mp3").write_bytes(b"x" * 50_000)
    await alicia.start()
    await bruno.start()
    try:
        await alicia.connect_hub("alicia", "secreto1", register=True)
        await bruno.connect_hub("bruno", "secreto1", register=True)
        await alicia.add_local_folder(root)
        for _ in range(100):
            if (await alicia.status())["files"] == 1:
                break
            await asyncio.sleep(0.05)
        got: list[SearchResults] = []
        bruno.bus.subscribe(SearchResults, got.append)
        await bruno.search("cambia")
        for _ in range(100):
            if got:
                break
            await asyncio.sleep(0.05)
        (root / "cambia.mp3").write_bytes(b"y" * 60_000)  # cambia sin que alicia reescanee
        did = await bruno.download("alicia", got[0].items[0])
        assert await bruno.downloads.wait(did, 10) == "failed"
        assert (await bruno.db.get_download(did))["error"] == "gone"
    finally:
        await alicia.stop()
        await bruno.stop()
