import asyncio

import pytest

from tgshare.client.db import Database
from tgshare.client.events import EventBus, IndexDone, IndexPaused, IndexProgress, SharesChanged
from tgshare.client.shares.indexer import ChatNotShared, Indexer
from tgshare.client.telegram.fake_source import FakeTelegramSource, make_file
from tgshare.client.telegram.source import TgChat

CH = TgChat(-1001, "Música", "channel", False, 5)
CH2 = TgChat(-1002, "Libros", "supergroup", False, 5)


@pytest.fixture
async def db(tmp_path):
    d = await Database.open(tmp_path / "t.db")
    yield d
    await d.close()


async def setup(db, files, chats=(CH,), types=("document", "audio", "video"), **kw):
    src = FakeTelegramSource(list(chats), files, authorized=True, **kw)
    await src.connect()
    await db.upsert_chats(chats)
    for c in chats:
        await db.set_shared(c.chat_id, True, types=types)
    return src


def big(n=10_000):
    kinds = ["document", "audio", "video"]
    return [make_file(-1001, i, kinds[i % 3], name=f"archivo {i}.bin") for i in range(1, n + 1)]


async def assert_no_duplicates(db, expected):
    assert await db.count_files() == expected
    cur = await db.conn.execute("SELECT COUNT(*) FROM (SELECT DISTINCT chat_id, msg_id FROM files)")
    assert (await cur.fetchone())[0] == expected
    cur = await db.conn.execute("SELECT COUNT(*) FROM files_fts")
    assert (await cur.fetchone())[0] == expected


async def test_cancel_midway_and_resume(db):
    src = await setup(db, big())
    bus = EventBus()
    indexer = Indexer(db, src, bus)
    task = asyncio.create_task(indexer.index_chat(-1001))
    bus.subscribe(IndexProgress, lambda e: task.cancel() if e.count >= 1500 else None)
    with pytest.raises(asyncio.CancelledError):
        await task
    partial = await db.count_files()
    assert 0 < partial < 10_000
    for kind in ("document", "audio", "video"):  # el punto de control no supera lo realmente guardado
        last, done = await db.get_sync(-1001, kind)
        assert not done
    await Indexer(db, src).index_chat(-1001)
    await assert_no_duplicates(db, 10_000)
    for k in ("document", "audio", "video"):
        assert (await db.get_sync(-1001, k))[1]


async def test_resume_does_not_refetch_done_work(db):
    src = await setup(db, big(1200))
    await Indexer(db, src).index_chat(-1001)
    served = src._served
    await Indexer(db, src).index_chat(-1001)  # nada nuevo: no se vuelve a pedir nada
    assert src._served == served
    await assert_no_duplicates(db, 1200)


async def test_incremental_new_files(db):
    src = await setup(db, [make_file(-1001, i, "audio") for i in (1, 2, 3)])
    ix = Indexer(db, src)
    await ix.index_chat(-1001)
    src.files[(-1001, 9)] = make_file(-1001, 9, "audio")
    await ix.index_chat(-1001)
    await assert_no_duplicates(db, 4)


async def test_types_filter(db):
    files = [make_file(-1001, 1, "audio"), make_file(-1001, 2, "photo"), make_file(-1001, 3, "video")]
    src = await setup(db, files, types=("audio",))
    await Indexer(db, src).index_chat(-1001)
    assert await db.count_files() == 1


async def test_events(db):
    src = await setup(db, big(1100))
    bus = EventBus()
    seen = []
    for t in (IndexProgress, IndexDone, SharesChanged):
        bus.subscribe(t, seen.append)
    await Indexer(db, src, bus).index_chat(-1001)
    assert any(isinstance(e, IndexProgress) for e in seen)
    done = [e for e in seen if isinstance(e, IndexDone)]
    assert done == [IndexDone(-1001, 1100)]
    assert isinstance(seen[-1], SharesChanged)


async def test_floodwait_pauses_and_continues(db):
    src = await setup(db, [make_file(-1001, i, "audio") for i in range(1, 201)])
    src.flood_plan = [(120, 7)]
    slept, events = [], []
    bus = EventBus()
    bus.subscribe(IndexPaused, events.append)

    async def fake_sleep(s):
        slept.append(s)

    await Indexer(db, src, bus, sleep=fake_sleep).index_chat(-1001)
    assert slept == [8] and events == [IndexPaused(7)]
    await assert_no_duplicates(db, 200)


async def test_only_one_chat_at_a_time(db):
    files = [make_file(c.chat_id, i, "audio") for c in (CH, CH2) for i in range(1, 50)]
    src = await setup(db, files, chats=(CH, CH2))
    running, peak = 0, 0
    orig = src.iter_files

    async def spy(chat_id, kind, min_id):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        try:
            async for f in orig(chat_id, kind, min_id):
                await asyncio.sleep(0)
                yield f
        finally:
            running -= 1

    src.iter_files = spy
    ix = Indexer(db, src)
    await asyncio.gather(ix.index_chat(-1001), ix.index_chat(-1002))
    assert peak == 1
    await assert_no_duplicates(db, 98)


async def test_not_shared_is_rejected(db):
    src = await setup(db, [])
    await db.set_shared(-1001, False)
    with pytest.raises(ChatNotShared):
        await Indexer(db, src).index_chat(-1001)
    with pytest.raises(ChatNotShared):
        await Indexer(db, src).index_chat(-999)


async def test_refresh_marks_missing_unavailable(db):
    src = await setup(db, [], chats=(CH, CH2))
    src.chats = [CH]
    ix = Indexer(db, src)
    await ix.refresh_chats()
    assert (await db.get_chat(-1002))["available"] == 0
    await ix.index_all()  # no intenta indexar el que ya no está


async def test_shared_off_keeps_rows(db):
    src = await setup(db, [make_file(-1001, 1, "audio")])
    await Indexer(db, src).index_chat(-1001)
    await db.set_shared(-1001, False)
    assert await db.count_files() == 1
