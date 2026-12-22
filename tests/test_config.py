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
    assert cfg.upload_speed_kbps == Config().upload_speed_kbps
    assert not hasattr(cfg, "foo")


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


def test_slsk_config_roundtrip_and_defaults(tmp_path):
    paths = Paths(tmp_path)
    cfg = load_config(paths)
    assert cfg.slsk_enabled is False and cfg.slsk_port == 0
    assert cfg.slsk_server == "server.slsknet.org:2416"
    cfg.slsk_enabled, cfg.slsk_username, cfg.slsk_port = True, "ana_slsk", 51234
    save_config(paths, cfg)
    again = load_config(paths)
    assert (again.slsk_enabled, again.slsk_username, again.slsk_port) == (True, "ana_slsk", 51234)
    assert "password" not in paths.config.read_text(encoding="utf-8").lower()


def test_slsk_password_never_logged(tmp_path):
    from tgshare.common.logfilter import redact

    line = "Login(username='ana', password='s3cr et', md5hash='abc123', minor_version=1)"
    out = redact(line)
    assert "s3cr" not in out and "abc123" not in out and "ana" in out
    setup_logging(tmp_path / "logs", level=logging.DEBUG, console=False)
    try:
        assert logging.getLogger("aioslsk").getEffectiveLevel() >= logging.INFO
        logging.getLogger("aioslsk").info("send %s", line)
        for h in logging.getLogger().handlers:
            h.flush()
        text = "".join(f.read_text(encoding="utf-8") for f in (tmp_path / "logs").iterdir())
        assert "s3cr" not in text and "abc123" not in text
    finally:
        for h in list(logging.getLogger().handlers):
            logging.getLogger().removeHandler(h)
            h.close()


def _load(tmp_path, toml):
    paths = Paths(tmp_path)
    paths.config.write_text(toml, encoding="utf-8")
    return load_config(paths)


def test_wrong_type_falls_back_to_default(tmp_path, caplog):
    cfg = _load(tmp_path, 'upnp = "si"\nslsk_username = 5\nignored_users = [1]\n')
    d = Config()
    assert (cfg.upnp, cfg.slsk_username, cfg.ignored_users) == (d.upnp, d.slsk_username, d.ignored_users)
    assert "valor no válido para upnp" in caplog.text


def test_numeric_string_is_converted_and_bool_rejected(tmp_path):
    cfg = _load(tmp_path, 'slsk_port = "2234"\nmax_uploads = true\n')
    assert cfg.slsk_port == 2234
    assert cfg.max_uploads == Config().max_uploads


def test_out_of_range_is_clamped(tmp_path):
    cfg = _load(tmp_path, "cache_max_gb = -1\nmax_uploads = 999\nslsk_port = 80\nwish_interval_min = 1\n")
    assert (cfg.cache_max_gb, cfg.max_uploads, cfg.slsk_port, cfg.wish_interval_min) == (1, 50, 1024, 5)
    assert _load(tmp_path, "slsk_port = 0\n").slsk_port == 0
    assert _load(tmp_path, "slsk_port = 70000\n").slsk_port == 65534


def test_unknown_keys_and_api_builtin_are_ignored(tmp_path, caplog):
    caplog.set_level("INFO")
    cfg = _load(tmp_path, 'rara = "secreto"\napi_builtin = true\n')
    assert cfg.api_builtin is False
    assert "rara" in caplog.text and "secreto" not in caplog.text
