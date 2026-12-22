import asyncio
from contextlib import aclosing

import pytest

from tgshare.client.db import Database
from tgshare.client.events import EventBus, SharesChanged
from tgshare.client.shares.indexer import Indexer
from tgshare.client.telegram.fake_source import FakeTelegramSource, fake_content, make_file
from tgshare.client.telegram.source import FileGone, TgChat
from tgshare.client.transfers.cache import FileCache
from tgshare.client.transfers.streamer import StreamAborted, Streamer

CH = TgChat(-1001, "Música", "channel", False, 5)
SIZE = 300_000


@pytest.fixture
async def env(tmp_path):
    db = await Database.open(tmp_path / "t.db")
    src = FakeTelegramSource([CH], [make_file(-1001, 7, "audio", name="a.mp3", size=SIZE),
                                    make_file(-1001, 8, "audio", name="b.mp3", size=SIZE)], authorized=True)
    await src.connect()
    await db.upsert_chats([CH])
    await db.set_shared(-1001, True)
    await Indexer(db, src).index_chat(-1001)
    cache = FileCache(tmp_path / "cache", 10 * SIZE)
    bus = EventBus()
    row = await db.get_file(1)
    row2 = await db.get_file(2)
    yield db, src, cache, Streamer(src, cache, db, bus), row, row2, bus
    await db.close()


async def read(streamer, row, offset=0):
    return b"".join([c async for c in streamer.read(row, offset)])


async def test_first_read_from_telegram_second_from_cache(env):
    db, src, cache, st, row, _, _ = env
    assert await read(st, row) == fake_content(7, SIZE)
    assert src.stream_calls == [(-1001, 7, 0)]
    assert cache.acquire(row["key"]) is not None
    assert await read(st, row) == fake_content(7, SIZE)
    assert len(src.stream_calls) == 1  # la segunda vez no toca Telegram
    assert cache.sha256(row["key"]) is not None


async def test_offset_from_cache_and_from_telegram(env):
    db, src, cache, st, row, row2, _ = env
    # sin caché: streaming con offset, y no se cachea a medias
    assert await read(st, row, 123_457) == fake_content(7, SIZE, 123_457)
    assert src.stream_calls == [(-1001, 7, 123_457)]
    assert cache.acquire(row["key"]) is None
    # con caché: se sirve del disco aunque haya offset
    await read(st, row)
    n = len(src.stream_calls)
    assert await read(st, row, 123_457) == fake_content(7, SIZE, 123_457)
    assert len(src.stream_calls) == n


async def test_offset_at_end_and_invalid(env):
    db, src, cache, st, row, _, _ = env
    assert await read(st, row, SIZE) == b""
    for bad in (-1, SIZE + 1):
        with pytest.raises(ValueError):
            await read(st, row, bad)


async def test_interrupted_read_leaves_no_partial_cache(env, tmp_path):
    db, src, cache, st, row, _, _ = env
    gen = st.read(row, 0)
    first = await gen.__anext__()
    assert first
    await gen.aclose()  # el consumidor se va a mitad
    assert cache.acquire(row["key"]) is None
    assert list((tmp_path / "cache").iterdir()) == []
    assert await read(st, row) == fake_content(7, SIZE)  # y se puede volver a intentar
    assert cache.acquire(row["key"]) is not None


async def test_cancelled_read_leaves_no_partial_cache(env, tmp_path):
    db, src, cache, st, row, _, _ = env

    async def consume():
        async with aclosing(st.read(row, 0)) as chunks:  # así hay que consumir el streamer
            async for _ in chunks:
                await asyncio.sleep(0.05)

    t = asyncio.create_task(consume())
    await asyncio.sleep(0.02)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert list((tmp_path / "cache").iterdir()) == []


async def test_concurrent_readers_same_file(env):
    db, src, cache, st, row, _, _ = env
    a, b = await asyncio.gather(read(st, row), read(st, row))
    assert a == b == fake_content(7, SIZE)
    assert cache.acquire(row["key"]) is not None
    assert len(src.stream_calls) == 1  # un solo flujo desde Telegram: el segundo lee del `.part` del primero
    assert await read(st, row) == fake_content(7, SIZE)


