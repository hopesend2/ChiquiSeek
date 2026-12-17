import logging

from tgshare.client.config import Config, Paths, load_config, save_config
from tgshare.client.logs import setup_logging


def test_config_roundtrip(tmp_path):
    paths = Paths(tmp_path / "data")
    cfg = load_config(paths)
    assert cfg == Config()  # sin fichero: valores por defecto

    cfg.api_id = 12345
    cfg.api_hash = "abc"
    cfg.username = "ñandú"
    cfg.max_uploads = 5
    cfg.ignored_users = ["x", "y"]
    save_config(paths, cfg)

    again = load_config(paths)
    assert again == cfg
    assert paths.config.exists()


def test_config_ignores_unknown_and_fills_missing(tmp_path):
    paths = Paths(tmp_path)
    paths.config.write_text('max_uploads = 7\nfoo = "bar"\n', encoding="utf-8")
    cfg = load_config(paths)
    assert cfg.max_uploads == 7
    assert cfg.max_downloads == Config().max_downloads


def test_paths_and_download_dir(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()
    assert paths.cache.is_dir() and paths.logs.is_dir()
    assert paths.download_dir(Config()) == tmp_path / "downloads"
    assert paths.download_dir(Config(download_dir="D:/x")).as_posix() == "D:/x"


def test_logging_writes_file_and_hides_secrets(tmp_path):
    setup_logging(tmp_path / "logs", console=False)
    logging.getLogger("t").info("login api_hash=SECRET123 ok")
    for h in logging.getLogger().handlers:
        h.flush()
    text = (tmp_path / "logs" / "tgshare.log").read_text(encoding="utf-8")
    assert "SECRET123" not in text and "api_hash=***" in text
    for h in list(logging.getLogger().handlers):  # liberar el fichero en Windows
        logging.getLogger().removeHandler(h)
        h.close()
