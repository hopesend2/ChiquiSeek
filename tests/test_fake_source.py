import pytest

from tgshare.client.telegram.fake_source import FakeTelegramSource, fake_content, make_file
from tgshare.client.telegram.source import (
    BadCode,
    BadPassword,
    FileGone,
    NeedPassword,
    TelegramUnavailable,
    TgChat,
)

CHAT = TgChat(-1001, "Música", "channel", False, 10)


async def collect(agen):
    return [x async for x in agen]


async def test_login_with_2fa():
    s = FakeTelegramSource(password="pw")
    await s.connect()
    assert not await s.is_authorized()
    await s.send_code("+34600000000")
    with pytest.raises(BadCode):
        await s.sign_in("+34600000000", "00000")
    with pytest.raises(NeedPassword):
        await s.sign_in("+34600000000", "12345")
    with pytest.raises(BadPassword):
        await s.sign_in_password("mal")
    await s.sign_in_password("pw")
    assert await s.is_authorized()


async def test_login_without_2fa():
    s = FakeTelegramSource()
    await s.connect()
    await s.send_code("+34600000000")
    await s.sign_in("+34600000000", "12345")
    assert await s.is_authorized()


async def test_unavailable():
    s = FakeTelegramSource()
    s.available = False
    with pytest.raises(TelegramUnavailable):
        await s.connect()


async def test_iter_files_ascending_filtered_by_kind_and_min_id():
    files = [make_file(-1001, m, "audio" if m % 2 else "video") for m in (5, 1, 3, 2, 4)]
    s = FakeTelegramSource([CHAT], files)
    await s.connect()
    assert [f.msg_id for f in await collect(s.iter_files(-1001, "audio", 0))] == [1, 3, 5]
    assert [f.msg_id for f in await collect(s.iter_files(-1001, "audio", 1))] == [3, 5]
    assert await collect(s.iter_files(-1002, "audio", 0)) == []


async def test_stream_is_deterministic_and_resumable():
    f = make_file(-1001, 7, size=200_000)
    s = FakeTelegramSource([CHAT], [f])
    await s.connect()
    full = b"".join(await collect(s.open_stream(-1001, 7, 0)))
    assert full == fake_content(7, 200_000)
    assert full[0] == 7 and full[1] == (7 + 7) % 256
    tail = b"".join(await collect(s.open_stream(-1001, 7, 70_001)))
    assert tail == full[70_001:]


async def test_file_gone():
    s = FakeTelegramSource([CHAT], [make_file(-1001, 1)])
    await s.connect()
    s.mark_gone(-1001, 1)
    with pytest.raises(FileGone):
        await collect(s.open_stream(-1001, 1, 0))
    with pytest.raises(FileGone):
        await collect(s.open_stream(-1001, 99, 0))


async def test_live_events():
    s = FakeTelegramSource([CHAT])
    await s.connect()
    new, deleted = [], []

    async def on_new(f):
        new.append(f.msg_id)

    async def on_del(chat_id, ids):
        deleted.append((chat_id, ids))

    s.on_new_file(on_new)
    s.on_deleted(on_del)
    await s.simulate_new_file(make_file(-1001, 10))
    await s.simulate_deleted(-1001, [10])
    assert new == [10] and deleted == [(-1001, [10])]
    with pytest.raises(FileGone):
        await collect(s.open_stream(-1001, 10, 0))
