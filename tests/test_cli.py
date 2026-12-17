import pytest

from tgshare.client import cli
from tgshare.client.config import Config, Paths, load_config, save_config
from tgshare.client.telegram.fake_source import FakeTelegramSource
from tgshare.client.telegram.source import TgChat

CHATS = [
    TgChat(-1001, "Música Indie", "channel", False, 5),
    TgChat(-1002, "Libros", "supergroup", False, 9),
    TgChat(-1003, "Secreto", "group", True, 2),
]


def run(tmp_path, *argv, source=None):
    factory = (lambda p, c: source) if source else None
    return cli.main(["--data-dir", str(tmp_path), *argv], source_factory=factory, setup_log=False)


def with_api(tmp_path):
    save_config(Paths(tmp_path), Config(api_id=1, api_hash="h"))


def test_login_flow_with_2fa(tmp_path, monkeypatch, capsys):
    answers = iter(["777", "S3CR3T", "+34600000000", "12345", "pw"])
    monkeypatch.setattr(cli, "ask", lambda prompt, secret=False: next(answers))
    src = FakeTelegramSource(password="pw")
    assert run(tmp_path, "tg-login", source=src) == 0
    assert src.authorized
    cfg = load_config(Paths(tmp_path))
    assert (cfg.api_id, cfg.api_hash) == (777, "S3CR3T")
    assert "S3CR3T" not in capsys.readouterr().out


def test_login_bad_code(tmp_path, monkeypatch, capsys):
    with_api(tmp_path)
    answers = iter(["+34600000000", "00000"])
    monkeypatch.setattr(cli, "ask", lambda prompt, secret=False: next(answers))
    src = FakeTelegramSource()
    assert run(tmp_path, "tg-login", source=src) == 1
    assert "Código incorrecto" in capsys.readouterr().err and not src.authorized


def test_login_already_authorized(tmp_path, capsys):
    with_api(tmp_path)
    assert run(tmp_path, "tg-login", source=FakeTelegramSource(authorized=True)) == 0
    assert "Ya has iniciado" in capsys.readouterr().out


def test_chats_requires_login(tmp_path, capsys):
    with_api(tmp_path)
    assert run(tmp_path, "chats", source=FakeTelegramSource(CHATS)) == 1
    assert "tg-login" in capsys.readouterr().err


def test_chats_share_unshare(tmp_path, capsys):
    with_api(tmp_path)
    src = FakeTelegramSource(CHATS, authorized=True)
    assert run(tmp_path, "chats", source=src) == 0
    out = capsys.readouterr().out
    assert "Música Indie" in out and "-1003" in out and "protegido" in out

    assert run(tmp_path, "share", "-1001", "--alias", "Indie", "--types", "audio,video") == 0
    assert run(tmp_path, "chats", source=src) == 0
    line = next(ln for ln in capsys.readouterr().out.splitlines() if "Música Indie" in ln)
    assert line.split()[3] == "sí"  # columna «compartido»

    assert run(tmp_path, "unshare", "-1001") == 0


def test_share_protected_is_rejected(tmp_path, capsys):
    with_api(tmp_path)
    run(tmp_path, "chats", source=FakeTelegramSource(CHATS, authorized=True))
    capsys.readouterr()
    assert run(tmp_path, "share", "-1003") == 1
    assert "protegido" in capsys.readouterr().err


def test_share_unknown_and_bad_types(tmp_path, capsys):
    with_api(tmp_path)
    assert run(tmp_path, "share", "-5") == 1
    assert "tgshare chats" in capsys.readouterr().err
    run(tmp_path, "chats", source=FakeTelegramSource(CHATS, authorized=True))
    assert run(tmp_path, "share", "-1001", "--types", "mp3") == 1


def test_unavailable_exit_code(tmp_path, capsys):
    with_api(tmp_path)
    src = FakeTelegramSource(CHATS, authorized=True)
    src.available = False
    assert run(tmp_path, "chats", source=src) == 2


def test_parser_requires_command(tmp_path):
    with pytest.raises(SystemExit):
        run(tmp_path)
