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
    cfg.api_id, cfg.api_hash, cfg.api_builtin = 777, "mio", False
    save_config(paths, cfg)
    cfg = load_config(paths)
    assert (cfg.api_id, cfg.api_hash) == (777, "mio")


def test_builtin_credentials_are_not_saved(tmp_path, monkeypatch):
    fake_blob(monkeypatch)
    paths = Paths(tmp_path)
    cfg = load_config(paths)
    assert cfg.api_builtin
    cfg.slsk_port = 5000
    save_config(paths, cfg)
    text = paths.config.read_text(encoding="utf-8")
    assert "api_hash" not in text and "api_id" not in text and "api_builtin" not in text
    assert load_config(paths).slsk_port == 5000


def test_own_credentials_are_kept_on_save(tmp_path, monkeypatch):
    fake_blob(monkeypatch)
    paths = Paths(tmp_path)
    cfg = load_config(paths)
    cfg.api_id, cfg.api_hash, cfg.api_builtin = 777, "mio", False
    save_config(paths, cfg)
    assert "mio" in paths.config.read_text(encoding="utf-8")
    again = load_config(paths)
    assert (again.api_id, again.api_hash, again.api_builtin) == (777, "mio", False)
