import pytest

from tgshare.client.db import Database
from tgshare.client.telegram.fake_source import make_file
from tgshare.client.telegram.source import TgChat

CH = TgChat(-1001, "Música Indie", "channel", False, 5)


@pytest.fixture
async def db(tmp_path):
    d = await Database.open(tmp_path / "t.db")
    await d.upsert_chats([CH, TgChat(-1002, "Otro", "group", False, 1)])
    await d.set_shared(-1001, True, types=["document", "audio", "video"])
    yield d
    await d.close()


async def add(db, files, folder="Música Indie"):
    async with db.transaction():
        return await db.add_files(files, folder)


async def names(db, text):
    return [r["name"] for r in await db.search_files(text)]


async def test_accents_and_case_insensitive(db):
    await add(db, [make_file(-1001, 1, name="Canción_01.mp3", kind="audio")])
    assert await names(db, "cancion") == ["Canción_01.mp3"]
    assert await names(db, "CANCIÓN") == ["Canción_01.mp3"]
    assert await names(db, "canc") == ["Canción_01.mp3"]  # prefijo


async def test_quote_does_not_break(db):
    await add(db, [make_file(-1001, 1, name="foo bar.mp3")])
    assert await names(db, '"foo') == ["foo bar.mp3"]
    assert await names(db, 'foo" OR "') == []  # sin error


async def test_only_negative_returns_nothing(db):
    await add(db, [make_file(-1001, 1, name="live.mp3")])
    assert await names(db, "-live") == []


async def test_exclusion(db):
    await add(db, [make_file(-1001, 1, name="tema live.mp3"), make_file(-1001, 2, name="tema studio.mp3")])
    assert await names(db, "tema -live") == ["tema studio.mp3"]


async def test_searches_performer_title_and_folder(db):
    await add(db, [make_file(-1001, 1, name="x.mp3", kind="audio", performer="Radiohead", title="Creep")])
    assert await names(db, "radiohead") == ["x.mp3"]
    assert await names(db, "creep") == ["x.mp3"]
    assert await names(db, "indie") == ["x.mp3"]  # carpeta


async def test_duplicates_ignored_and_counted(db):
    f = make_file(-1001, 1, name="alfa.mp3")
    assert await add(db, [f, f]) == 1
    assert await add(db, [f]) == 0
    assert await db.count_files() == 1
    assert await names(db, "alfa") == ["alfa.mp3"]
    assert await names(db, "alfa.mp3") == ["alfa.mp3"]  # la puntuación separa términos


async def test_only_shared_available_and_types(db):
    await add(db, [make_file(-1001, 1, name="doc.pdf"), make_file(-1001, 2, name="foto.jpg", kind="photo")])
    await add(db, [make_file(-1002, 1, name="doc2.pdf")], folder="Otro")
    assert await names(db, "doc") == ["doc.pdf"]  # -1002 no compartido
    assert await names(db, "foto") == []  # photo no está en types
    await db.set_shared(-1001, False)
    assert await names(db, "doc") == []  # dejar de compartir oculta, no borra
    assert await db.count_files(-1001) == 2
    await db.set_shared(-1001, True)
    assert await names(db, "doc") == ["doc.pdf"]  # volver a compartir: instantáneo


async def test_unavailable_chat_hidden(db):
    await add(db, [make_file(-1001, 1, name="doc.pdf")])
    await db.upsert_chats([TgChat(-1002, "Otro", "group", False, 1)])  # -1001 desaparece
    assert await names(db, "doc") == []


async def test_mark_deleted_removes_from_search(db):
    await add(db, [
        make_file(-1001, 1, name="alfa.mp3", performer="Zed"),
        make_file(-1001, 2, name="beta.mp3"),
    ])
    async with db.transaction():
        assert await db.mark_deleted(-1001, [1]) == 1
        assert await db.mark_deleted(-1001, [1]) == 0  # idempotente
    assert await names(db, "alfa") == []
    assert await names(db, "zed") == []
    assert await names(db, "beta") == ["beta.mp3"]


async def test_alias_change_updates_fts_folder(db):
    await add(db, [make_file(-1001, 1, name="x.pdf")])
    assert await names(db, "indie") == ["x.pdf"]
    await db.set_shared(-1001, True, alias="Rarezas")
    assert await names(db, "indie") == []
    assert await names(db, "rarezas") == ["x.pdf"]
    async with db.transaction():  # el borrado sigue funcionando con la carpeta nueva
        await db.mark_deleted(-1001, [1])
    assert await names(db, "rarezas") == []


async def test_title_change_updates_fts_folder(db):
    await add(db, [make_file(-1001, 1, name="x.pdf")])
    await db.upsert_chats([TgChat(-1001, "Jazz Raro", "channel", False, 5)])
    assert await names(db, "indie") == []
    assert await names(db, "jazz") == ["x.pdf"]


async def test_transaction_rolls_back(db):
    with pytest.raises(RuntimeError):
        async with db.transaction():
            await db.add_files([make_file(-1001, 1)], "f")
            raise RuntimeError
    assert await db.count_files() == 0
    assert await db.search_files("document") == []
