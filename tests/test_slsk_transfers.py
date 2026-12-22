"""Tarea 11.3: subir a Soulseek archivos de Telegram por trozos (sin red)."""
from __future__ import annotations

import hashlib
import inspect
from unittest.mock import AsyncMock, MagicMock

import pytest
from aioslsk.transfer.manager import TransferManager
from aioslsk.transfer.model import FailReason

from tgshare.client.db import Database
from tgshare.client.events import DailyLimitReached, EventBus
from tgshare.client.shares.indexer import Indexer
from tgshare.client.slsk.shares import is_tg_path
from tgshare.client.slsk.transfers import (
    UPSTREAM_UPLOAD_FILE_SHA256,
    StreamReaderFile,
    TgTransferManager,
)
from tgshare.client.telegram.fake_source import FakeTelegramSource, fake_content, make_file
from tgshare.client.telegram.source import TgChat
from tgshare.client.transfers.cache import FileCache
from tgshare.client.transfers.streamer import Streamer
from tgshare.client.transfers.uploads import UploadManager

CH = TgChat(-1001, "Música", "channel", False, 5)
SIZE = 3 * 1024 * 1024 + 11


class CountingSource(FakeTelegramSource):
    delivered = 0

    async def open_stream(self, chat_id, msg_id, offset):
        async for chunk in super().open_stream(chat_id, msg_id, offset):
            self.delivered += len(chunk)
            yield chunk


class FakeState:
    def __init__(self):
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        async def call(*a, **kw):
            self.calls.append((name, a, kw))
        return call


class FakeTransfer:
    def __init__(self, local_path, offset=0):
        self.local_path, self.bytes_transfered = local_path, offset
        self.username, self.remote_path = "bob", "@@x\\y"
        self.state = FakeState()
        self.done = 0

    def _transfer_progress_callback(self, data):
        self.done += len(data)

    def is_transfered(self):
        return True

    def final(self):
        return [c[0] for c in self.state.calls]


class FakeConn:
    def __init__(self, src=None):
        self.sent: list[bytes] = []
        self.src = src
        self.delivered_at_first_send: int | None = None
        self.disconnected = False

    def set_connection_state(self, _s):
        pass

    async def send_file(self, handle, callback=None):  # igual que PeerConnection.send_file
        while True:
            data = await handle.read(65536)
            if not data:
                return
            if self.delivered_at_first_send is None and self.src is not None:
                self.delivered_at_first_send = self.src.delivered
            self.sent.append(data)
            if callback:
                callback(data)

    async def disconnect(self, _r):
        self.disconnected = True

    async def receive_until_eof(self, raise_exception=True):
        pass


@pytest.fixture
async def env(tmp_path):
    db = await Database.open(tmp_path / "t.db")
    src = CountingSource([CH], [make_file(-1001, 7, "audio", name="a.mp3", size=SIZE),
                                make_file(-1001, 8, "audio", name="b.mp3", size=SIZE)], authorized=True)
    await src.connect()
    await db.upsert_chats([CH])
    await db.set_shared(-1001, True)
    await Indexer(db, src).index_chat(-1001)
    bus = EventBus()
    cache = FileCache(tmp_path / "cache", 10 * SIZE)
    st = Streamer(src, cache, db, bus)
    up = UploadManager(db, st, bus, daily_limit_bytes=10 * SIZE)
    await up.load_usage()
    mgr = object.__new__(TgTransferManager)
    mgr.db, mgr.streamer, mgr.uploads, mgr.bus = db, st, up, bus
    mgr._network = MagicMock(send_peer_messages=AsyncMock())
    limits: list[DailyLimitReached] = []
    bus.subscribe(DailyLimitReached, limits.append)
    yield db, src, st, up, mgr, limits, tmp_path
    await db.close()


def sha(chunks):
    return hashlib.sha256(b"".join(chunks)).hexdigest()


async def test_first_byte_before_whole_file_delivered_and_identical(env):
    _db, src, _st, _up, mgr, _l, _p = env
    src.chunk_delay = 0.01
    conn, tr = FakeConn(src), FakeTransfer("tg://1")
    await mgr._upload_file(tr, conn)
    assert conn.delivered_at_first_send < SIZE  # se empezó a enviar antes de tenerlo entero
    assert sha(conn.sent) == hashlib.sha256(fake_content(7, SIZE)).hexdigest()
    assert tr.final() == ["start_transferring", "complete"]