async def test_file_gone_marks_deleted_and_emits(env):
    db, src, cache, st, row, _, bus = env
    events = []
    bus.subscribe(SharesChanged, events.append)
    src.mark_gone(-1001, 7)
    with pytest.raises(FileGone):
        await read(st, row)
    assert (await db.get_file(1))["deleted"] == 1
    assert [r["name"] for r in await db.search_files("mp3")] == ["b.mp3"]
    assert events == [SharesChanged(-1001)]
    assert cache.acquire(row["key"]) is None


async def test_wrong_size_from_telegram_is_not_cached(env):
    db, src, cache, st, row, _, _ = env
    src.files[(-1001, 7)].size = SIZE - 10  # Telegram entrega menos de lo indexado
    out = await read(st, row)
    assert len(out) == SIZE - 10
    assert cache.acquire(row["key"]) is None


async def test_cached_file_with_other_size_is_discarded(env, tmp_path):
    db, src, cache, st, row, _, _ = env
    await read(st, row)
    (tmp_path / "cache" / row["key"]).write_bytes(b"corrupto")
    assert await read(st, row) == fake_content(7, SIZE)  # vuelve a Telegram
    assert len(src.stream_calls) == 2


async def test_disk_error_does_not_break_stream(env, monkeypatch):
    db, src, cache, st, row, _, _ = env

    async def boom(self, chunk):
        raise OSError("disco lleno")

    monkeypatch.setattr("tgshare.client.transfers.cache.CacheWriter.write", boom)
    assert await read(st, row) == fake_content(7, SIZE)
    assert cache.acquire(row["key"]) is None


async def test_streams_even_when_file_too_big_for_cache(env, tmp_path):
    db, src, _, _, row, _, _ = env
    small = FileCache(tmp_path / "small", 1000)
    st = Streamer(src, small, db)
    assert await read(st, row) == fake_content(7, SIZE)
    assert small.acquire(row["key"]) is None


async def test_lru_eviction_through_streamer(env, tmp_path):
    db, src, _, _, row, row2, _ = env
    cache = FileCache(tmp_path / "c2", SIZE + 100)  # cabe uno solo
    st = Streamer(src, cache, db)
    await read(st, row)
    await read(st, row2)
    assert cache.acquire(row["key"]) is None and cache.acquire(row2["key"]) is not None


async def test_shared_reader_one_telegram_stream_with_slow_source(env):
    db, src, cache, st, row, _, _ = env
    src.chunk_delay = 0.01
    counted: list[int] = []
    st.on_telegram_bytes = counted.append
    a, b, c = await asyncio.gather(read(st, row), read(st, row), read(st, row))
    assert a == b == c == fake_content(7, SIZE)
    assert len(src.stream_calls) == 1
    assert sum(counted) == SIZE  # el contador diario suma el archivo una sola vez
    assert cache.acquire(row["key"]) is not None
    assert not list((cache.root).glob("*.part"))


async def test_follower_with_offset_inside_the_written_part(env):
    db, src, cache, st, row, _, _ = env
    src.chunk_delay = 0.01

    async def late():
        await asyncio.sleep(0.05)  # el principal ya lleva algo escrito
        return await read(st, row, 1000)

    a, b = await asyncio.gather(read(st, row), late())
    assert a == fake_content(7, SIZE)
    assert b == fake_content(7, SIZE)[1000:]
    assert len(src.stream_calls) == 1


async def test_primary_cancelled_makes_follower_fail_without_hanging(env):
    db, src, cache, st, row, _, _ = env
    src.chunk_delay = 0.02
    primary = asyncio.create_task(read(st, row))
    await asyncio.sleep(0.05)
    follower = asyncio.create_task(read(st, row))
    await asyncio.sleep(0.05)
    primary.cancel()
    with pytest.raises(StreamAborted):
        await asyncio.wait_for(follower, timeout=3)
    assert list(cache.root.iterdir()) == []  # sin restos
    assert await read(st, row) == fake_content(7, SIZE)  # y después se puede volver a pedir


async def test_file_gone_reaches_the_follower(env):
    db, src, cache, st, row, _, _ = env
    src.chunk_delay = 0.01
    src.gone.add((-1001, 7))
    results = await asyncio.gather(read(st, row), read(st, row), return_exceptions=True)
    assert all(isinstance(r, FileGone) for r in results)
