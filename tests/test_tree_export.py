import csv
import io
import json

import pytest

from tgshare.client.db import Database
from tgshare.client.events import EventBus, SharesChanged
from tgshare.client.shares.export import export_items
from tgshare.client.shares.tree import ShareTree, build_items, build_tree, totals
from tgshare.client.telegram.fake_source import make_file
from tgshare.client.telegram.source import TgChat


@pytest.fixture
async def db(tmp_path):
    d = await Database.open(tmp_path / "t.db")
    await d.upsert_chats([
        TgChat(-1, "Música Indie", "channel", False, 1),
        TgChat(-2, "Libros", "group", False, 1),
    ])
    await d.set_shared(-1, True)
    await d.set_shared(-2, True, alias="Libros SciFi", types=["document"])
    async with d.transaction():
        await d.add_files([
            make_file(-1, 1, "audio", name="Tema.mp3", size=100, duration=221),
            make_file(-1, 2, "document", name="partitura.pdf", size=50),
            make_file(-1, 3, "audio", name="Tema.mp3", size=70),  # duplicado de nombre
            make_file(-1, 4, "audio", name="tema.MP3", size=70),  # igual sin distinguir mayúsculas
            make_file(-1, 5, "photo", name="foto.jpg", size=1),  # tipo no seleccionado
            make_file(-1, 6, "document", name="oculto.pdf", size=1),  # se borrará
        ], "Música Indie")
        await d.add_files([make_file(-2, 1, "document", name="dune.epub", size=900)], "Libros SciFi")
        await d.mark_deleted(-1, [6])
    yield d
    await d.close()


async def test_paths_and_duplicates(db):
    items = build_items(await db.shared_files())
    paths = [i["path"] for i in items]
    assert paths == [
        "Música Indie/Audio/Tema.mp3",
        "Música Indie/Documentos/partitura.pdf",
        "Música Indie/Audio/Tema (3).mp3",
        "Música Indie/Audio/tema (4).MP3",
        "Libros SciFi/Documentos/dune.epub",
    ]
    first = items[0]
    assert first == {"id": first["id"], "path": paths[0], "size": 100, "kind": "audio", "dur": 221,
                     "key": "tg-d1", "local": None, "mtime": None}


async def test_new_file_does_not_rename_existing(db):
    before = {i["id"]: i["path"] for i in build_items(await db.shared_files())}
    async with db.transaction():
        await db.add_files([make_file(-1, 9, "audio", name="Tema.mp3")], "Música Indie")
    after = {i["id"]: i["path"] for i in build_items(await db.shared_files())}
    assert all(after[k] == v for k, v in before.items())
    assert len(after) == len(before) + 1


async def test_tree_and_totals(db):
    items = build_items(await db.shared_files())
    t = totals(items)
    assert (t.files, t.folders, t.size) == (5, 5, 100 + 50 + 70 + 70 + 900)  # 2 raíz + Audio + Documentos x2
    root = build_tree(items)
    top = root.sorted_children()
    assert [n.name for n in top] == ["Libros SciFi", "Música Indie"]
    indie = top[1]
    assert [n.name for n in indie.sorted_children()] == ["Audio", "Documentos"]
    assert [n.name for n in indie.children["Audio"].sorted_children()] == [
        "Tema (3).mp3", "tema (4).MP3", "Tema.mp3"]


async def test_share_tree_cache_and_invalidation(db):
    bus = EventBus()
    st = ShareTree(db, bus)
    first = await st.items()
    assert await st.items() is first  # cacheado
    await db.set_shared(-2, False)
    assert await st.items() is first  # aún no se ha invalidado
    bus.emit(SharesChanged())
    assert len(await st.items()) == 4


async def test_export_csv_and_json(db, tmp_path):
    items = build_items(await db.shared_files())
    await export_items(items, tmp_path / "l.csv")
    text = (tmp_path / "l.csv").read_text(encoding="utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text, newline="")))
    assert list(rows[0]) == ["path", "size", "kind", "dur"]
    assert rows[0] == {"path": "Música Indie/Audio/Tema.mp3", "size": "100", "kind": "audio", "dur": "221"}
    assert rows[1]["dur"] == "" and len(rows) == 5

    await export_items(items, tmp_path / "l.json")
    data = json.loads((tmp_path / "l.json").read_text(encoding="utf-8"))
    assert data[0] == {"path": "Música Indie/Audio/Tema.mp3", "size": 100, "kind": "audio", "dur": 221}
    assert data[1]["dur"] is None

    with pytest.raises(ValueError):
        await export_items(items, tmp_path / "x.txt", "xml")
