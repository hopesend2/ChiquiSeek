import pytest

from tgshare.client.db import SCHEMA_VERSION, Database, ProtectedChat, UnknownChat
from tgshare.client.telegram.source import TgChat, TgFile

A = TgChat(-1001, "Música Indie", "channel", False, 5)
B = TgChat(-1002, "Libros", "supergroup", False, 9)
P = TgChat(-1003, "Secreto", "group", True, 2)


@pytest.fixture
async def db(tmp_path):
    d = await Database.open(tmp_path / "t.db")
    yield d
    await d.close()


async def test_schema_and_version(db):
    assert await db.schema_version() == SCHEMA_VERSION
    names = {r["name"] for r in await (await db.conn.execute("SELECT name FROM sqlite_master")).fetchall()}
    assert {"meta", "chats", "chat_sync", "files", "files_fts", "ignored_users"} <= names


async def test_reopen_keeps_data(tmp_path):
    d = await Database.open(tmp_path / "t.db")
    await d.upsert_chats([A])
    await d.close()
    d = await Database.open(tmp_path / "t.db")
    assert (await d.get_chat(-1001))["title"] == "Música Indie"
    assert await d.schema_version() == SCHEMA_VERSION
    await d.close()


async def test_upsert_preserves_share_settings_and_marks_unavailable(db):
    await db.upsert_chats([A, B])
    await db.set_shared(-1001, True, alias="Indie", types=["audio"])
    await db.upsert_chats([TgChat(-1001, "Música Indie 2", "channel", False, 6)])  # B desaparece
    a, b = await db.get_chat(-1001), await db.get_chat(-1002)
    got = (a["title"], a["shared"], a["alias"], a["types"], a["available"])
    assert got == ("Música Indie 2", 1, "Indie", "audio", 1)
    assert b["available"] == 0
    await db.upsert_chats([A, B])  # vuelve
    assert (await db.get_chat(-1002))["available"] == 1


async def test_protected_cannot_be_shared(db):
    await db.upsert_chats([P])
    with pytest.raises(ProtectedChat):
        await db.set_shared(-1003, True)
    assert (await db.get_chat(-1003))["shared"] == 0


async def test_chat_becoming_protected_is_unshared(db):
    await db.upsert_chats([A])
    await db.set_shared(-1001, True)
    await db.upsert_chats([TgChat(-1001, "Música Indie", "channel", True, 5)])
    assert (await db.get_chat(-1001))["shared"] == 0


async def test_set_shared_details(db):
    await db.upsert_chats([A])
    with pytest.raises(UnknownChat):
        await db.set_shared(-9, True)
    with pytest.raises(ValueError):
        await db.set_shared(-1001, True, types=["audio", "mp3"])
    with pytest.raises(ValueError):
        await db.set_shared(-1001, True, types=[])
    await db.set_shared(-1001, True, alias="  X  ", types=["video", "audio", "video"])
    c = await db.get_chat(-1001)
    assert (c["alias"], c["types"]) == ("X", "video,audio")
    await db.set_shared(-1001, False)  # no toca alias ni types
    c = await db.get_chat(-1001)
    assert (c["shared"], c["alias"], c["types"]) == (0, "X", "video,audio")
    await db.set_shared(-1001, True, alias="")  # vacío = volver al título
    assert (await db.get_chat(-1001))["alias"] is None


async def test_shared_chat_ids_and_list(db):
    await db.upsert_chats([A, B, P])
    await db.set_shared(-1002, True)
    assert await db.shared_chat_ids() == {-1002}
    assert [r["title"] for r in await db.list_chats()] == ["Libros", "Música Indie", "Secreto"]
    assert [r["chat_id"] for r in await db.list_chats(shared_only=True)] == [-1002]
    await db.upsert_chats([A, P])  # B ya no disponible → deja de contar
    assert await db.shared_chat_ids() == set()


async def test_meta(db):
    assert await db.get_meta("x") is None
    await db.set_meta("x", 5)
    await db.set_meta("x", 6)
    assert await db.get_meta("x") == "6"


async def test_newer_schema_rejected(tmp_path):
    d = await Database.open(tmp_path / "t.db")
    await d.set_meta("schema_version", SCHEMA_VERSION + 1)
    await d.close()
    with pytest.raises(RuntimeError):
        await Database.open(tmp_path / "t.db")


async def test_pm_log_keeps_last_messages_per_user(tmp_path):
    from tgshare.client.db import Database

    db = await Database.open(tmp_path / "p.db")
    for i in range(5):
        await db.add_pm("Bob", i % 2 == 0, f"m{i}")
    await db.add_pm("ana", False, "x")
    rows = await db.load_pms(per_user=3)
    assert [r["text"] for r in rows if r["user"] == "Bob"] == ["m2", "m3", "m4"]
    await db.delete_pms("bob")  # sin distinguir mayúsculas
    assert [r["user"] for r in await db.load_pms()] == ["ana"]
    await db.close()


def _tg_file(msg_id, chat_id=-1001):
    return TgFile(chat_id, msg_id, f"tg-d{msg_id}", "document", f"informe{msg_id}.pdf", 10, None,
                  "2024-01-01", None, None, None, None, None)


async def test_add_files_in_batches_dedups_and_indexes(db):
    await db.upsert_chats([A])
    await db.set_shared(-1001, True)
    async with db.transaction():
        assert await db.add_files([_tg_file(i) for i in range(1, 101)], "Música Indie") == 100
    batch = [_tg_file(i) for i in range(1, 1201)] + [_tg_file(i) for i in range(1100, 1201)]
    async with db.transaction():
        assert await db.add_files(batch, "Música Indie") == 1100  # 100 ya existían, 101 repetidos en el lote
    assert await db.count_files(-1001) == 1200
    for i in (1, 100, 101, 600, 1200):
        found = await db.search_files(f"informe{i}", limit=50)  # la búsqueda es por prefijo
        assert i in [r["msg_id"] for r in found]


async def test_mark_deleted_removes_from_search(db):
    await db.upsert_chats([A])
    await db.set_shared(-1001, True)
    async with db.transaction():
        await db.add_files([_tg_file(i) for i in range(1, 6)], "Música Indie")
        assert await db.mark_deleted(-1001, [2, 3, 99]) == 2
    assert await db.search_files("informe2") == []
    assert len(await db.search_files("informe4")) == 1


async def test_add_folder_concurrent_calls_create_one_row(db):
    import asyncio
    a, b = await asyncio.gather(db.add_folder("/datos/musica"), db.add_folder("/datos/musica"))
    assert a == b
    cur = await db.conn.execute(
        "SELECT COUNT(*) FROM chats WHERE kind='folder' AND path=?", ("/datos/musica",))
    assert (await cur.fetchone())[0] == 1
