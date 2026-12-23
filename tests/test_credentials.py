"""Contraseña de Soulseek recordada: cifrada en el disco y usada para entrar sin preguntar."""
from __future__ import annotations

import sys

import pytest
from support import CHAT

from tgshare.client import core, credentials
from tgshare.client.config import Config, Paths, load_config
from tgshare.client.slsk.net import LoginRejected
from tgshare.client.telegram.fake_source import FakeTelegramSource

windows = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI solo existe en Windows")
PW = "s3cr€t ñ"


@windows
def test_roundtrip_is_encrypted_and_bound_to_the_user(tmp_path):
    paths = Paths(tmp_path)
    assert credentials.load_password(paths, "ana") is None
    assert credentials.save_password(paths, "ana", PW)
    raw = paths.credentials.read_bytes()
    assert PW.encode() not in raw and b"ana" not in raw
    assert credentials.load_password(paths, "ana") == PW
    assert credentials.load_password(paths, "beto") is None
    credentials.forget_password(paths)
    assert credentials.load_password(paths, "ana") is None


@windows
def test_damaged_file_is_ignored(tmp_path):
    paths = Paths(tmp_path)
    paths.credentials.write_bytes(b"basura")
    assert credentials.load_password(paths, "ana") is None


def test_unavailable_platform_never_writes(tmp_path, monkeypatch):
    monkeypatch.setattr(credentials, "available", lambda: False)
    assert not credentials.save_password(Paths(tmp_path), "ana", PW)
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
async def app(tmp_path, monkeypatch):
    """`App` con un `SlskNet` falso y el cifrado sustituido (para probarlo también en Linux)."""
    class FakeNet:
        good = PW
        error: Exception | None = None

        def __init__(self, *_a):
            pass

        async def start(self, _user, password):
            if self.error:
                raise self.error
            if password != self.good:
                raise LoginRejected("INVALIDPASS")

        async def stop(self):
            pass

        def apply_cfg(self, _cfg):
            pass

    monkeypatch.setattr(core, "SlskNet", FakeNet)
    monkeypatch.setattr(credentials, "available", lambda: True)
    monkeypatch.setattr(credentials, "_dpapi", lambda _fn, data: data[::-1])
    a = core.App(Paths(tmp_path), Config(api_id=1, api_hash="h"), lambda *_: FakeTelegramSource([CHAT], []))
    a.net_cls = FakeNet
    await a.start()
    yield a
    await a.stop()


async def test_second_start_needs_no_password(app):
    assert not app.can_auto_login()
    await app.connect_slsk("ana", PW)
    assert PW not in app.paths.config.read_text(encoding="utf-8")
    assert load_config(app.paths).slsk_enabled and app.can_auto_login()
    await app.connect_slsk("ana", "")
    assert app.slsk is not None


async def test_rejected_saved_password_is_forgotten_but_not_on_network_errors(app):
    await app.connect_slsk("ana", PW)
    app.net_cls.error = OSError("sin red")
    with pytest.raises(OSError):
        await app.connect_slsk("ana", "")
    assert app.can_auto_login()
    app.net_cls.error, app.net_cls.good = None, "otra"
    with pytest.raises(LoginRejected):
        await app.connect_slsk("ana", "")
    assert not app.can_auto_login()


async def test_mistyped_password_is_not_saved(app):
    with pytest.raises(LoginRejected):
        await app.connect_slsk("ana", "mal")
    assert not app.paths.credentials.exists()


async def test_turning_remember_off_deletes_it(app):
    from dataclasses import replace

    await app.connect_slsk("ana", PW)
    await app.apply_settings(replace(app.cfg, slsk_remember=False))
    assert not app.paths.credentials.exists() and not app.can_auto_login()
    await app.connect_slsk("ana", PW)
    assert not app.paths.credentials.exists()