async def test_resume_offset_sends_only_the_rest(env):
    _db, src, _st, _up, mgr, _l, _p = env
    off = 1024 * 1024 + 7
    conn = FakeConn(src)
    await mgr._upload_file(FakeTransfer("tg://2", off), conn)
    assert b"".join(conn.sent) == fake_content(8, SIZE)[off:]
    assert src.stream_calls[-1] == (-1001, 8, off)


async def test_second_upload_comes_from_cache(env):
    _db, src, _st, _up, mgr, _l, _p = env
    await mgr._upload_file(FakeTransfer("tg://1"), FakeConn())
    n = len(src.stream_calls)
    conn = FakeConn()
    await mgr._upload_file(FakeTransfer("tg://1"), conn)
    assert len(src.stream_calls) == n
    assert b"".join(conn.sent) == fake_content(7, SIZE)


async def test_daily_limit_cuts_midway(env):
    db, _src, _st, up, mgr, limits, _p = env
    up.daily_limit = SIZE // 2  # el tamaño completo no cabe: falla antes de empezar
    conn, tr = FakeConn(), FakeTransfer("tg://1")
    await mgr._upload_file(tr, conn)
    assert conn.sent == [] and conn.disconnected and limits  # falla sin abrir nada
    assert ("fail", (), {"reason": FailReason.FILE_READ_ERROR}) in tr.state.calls

    limits.clear()
    up._used = 0
    up.daily_limit = SIZE // 2 + SIZE // 4
    real = up.used_today

    async def liar():  # la comprobación previa cree que hay sitio; el contador real lo desmiente a mitad
        return -SIZE

    up.used_today = liar
    conn, tr = FakeConn(), FakeTransfer("tg://2")
    await mgr._upload_file(tr, conn)
    up.used_today = real
    assert 0 < sum(map(len, conn.sent)) < SIZE and limits
    assert tr.state.calls[-1] == ("fail", (), {"reason": FailReason.FILE_READ_ERROR})


async def test_file_gone_is_file_not_shared(env):
    _db, src, _st, _up, mgr, _l, _p = env
    src.mark_gone(-1001, 7)
    conn, tr = FakeConn(), FakeTransfer("tg://1")
    await mgr._upload_file(tr, conn)
    assert tr.state.calls[-1] == ("fail", (FailReason.FILE_NOT_SHARED,), {}) and conn.disconnected
    mgr._network.send_peer_messages.assert_awaited()


async def test_unexpected_error_frees_the_slot(env):
    """Un error no previsto (p. ej. un RPCError de Telethon) marca el fallo y desconecta."""
    _db, src, _st, _up, mgr, _l, _p = env

    async def broken(_chat, _msg, _offset):
        raise RuntimeError("error raro de Telegram")
        yield b""  # pragma: no cover

    src.open_stream = broken
    conn, tr = FakeConn(), FakeTransfer("tg://1")
    await mgr._upload_file(tr, conn)
    assert tr.final()[-1] == "fail" and tr.state.calls[-1] == ("fail", (), {})
    assert conn.disconnected


async def test_local_file_uses_original_path(env):
    *_, mgr, _l, tmp = env
    f = tmp / "local.bin"
    f.write_bytes(b"z" * 5000)
    conn, tr = FakeConn(), FakeTransfer(str(f), 1000)
    seen = []
    conn.send_file = AsyncMock(side_effect=lambda h, cb=None: seen.append(type(h).__name__))
    await mgr._upload_file(tr, conn)
    assert seen and seen[0] != "StreamReaderFile"  # camino original (aiofiles)
    assert not is_tg_path(str(f))


async def test_reader_adapter_chunks_and_close(env):
    db, _src, st, *_ = env
    row = await db.get_file(1)
    f = StreamReaderFile(st, row, 0)
    first = await f.read(10)
    assert len(first) == 10
    rest = bytearray(first)
    while d := await f.read(100_000):
        rest += d
    assert bytes(rest) == fake_content(7, SIZE)
    await f.aclose()


def test_upload_file_copy_matches_upstream():
    src = inspect.getsource(TransferManager._upload_file)
    assert hashlib.sha256(src.encode()).hexdigest() == UPSTREAM_UPLOAD_FILE_SHA256, (
        "aioslsk cambió TransferManager._upload_file: revisa la copia en tgshare/client/slsk/transfers.py")
