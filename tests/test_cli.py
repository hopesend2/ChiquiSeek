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
    assert run(tmp_path, "tg-login", "--phone", source=src) == 0
    assert src.authorized
    cfg = load_config(Paths(tmp_path))
    assert (cfg.api_id, cfg.api_hash) == (777, "S3CR3T")
    assert "S3CR3T" not in capsys.readouterr().out


def test_login_bad_code(tmp_path, monkeypatch, capsys):
    with_api(tmp_path)
    answers = iter(["+34600000000", "00000"])
    monkeypatch.setattr(cli, "ask", lambda prompt, secret=False: next(answers))
    src = FakeTelegramSource()
    assert run(tmp_path, "tg-login", "--phone", source=src) == 1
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


# ───────────── Fase 2: index / tree / find / export ─────────────

def indexed_env(tmp_path):
    from tgshare.client.telegram.fake_source import make_file

    with_api(tmp_path)
    files = [
        make_file(-1001, 1, "audio", name="Artista - Tema.mp3", size=8_597_234, duration=221),
        make_file(-1001, 2, "document", name="partitura.pdf", size=1_153_434),
        make_file(-1002, 1, "document", name="dune.epub", size=2000),
    ]
    src = FakeTelegramSource(CHATS, files, authorized=True)
    run(tmp_path, "chats", source=src)
    run(tmp_path, "share", "-1001", "--alias", "Música")
    return src


def test_index_tree_find_export(tmp_path, capsys):
    src = indexed_env(tmp_path)
    capsys.readouterr()
    assert run(tmp_path, "index", source=src) == 0
    assert "2 archivos" in capsys.readouterr().out

    assert run(tmp_path, "tree") == 0
    out = capsys.readouterr().out
    assert "[Música]" in out and "Artista - Tema.mp3  (8,2 MB)  3:41" in out and "dune" not in out
    assert "2 archivos, 3 carpetas" in out

    assert run(tmp_path, "find", "artista -live") == 0
    assert "Música/Audio/Artista - Tema.mp3" in capsys.readouterr().out
    assert run(tmp_path, "find", "dune") == 0
    assert "Sin resultados" in capsys.readouterr().out

    dest = tmp_path / "lista.csv"
    assert run(tmp_path, "export", str(dest)) == 0
    assert dest.read_text(encoding="utf-8-sig").splitlines()[0] == "path,size,kind,dur"


def test_index_errors(tmp_path, capsys):
    with_api(tmp_path)
    src = FakeTelegramSource(CHATS, authorized=True)
    assert run(tmp_path, "index", source=src) == 1  # nada compartido
    assert "No hay chats compartidos" in capsys.readouterr().err
    run(tmp_path, "chats", source=src)
    assert run(tmp_path, "index", "-1001", source=src) == 1  # no compartido
    assert run(tmp_path, "index", source=FakeTelegramSource(CHATS)) == 1  # sin login


def test_tree_empty(tmp_path, capsys):
    assert run(tmp_path, "tree") == 0
    assert "No hay archivos" in capsys.readouterr().out


# ───────────── Fase 3: fetch ─────────────

def fetch_env(tmp_path, size=700_000):
    from tgshare.client.telegram.fake_source import make_file

    with_api(tmp_path)
    src = FakeTelegramSource(CHATS, [make_file(-1001, 3, "audio", name="gran:archivo.mp3", size=size)],
                             authorized=True)
    run(tmp_path, "chats", source=src)
    run(tmp_path, "share", "-1001")
    run(tmp_path, "index", source=src)
    return src


def test_fetch_full_and_cached(tmp_path, capsys):
    import hashlib

    from tgshare.client.telegram.fake_source import fake_content

    src = fetch_env(tmp_path)
    dest = tmp_path / "out"
    dest.mkdir()
    capsys.readouterr()
    assert run(tmp_path, "fetch", "1", str(dest), source=src) == 0
    got = dest / "granarchivo.mp3"  # nombre saneado
    assert got.read_bytes() == fake_content(3, 700_000)
    assert hashlib.sha256(got.read_bytes()).hexdigest() in capsys.readouterr().out
    assert not (dest / "granarchivo.mp3.part").exists()

    calls = len(src.stream_calls)
    assert run(tmp_path, "fetch", "1", str(dest / "otra.mp3"), source=src) == 0
    assert len(src.stream_calls) == calls  # segunda vez: desde la caché
    assert run(tmp_path, "fetch", "1", str(dest / "otra.mp3"), source=src) == 1  # ya existe


def test_fetch_resumes_from_part(tmp_path, capsys):
    from tgshare.client.telegram.fake_source import fake_content

    src = fetch_env(tmp_path)
    full = fake_content(3, 700_000)
    dest = tmp_path / "x.mp3"
    (tmp_path / "x.mp3.part").write_bytes(full[:123_456])  # descarga cortada
    src.stream_calls.clear()
    assert run(tmp_path, "fetch", "1", str(dest), source=src) == 0
    assert src.stream_calls == [(-1001, 3, 123_456)]  # pidió desde donde se quedó
    assert dest.read_bytes() == full
    assert "Reanudando" in capsys.readouterr().out


def test_fetch_errors(tmp_path, capsys):
    src = fetch_env(tmp_path)
    assert run(tmp_path, "fetch", "99", str(tmp_path / "a"), source=src) == 1
    src.mark_gone(-1001, 3)
    assert run(tmp_path, "fetch", "1", str(tmp_path / "a"), source=src) == 1
    assert "ya no existe" in capsys.readouterr().err
    assert run(tmp_path, "fetch", "1", str(tmp_path / "a"), source=src) == 1  # ahora figura como borrado


def test_login_qr_default(tmp_path, monkeypatch, capsys):
    with_api(tmp_path)
    src = FakeTelegramSource()
    src.qr_refreshes = 2  # el primer QR caduca y se muestra otro
    assert run(tmp_path, "tg-login", source=src) == 0
    out = capsys.readouterr().out
    assert src.authorized and out.count("tg://login?token=") == 2 and "Vincular dispositivo" in out


def test_login_qr_with_2fa(tmp_path, monkeypatch):
    with_api(tmp_path)
    monkeypatch.setattr(cli, "ask", lambda prompt, secret=False: "pw")
    src = FakeTelegramSource(password="pw")
    assert run(tmp_path, "tg-login", source=src) == 0 and src.authorized


def test_lang_flag_translates_output_and_help(tmp_path, monkeypatch, capsys):
    assert run(tmp_path, "--lang", "en", "tree") == 0
    assert "There are no shared files" in capsys.readouterr().out
    assert run(tmp_path, "--lang", "es", "tree") == 0
    assert "No hay archivos compartidos" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        run(tmp_path, "--lang", "en", "--help")
    assert "list your groups and channels" in capsys.readouterr().out


def test_env_var_sets_language_and_flag_wins(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TGSHARE_LANG", "en")
    assert run(tmp_path, "tree") == 0
    assert "There are no shared files" in capsys.readouterr().out
    assert run(tmp_path, "--lang", "es", "tree") == 0  # el flag gana a la variable
    assert "No hay archivos compartidos" in capsys.readouterr().out


def test_language_from_config_is_used_without_flag_or_env(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("TGSHARE_LANG")
    save_config(Paths(tmp_path), Config(language="en"))
    assert run(tmp_path, "tree") == 0
    assert "There are no shared files" in capsys.readouterr().out
