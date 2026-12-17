"""Login de Telegram por código QR."""
from __future__ import annotations

import pytest
from test_core import make_app

from tgshare.client.qr import qr_png
from tgshare.client.telegram.fake_source import FakeTelegramSource
from tgshare.client.telegram.source import BadPassword, NeedPassword


def test_qr_png_is_a_png():
    data = qr_png("tg://login?token=abc")
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 200


async def test_source_emits_urls_then_authorizes():
    src = FakeTelegramSource()
    src.qr_refreshes = 3
    await src.connect()
    urls = [u async for u in src.qr_login()]
    assert urls == [f"tg://login?token=fake{i}" for i in range(3)] and src.authorized


async def test_source_qr_with_2fa_then_password():
    src = FakeTelegramSource(password="pw")
    await src.connect()
    with pytest.raises(NeedPassword):
        [u async for u in src.qr_login()]
    assert not src.authorized
    with pytest.raises(BadPassword):
        await src.sign_in_password("mal")
    await src.sign_in_password("pw")
    assert src.authorized


async def test_core_qr_login_connects(tmp_path):
    app = make_app(tmp_path, "a", authorized=False)
    await app.start()
    try:
        assert app.tg_state == "need_login"
        urls = [u async for u in app.qr_login()]
        assert urls and app.tg_state == "connected"
    finally:
        await app.stop()


async def test_core_qr_login_2fa(tmp_path):
    app = make_app(tmp_path, "b", authorized=False, password="pw2")
    await app.start()
    try:
        with pytest.raises(NeedPassword):
            [u async for u in app.qr_login()]
        assert app.tg_state == "need_login"
        await app.sign_in_password("pw2")
        assert app.tg_state == "connected"
    finally:
        await app.stop()
