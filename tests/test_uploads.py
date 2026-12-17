"""5.2: validación de ids, cola FIFO, huecos y límite diario de Telegram."""
import asyncio
import hashlib

import pytest
from hubutil import FakeClock

from tgshare.client.db import Database
from tgshare.client.events import DailyLimitReached, EventBus
from tgshare.client.shares.indexer import Indexer
from tgshare.client.telegram.fake_source import FakeTelegramSource, fake_content, make_file
from tgshare.client.telegram.source import TgChat
from tgshare.client.transfers.cache import FileCache
from tgshare.client.transfers.streamer import Streamer
from tgshare.client.transfers.uploads import UploadManager
from tgshare.common import protocol as P
from tgshare.common.framing import recv, send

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


async def ask(env, uploads, file_id, offset=0, user="bob", read_all=True):
    """Simula a un peer ya validado como `user`: manda xfer y devuelve (respuesta, datos, conexión)."""
    a, b = await _pair()
    task = asyncio.create_task(_serve_and_close(uploads, *b, user))
    r, w = a
    await send(w, P.Xfer(file_id, offset).to_dict())
    try:
        msg = P.parse_peer(await asyncio.wait_for(recv(r), 5))
    except asyncio.IncompleteReadError:
        msg = None
    data = b""
    if isinstance(msg, P.Ready) and read_all:
        data = await asyncio.wait_for(r.readexactly(msg.size - offset), 10)
    if read_all:
        w.close()
        await task
    return msg, data, (r, w, task)


async def _serve_and_close(uploads, r, w, user):
    try:
        await uploads.serve(r, w, user)
    finally:
        w.close()


