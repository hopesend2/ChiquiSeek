"""Credenciales de Telegram incluidas en el build: el asistente empieza en el QR."""
from __future__ import annotations

import base64
import sys
import types

from tgshare.client.builtin_api import builtin_api
from tgshare.client.config import Paths, load_config, save_config


def fake_blob(monkeypatch, api_id="12345", api_hash="abcdef"):
    key = bytes(range(16))
    raw = f"{api_id}:{api_hash}".encode()
    blob = base64.b64encode(bytes(b ^ key[i % 16] for i, b in enumerate(raw))).decode()
    m = types.ModuleType("tgshare.client._api_blob")
    m.KEY, m.BLOB = key.hex(), blob
    monkeypatch.setitem(sys.modules, "tgshare.client._api_blob", m)
    monkeypatch.setattr("tgshare.client._api_blob", m, raising=False)


def test_without_blob_nothing_is_set(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "tgshare.client._api_blob", None)  # ImportError al importarlo
    assert builtin_api() is None
    assert load_config(Paths(tmp_path)).api_id == 0


def test_blob_fills_missing_credentials(tmp_path, monkeypatch):
    fake_blob(monkeypatch)
    assert builtin_api() == (12345, "abcdef")
    cfg = load_config(Paths(tmp_path))
    assert (cfg.api_id, cfg.api_hash) == (12345, "abcdef")


def test_users_own_credentials_win(tmp_path, monkeypatch):
    fake_blob(monkeypatch)
    paths = Paths(tmp_path)
    cfg = load_config(paths)
    cfg.api_id, cfg.api_hash = 777, "mio"
    save_config(paths, cfg)
    cfg = load_config(paths)
    assert (cfg.api_id, cfg.api_hash) == (777, "mio")
