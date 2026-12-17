"""3.1: open_stream de TelethonSource pide offsets alineados a REQ y descarta los bytes sobrantes."""
from types import SimpleNamespace as NS

import pytest

from tgshare.client.telegram.source import FileGone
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
