"""core.App: el nodo completo ensamblado como lo hará la GUI, con Telegram falso y un hub en proceso."""
from __future__ import annotations

import asyncio

import pytest
from nodeutil import CHAT

from tgshare.client.config import Config, Paths, load_config
from tgshare.client.core import App
from tgshare.client.events import PortStatus, SearchResults, SharesChanged, TelegramStatus
from tgshare.client.net.hub_client import LoginRejected
from tgshare.client.telegram.fake_source import FakeTelegramSource, make_file
from tgshare.client.telegram.source import BadCode
from tgshare.client.transfers.cache import sha256_file


class NoUpnp:
    def __init__(self, port, *, enabled=True, on_status=None, **_):
        self.port, self.status = port, "disabled"

    async def open(self):
        return self.status

    async def close(self):
        pass


def make_app(tmp_path, name, files=(), authorized=True, password=None, cfg_kw=None) -> App:
    paths = Paths(tmp_path / name)
    cfg = Config(api_id=1, api_hash="h", **(cfg_kw or {}))
    src = FakeTelegramSource([CHAT], [make_file(-1001, i + 1, "audio", name=n, size=s, duration=60)
                                      for i, (n, s) in enumerate(files)], authorized=authorized)
    if password:
        src.password = password
    return App(paths, cfg, lambda _p, _c: src, hub_backoff=(0.05, 0.2), upnp_factory=NoUpnp)


@pytest.fixture
async def apps(tmp_path):
    made: list[App] = []

    async def make(name, **kw):
        a = make_app(tmp_path, name, **kw)
        made.append(a)
        await a.start()
        return a

    yield make
    for a in made:
        await a.stop()


async def test_sin_api_queda_en_no_api(tmp_path):
    app = App(Paths(tmp_path / "x"), Config(), lambda *_: None, upnp_factory=NoUpnp)
    states: list[TelegramStatus] = []
    app.bus.subscribe(TelegramStatus, states.append)
    await app.start()
    try:
        assert app.tg_state == "no_api"
        assert states[-1].state == "no_api"
        assert (await app.status())["files"] == 0
    finally:
        await app.stop()


async def test_login_telegram_con_2fa(apps):
    app = await apps("a", authorized=False, password="pw2fa")
    assert app.tg_state == "need_login"
    await app.send_code(app.source.phone)
    with pytest.raises(BadCode):
        await app.sign_in(app.source.phone, "00000")
    code = app.source.code
    assert await app.sign_in(app.source.phone, code) == "need_password"
    await app.sign_in_password("pw2fa")
    assert app.tg_state == "connected"


async def test_compartir_indexar_y_buscar_entre_dos_apps(apps, hub):
    a = await apps("a", files=[("tema uno.mp3", 700_000), ("tema dos.mp3", 40_000)])
    b = await apps("b")
    a.cfg.hub_url = b.cfg.hub_url = f"ws://127.0.0.1:{hub.port}"
    await a.connect_hub("alicia", "secreto1", register=True)
    await b.connect_hub("bruno", "secreto1", register=True)
    changed: list[SharesChanged] = []
    a.bus.subscribe(SharesChanged, changed.append)

    chats = await a.list_chats()
    assert [c["chat_id"] for c in chats] == [CHAT.chat_id]
    await a.apply_selection({CHAT.chat_id: (True, "Mi música", None)})
    for _ in range(100):
        if (await a.status())["files"] == 2:
            break
        await asyncio.sleep(0.05)
    assert (await a.status())["files"] == 2

    results: list[SearchResults] = []
    b.bus.subscribe(SearchResults, results.append)
    tok = await b.search("tema")
    for _ in range(100):
        if results:
            break
        await asyncio.sleep(0.05)
    assert results and results[0].tok == tok and results[0].user == "alicia"
    item = next(i for i in results[0].items if "uno" in i["path"])
    did = await b.download("alicia", item)
    assert await b.downloads.wait(did, 10) == "done"
    row = await b.db.get_download(did)
    assert sha256_file(row["local_path"]) is not None
    assert (await b.db.get_download(did))["state"] == "done"


async def test_login_hub_rechazado(apps, hub):
    a = await apps("a")
    a.cfg.hub_url = f"ws://127.0.0.1:{hub.port}"
    await a.connect_hub("alicia", "secreto1", register=True)
    await a.disconnect_hub()
    with pytest.raises(LoginRejected):
        await a.connect_hub("alicia", "otra-clave", register=False)
    assert a.hub is None
    with pytest.raises(ConnectionError):
        await a.search("x")


async def test_ajustes_en_caliente_y_persistencia(apps, tmp_path):
    a = await apps("a")
    new = Config(**{**a.cfg.__dict__, "max_uploads": 5, "upload_speed_kbps": 100, "peer_port": 4000})
    restart = await a.apply_settings(new)
    assert restart is True  # cambió el puerto
    assert a.uploads.max_uploads == 5 and a.uploads.limiter.rate == 100 * 1024
    assert load_config(a.paths).max_uploads == 5


async def test_estado_de_puerto_se_emite(tmp_path):
    seen: list[PortStatus] = []

    class Upnp(NoUpnp):
        def __init__(self, port, *, enabled=True, on_status=None, **kw):
            super().__init__(port)
            self.cb = on_status

        async def open(self):
            self.cb("upnp")
            return "upnp"

    paths = Paths(tmp_path / "p")
    src = FakeTelegramSource([CHAT], [], authorized=True)
    app = App(paths, Config(api_id=1, api_hash="h"), lambda *_: src, upnp_factory=Upnp)
    app.bus.subscribe(PortStatus, seen.append)
    await app.start()
    try:
        await asyncio.sleep(0.1)
        assert seen and seen[0].status == "upnp" and seen[0].port == app.listener.port
    finally:
        await app.stop()


async def test_exportar(apps, tmp_path):
    a = await apps("a", files=[("a.mp3", 10)])
    await a.apply_selection({CHAT.chat_id: (True, None, None)})
    for _ in range(100):
        if (await a.status())["files"] == 1:
            break
        await asyncio.sleep(0.05)
    assert await a.export(tmp_path / "l.json") == 1
    assert "a.mp3" in (tmp_path / "l.json").read_text(encoding="utf-8")
