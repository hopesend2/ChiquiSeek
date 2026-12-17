import pytest

from tgshare.client.db import Database
from tgshare.client.events import EventBus, SharesChanged
from tgshare.client.shares.live_sync import LiveSync
from tgshare.client.telegram.fake_source import FakeTelegramSource, make_file
from tgshare.client.telegram.source import TgChat

SHARED = TgChat(-1001, "Música", "channel", False, 5)
PRIVATE = TgChat(-1002, "Privado", "supergroup", False, 5)
BASIC = TgChat(-1003, "Grupito", "group", False, 5)


@pytest.fixture
async def env(tmp_path):
    db = await Database.open(tmp_path / "t.db")
    await db.upsert_chats([SHARED, PRIVATE, BASIC])
    await db.set_shared(-1001, True, types=["document", "audio"])
    await db.set_shared(-1003, True)
    src = FakeTelegramSource([SHARED, PRIVATE, BASIC], authorized=True)
    await src.connect()
    bus = EventBus()
    events = []
    bus.subscribe(SharesChanged, events.append)
    LiveSync(db, src, bus).start()
    yield db, src, events
    await db.close()


async def found(db, text):
    return [r["name"] for r in await db.search_files(text)]


async def test_new_file_in_shared_chat_appears(env):
    db, src, events = env
    await src.simulate_new_file(make_file(-1001, 5, "audio", name="nueva cancion.mp3"))
    assert await found(db, "nueva") == ["nueva cancion.mp3"]
    assert events == [SharesChanged(-1001)]


async def test_new_file_in_unshared_chat_ignored(env):
    db, src, events = env
    await src.simulate_new_file(make_file(-1002, 5, "audio", name="secreta.mp3"))
    await src.simulate_new_file(make_file(-9999, 5, "audio", name="desconocido.mp3"))
    assert await db.count_files() == 0 and events == []


async def test_type_not_selected_ignored(env):
    db, src, _ = env
    await src.simulate_new_file(make_file(-1001, 5, "video", name="peli.mp4"))
    assert await db.count_files() == 0


async def test_duplicate_event_is_harmless(env):
    db, src, events = env
    f = make_file(-1001, 5, "audio", name="a.mp3")
    await src.simulate_new_file(f)
    await src.simulate_new_file(f)
    assert await db.count_files() == 1 and len(events) == 1


async def test_deleted_in_channel(env):
    db, src, _ = env
    await src.simulate_new_file(make_file(-1001, 5, "audio", name="alfa.mp3"))
    await src.simulate_new_file(make_file(-1001, 6, "audio", name="beta.mp3"))
    await src.simulate_deleted(-1001, [5])
    assert await found(db, "alfa") == []
    assert await found(db, "beta") == ["beta.mp3"]


async def test_deleted_basic_group_without_chat_id(env):
    db, src, _ = env
    await src.simulate_new_file(make_file(-1003, 7, "audio", name="grupo.mp3"))
    await src.simulate_new_file(make_file(-1001, 7, "audio", name="canal.mp3"))  # mismo msg_id en un canal
    await src.simulate_deleted(None, [7])
    assert await found(db, "grupo") == []
    assert await found(db, "canal") == ["canal.mp3"]  # el canal no se toca: Telegram sí informa de su chat_id
