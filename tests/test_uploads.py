"""Contador diario de bajada desde Telegram (el límite que aplican las subidas de Soulseek)."""
import pytest

from tgshare.client.db import Database
from tgshare.client.events import EventBus
from tgshare.client.shares.indexer import Indexer
from tgshare.client.telegram.fake_source import FakeTelegramSource, make_file
from tgshare.client.telegram.source import TgChat
from tgshare.client.transfers.cache import FileCache
from tgshare.client.transfers.streamer import Streamer
from tgshare.client.transfers.uploads import UploadManager

CH = TgChat(-1001, "Música", "channel", False, 3)
CH2 = TgChat(-1002, "Privado", "supergroup", False, 3)
SIZE = 200_000


class Env:
    pass


@pytest.fixture
async def env(tmp_path):
    e = Env()
    e.db = await Database.open(tmp_path / "t.db")
    e.src = FakeTelegramSource(
        [CH, CH2],
        [make_file(-1001, 1, "audio", name="a.mp3", size=SIZE),
         make_file(-1001, 2, "audio", name="b.mp3", size=SIZE),
         make_file(-1001, 3, "photo", name="foto.jpg", size=1000),
         make_file(-1002, 1, "document", name="x.pdf", size=500)],
        authorized=True)
    await e.src.connect()
    await e.db.upsert_chats([CH, CH2])
    await e.db.set_shared(-1001, True, types=["audio"])  # las fotos del chat quedan ocultas
    await e.db.set_shared(-1002, True)
    ix = Indexer(e.db, e.src)
    await ix.index_chat(-1001)
    await ix.index_chat(-1002)
    await e.db.set_shared(-1001, True, types=["audio", "photo"])
    await ix.index_chat(-1001)  # ahora sí indexa las fotos...
    await e.db.set_shared(-1001, True, types=["audio"])  # ...y se vuelven a ocultar
    await e.db.set_shared(-1002, False)  # y el chat 2 deja de compartirse (queda indexado)
    e.bus = EventBus()
    e.cache = FileCache(tmp_path / "cache", 1024**3)
    e.streamer = Streamer(e.src, e.cache, e.db, e.bus)
    e.make = lambda **kw: UploadManager(e.db, e.streamer, e.bus, **kw)
    cur = await e.db.conn.execute("SELECT id, name FROM files")
    e.ids = {r["name"]: r["id"] for r in await cur.fetchall()}
    yield e
    await e.db.close()


async def stream_all(env, file_id, offset=0):
    """Lee el archivo entero a través del Streamer (como hace una subida) y devuelve los bytes leídos."""
    row = await env.db.get_file(file_id)
    n = 0
    async for chunk in env.streamer.read(row, offset):
        n += len(chunk)
    return n


async def test_counts_bytes_downloaded_from_telegram_and_not_cached_ones(env):
    up = env.make()
    assert await stream_all(env, env.ids["a.mp3"]) == SIZE
    assert await up.used_today() == SIZE
    assert await stream_all(env, env.ids["a.mp3"]) == SIZE  # ya en caché: no gasta cuota
    assert await up.used_today() == SIZE


async def test_daily_usage_persists_and_resets_next_day(env):
    day = ["2026-12-17"]
    up = env.make(today=lambda: day[0])
    await up.load_usage()
    await stream_all(env, env.ids["a.mp3"])
    await up.flush_usage()
    assert await env.db.get_meta("tg_bytes:2026-12-17") == str(SIZE)
    up2 = env.make(today=lambda: day[0])  # «reinicio» del programa
    await up2.load_usage()
    assert await up2.used_today() == SIZE
    day[0] = "2026-12-18"
    assert await up2.used_today() == 0


async def test_resume_counts_only_what_is_streamed(env):
    up = env.make()
    assert await stream_all(env, env.ids["a.mp3"], offset=150_000) == SIZE - 150_000
    assert await up.used_today() == SIZE - 150_000


async def test_day_change_keeps_previous_day_bytes(env):
    day = ["2026-12-17"]
    up = env.make(today=lambda: day[0])
    await up.load_usage()
    up.count_bytes(1000)
    day[0] = "2026-12-18"  # cambia el día sin haber guardado todavía
    up.count_bytes(50)
    await up.flush_usage()
    assert await env.db.get_meta("tg_bytes:2026-12-17") == "1000"
    assert await env.db.get_meta("tg_bytes:2026-12-18") == "50"


async def test_old_daily_counters_are_pruned(env):
    for d in ("2026-12-01", "2026-12-10", "2026-12-17"):
        await env.db.set_meta(f"tg_bytes:{d}", 5)
    up = env.make(today=lambda: "2026-12-17")
    await up.load_usage()
    assert await env.db.get_meta("tg_bytes:2026-12-01") is None  # más de 7 días
    assert await env.db.get_meta("tg_bytes:2026-12-10") == "5"
    assert await up.used_today() == 5