async def _pair():
    fut = asyncio.get_running_loop().create_future()
    server = await asyncio.start_server(lambda r, w: fut.set_result((r, w)), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    a = await asyncio.open_connection("127.0.0.1", port)
    b = await fut
    server.close()
    return a, b


async def test_ready_streams_the_file_and_sha_appears_once_cached(env):
    up = env.make()
    fid = env.ids["a.mp3"]
    msg, data, _ = await ask(env, up, fid)
    assert isinstance(msg, P.Ready) and (msg.size, msg.name, msg.sha256) == (SIZE, "a.mp3", None)
    assert data == fake_content(1, SIZE)
    msg2, data2, _ = await ask(env, up, fid)  # ya en caché: se envía el hash
    assert msg2.sha256 == hashlib.sha256(fake_content(1, SIZE)).hexdigest() and data2 == data
    assert len(env.src.stream_calls) == 1


async def test_offset_resume(env):
    up = env.make()
    msg, data, _ = await ask(env, up, env.ids["a.mp3"], offset=123_457)
    assert isinstance(msg, P.Ready) and msg.size == SIZE
    assert data == fake_content(1, SIZE, 123_457)


@pytest.mark.parametrize("name,expected", [
    ("foto.jpg", "not_shared"),  # el tipo está oculto en este chat
    ("x.pdf", "not_shared"),  # el chat no está compartido
])
async def test_not_shared(env, name, expected):
    msg, _, _ = await ask(env, env.make(), env.ids[name])
    assert msg == P.Denied(expected)


async def test_unknown_id_and_peer_cannot_choose_chat_or_msg(env):
    up = env.make()
    assert (await ask(env, up, 99_999))[0] == P.Denied("not_shared")
    assert (await ask(env, up, -1001))[0] == P.Denied("not_shared")  # un chat_id no es un id de archivo
    # un xfer con campos extra (chat_id/msg_id) no cambia nada: el peer solo elige `id`
    a, b = await _pair()
    task = asyncio.create_task(_serve_and_close(up, *b, "bob"))
    await send(a[1], {"t": "xfer", "id": env.ids["x.pdf"], "offset": 0, "chat_id": -1001, "msg_id": 1})
    assert P.parse_peer(await recv(a[0])) == P.Denied("not_shared")
    a[1].close()
    await task


async def test_gone_deleted_and_ignored_and_bad_offset(env):
    up = env.make()
    fid = env.ids["b.mp3"]
    assert (await ask(env, up, fid, offset=SIZE + 1))[0] == P.Denied("gone")
    await env.db.set_ignored("BOB")
    assert (await ask(env, up, fid))[0] == P.Denied("ignored")
    await env.db.set_ignored("bob", False)
    env.src.mark_gone(-1001, 2)  # Telegram ya no lo tiene: se detecta al abrir el stream
    assert (await ask(env, up, fid))[0] == P.Denied("gone")
    assert (await ask(env, up, fid))[0] == P.Denied("gone")  # ahora figura como borrado en el índice
    row = await env.db.get_file(fid)
    assert row["deleted"] == 1


async def test_garbage_request_is_ignored(env):
    up = env.make()
    a, b = await _pair()
    task = asyncio.create_task(_serve_and_close(up, *b, "bob"))
    a[1].write(b"\x00\x00\x00\x03{x}")
    await a[1].drain()
    assert await asyncio.wait_for(a[0].read(), 3) == b""
    a[1].close()
    await task


# ───────────── huecos y cola ─────────────

async def test_one_slot_second_downloader_is_queued_then_runs(env):
    env.src.chunk_delay = 0.05
    up = env.make(max_uploads=1)
    fid = env.ids["a.mp3"]
    # bob empieza y se queda leyendo despacio
    msg1, _, (r1, w1, t1) = await ask(env, up, fid, user="bob", read_all=False)
    assert isinstance(msg1, P.Ready) and up.active == 1 and up.slots_free() == 0
    msg2, _, _ = await ask(env, up, fid, user="cris")
    assert msg2 == P.Queued(1) and up.queue_len() == 1
    msg3, _, _ = await ask(env, up, fid, user="dave")
    assert msg3 == P.Queued(2)
    await r1.readexactly(SIZE)  # bob termina
    w1.close()
    await t1
    assert up.active == 0
    # dave no puede colarse delante de cris
    assert (await ask(env, up, fid, user="dave"))[0] == P.Queued(2)
    msg, data, _ = await ask(env, up, fid, user="cris")
    assert isinstance(msg, P.Ready) and data == fake_content(1, SIZE)
    assert (await ask(env, up, fid, user="dave"))[0].__class__ is P.Ready  # y ahora le toca a dave
    assert up.queue_len() == 0


async def test_one_upload_per_user(env):
    env.src.chunk_delay = 0.05
    up = env.make(max_uploads=5)
    msg1, _, (r1, w1, t1) = await ask(env, up, env.ids["a.mp3"], user="bob", read_all=False)
    assert isinstance(msg1, P.Ready)
    msg2, _, _ = await ask(env, up, env.ids["b.mp3"], user="bob")  # el mismo usuario, otro archivo
    assert msg2 == P.Queued(1)
    other, _, (r3, w3, t3) = await ask(env, up, env.ids["b.mp3"], user="cris", read_all=False)
    assert isinstance(other, P.Ready)  # otro usuario sí tiene hueco
    for r, w, t in ((r1, w1, t1), (r3, w3, t3)):
        await r.readexactly(SIZE)
        w.close()
        await t


async def test_queue_entries_expire_after_180s(env):
    env.src.chunk_delay = 0.05
    clock = FakeClock()
    up = env.make(max_uploads=1, clock=clock)
    fid = env.ids["a.mp3"]
    _, _, (r1, w1, t1) = await ask(env, up, fid, user="bob", read_all=False)
    assert (await ask(env, up, fid, user="cris"))[0] == P.Queued(1)
    assert (await ask(env, up, fid, user="dave"))[0] == P.Queued(2)
    clock.advance(100)
    assert (await ask(env, up, fid, user="dave"))[0] == P.Queued(2)  # dave sigue preguntando
    clock.advance(100)  # cris lleva 200 s sin volver: sale de la cola
    assert (await ask(env, up, fid, user="dave"))[0] == P.Queued(1)
    assert up.queue_len() == 1
    await r1.readexactly(SIZE)
    w1.close()
    await t1


async def test_slots_and_queue_are_reported_for_the_hub(env):
    env.src.chunk_delay = 0.05
    up = env.make(max_uploads=2)
    assert (up.slots_free(), up.queue_len()) == (2, 0)
    _, _, (r1, w1, t1) = await ask(env, up, env.ids["a.mp3"], user="bob", read_all=False)
    assert up.slots_free() == 1
    await r1.readexactly(SIZE)
    w1.close()
    await t1
    assert up.slots_free() == 2


async def test_client_dropping_mid_transfer_frees_the_slot(env):
    env.src.chunk_delay = 0.02
    up = env.make(max_uploads=1)
    msg, _, (r, w, t) = await ask(env, up, env.ids["a.mp3"], user="bob", read_all=False)
    await r.readexactly(1000)
    w.close()  # D se va
    await asyncio.wait_for(t, 5)
    assert up.active == 0
    assert (await ask(env, up, env.ids["a.mp3"], user="cris"))[0].__class__ is P.Ready


# ───────────── límite diario ─────────────

async def test_daily_limit_denies_uncached_but_not_cached(env):
    events = []
    env.bus.subscribe(DailyLimitReached, events.append)
    up = env.make(daily_limit_bytes=SIZE + 10)
    msg, data, _ = await ask(env, up, env.ids["a.mp3"])  # 200 000 bajados de Telegram
    assert isinstance(msg, P.Ready)
    assert await up.used_today() == SIZE
    assert (await ask(env, up, env.ids["b.mp3"]))[0] == P.Denied("too_big")  # otro archivo, sin caché
    assert events == [DailyLimitReached(SIZE, SIZE + 10)]
    msg, _, _ = await ask(env, up, env.ids["a.mp3"])  # el cacheado no gasta cuota
    assert isinstance(msg, P.Ready)
    assert await up.used_today() == SIZE


async def test_daily_usage_persists_and_resets_next_day(env):
    day = ["2026-12-17"]
    up = env.make(today=lambda: day[0])
    await ask(env, up, env.ids["a.mp3"])
    assert await env.db.get_meta("tg_bytes:2026-12-17") == str(SIZE)
    up2 = env.make(today=lambda: day[0])  # «reinicio» del programa
    await up2.load_usage()
    assert await up2.used_today() == SIZE
    day[0] = "2026-12-18"
    assert await up2.used_today() == 0


async def test_resume_counts_only_what_is_streamed(env):
    up = env.make()
    await ask(env, up, env.ids["a.mp3"], offset=150_000)
    assert await up.used_today() == SIZE - 150_000
