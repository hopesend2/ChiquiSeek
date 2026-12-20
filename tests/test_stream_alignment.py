"""3.1: open_stream de TelethonSource pide offsets alineados a REQ y descarta los bytes sobrantes."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from tgshare.client.telegram import telethon_source
from tgshare.client.telegram.source import FileGone, TelegramUnavailable
from tgshare.client.telegram.telethon_source import REQ, TelethonSource

SIZE = 3 * REQ + 123
DATA = bytes((i * 31 + 7) % 256 for i in range(SIZE))


class FakeClient:
    """Imita get_messages/iter_download de Telethon: exige offsets alineados, como MTProto."""

    def __init__(self, message):
        self.message = message
        self.calls: list[tuple[int, int]] = []
        self.get_messages_calls = 0

    async def get_messages(self, chat_id, ids):
        self.get_messages_calls += 1
        return self.message

    async def iter_download(self, media, offset, request_size):
        self.calls.append((offset, request_size))
        assert offset % request_size == 0, "MTProto exige offsets alineados"
        for pos in range(offset, SIZE, request_size):
            yield DATA[pos : pos + request_size]


def make_source(message) -> tuple[TelethonSource, FakeClient]:
    src = TelethonSource.__new__(TelethonSource)  # sin crear TelegramClient real
    src.client = FakeClient(message)
    return src, src.client


async def read_all(src, offset):
    return b"".join([c async for c in src.open_stream(-1001, 5, offset)])


@pytest.mark.parametrize("offset", [0, 1, REQ - 1, REQ, REQ + 7, 2 * REQ + 1, SIZE - 1, SIZE])
async def test_offsets(offset):
    src, client = make_source(NS(media=object()))
    assert await read_all(src, offset) == DATA[offset:]
    assert client.calls == [(offset - offset % REQ, REQ)]


async def test_each_open_refetches_the_message():
    # file_reference caduca: nunca reutilizar el mensaje de una llamada anterior
    src, client = make_source(NS(media=object()))
    await read_all(src, 0)
    await read_all(src, REQ)
    assert client.get_messages_calls == 2


@pytest.mark.parametrize("message", [None, NS(media=None)])
async def test_file_gone(message):
    src, _ = make_source(message)
    with pytest.raises(FileGone):
        await read_all(src, 0)


class StallingClient(FakeClient):
    """La primera apertura entrega `ok` trozos y se cuelga; la segunda va bien."""

    def __init__(self, message, ok, fail_with=None):
        super().__init__(message)
        self.ok, self.fail_with, self.opens = ok, fail_with, 0

    async def iter_download(self, media, offset, request_size):
        self.opens += 1
        self.calls.append((offset, request_size))
        n = 0
        for pos in range(offset, SIZE, request_size):
            if self.opens == 1 and n == self.ok:
                if self.fail_with:
                    raise self.fail_with
                await asyncio.sleep(3600)  # conexión zombi
            n += 1
            yield DATA[pos : pos + request_size]


@pytest.mark.parametrize("fail_with", [None, ConnectionResetError("Connection lost")])
async def test_reopens_from_current_offset_after_stall(monkeypatch, fail_with):
    monkeypatch.setattr(telethon_source, "CHUNK_TIMEOUT", 0.2)
    src, _ = make_source(NS(media=object()))
    src.client = client = StallingClient(NS(media=object()), ok=1, fail_with=fail_with)
    assert await read_all(src, 0) == DATA
    assert client.opens == 2
    assert client.calls[1] == (REQ, REQ)  # reanuda donde se quedó, sin repetir ni saltar bytes


async def test_gives_up_after_max_reopens(monkeypatch):
    monkeypatch.setattr(telethon_source, "CHUNK_TIMEOUT", 0.05)
    monkeypatch.setattr(telethon_source, "MAX_REOPENS", 1)

    async def no_sleep(_):
        pass

    monkeypatch.setattr(telethon_source.asyncio, "sleep", no_sleep)
    src, _ = make_source(NS(media=object()))

    class Dead(FakeClient):
        async def iter_download(self, media, offset, request_size):
            await asyncio.get_running_loop().create_future()
            yield b""

    src.client = Dead(NS(media=object()))
    with pytest.raises(TelegramUnavailable):
        await read_all(src, 0)
