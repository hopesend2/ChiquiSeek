"""Lista de seguridad y privacidad (PLAN.md sección 9) que se puede comprobar de forma automática."""
from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path

import pytest
from test_core import make_app

from tgshare.client.events import SearchResults
from tgshare.common.logfilter import SecretFilter, quiet_libraries, redact
from tgshare.hub.relay import Relay

# ───────────────────────── logs ─────────────────────────


@pytest.mark.parametrize("text", [
    "api_hash=HASH123", "api_hash: HASH123", "password = HASH123", 'send {"t": "login", "pw": "HASH123"}',
    "pass=HASH123", "session:HASH123", "code=HASH123", "tok: HASH123", "'password': 'HASH123'",
])
def test_redact_hides_the_secret(text):
    assert "HASH123" not in redact(text)


def test_redact_hides_json_values_with_spaces_and_escapes():
    out = redact('{"t":"login","user":"ana","pw":"mi clave \\"larga\\" y rara","port":4000}')
    assert "clave" not in out and "rara" not in out
    assert '"user":"ana"' in out and '"port":4000' in out  # el resto se conserva


def test_redact_leaves_normal_text_alone():
    assert redact("conexión directa con ana fallida") == "conexión directa con ana fallida"


def test_libraries_never_log_frames_at_debug():
    """websockets y telethon vuelcan tramas completas (contraseña, teléfono) en DEBUG."""
    quiet_libraries(logging.DEBUG)
    assert logging.getLogger("websockets").getEffectiveLevel() >= logging.INFO
    assert logging.getLogger("telethon").getEffectiveLevel() >= logging.WARNING


def test_handler_filter_scrubs_records(tmp_path):
    h = logging.FileHandler(tmp_path / "x.log", encoding="utf-8")
    h.addFilter(SecretFilter())
    log = logging.getLogger("t.sec")
    log.addHandler(h)
    log.setLevel(logging.INFO)
    log.info("recibido %s", '{"pw": "SECRETO42"}')
    log.removeHandler(h)
    h.close()
    assert "SECRETO42" not in (tmp_path / "x.log").read_text(encoding="utf-8")


# ───────────────────────── privacidad de Telegram ─────────────────────────


async def test_no_telegram_data_goes_over_the_network(tmp_path, hub, monkeypatch):
    """Teléfono, api_hash, 2FA e ids de chat/mensaje no salen del PC (ni al hub ni a otros peers)."""
    sent: list[bytes] = []
    real_write = asyncio.StreamWriter.write

    def spy_write(self, data):
        sent.append(bytes(data))
        return real_write(self, data)

    monkeypatch.setattr(asyncio.StreamWriter, "write", spy_write)

    from websockets.asyncio.client import ClientConnection

    real_send = ClientConnection.send

    async def spy_ws(self, message, *a, **k):
        sent.append(message.encode() if isinstance(message, str) else bytes(message))
        return await real_send(self, message, *a, **k)

    monkeypatch.setattr(ClientConnection, "send", spy_ws)

    a = make_app(tmp_path, "a", files=[("cancion.mp3", 300_000)], authorized=False, password="DOSPASOS-77")
    a.cfg.api_hash = "APIHASH-SECRETO-XYZ"
    a.cfg.hub_url = f"ws://127.0.0.1:{hub.port}"
    b = make_app(tmp_path, "b")
    b.cfg.hub_url = a.cfg.hub_url
    await a.start()
    await b.start()
    try:
        phone = a.source.phone
        await a.send_code(phone)
        assert await a.sign_in(phone, a.source.code) == "need_password"
        await a.sign_in_password("DOSPASOS-77")
        await a.connect_hub("alicia", "clave-tgshare-9", register=True)
        await b.connect_hub("bruno", "clave-bruno-9", register=True)
        await a.list_chats()
        await a.apply_selection({-1001: (True, None, None)})
        for _ in range(100):
            if (await a.status())["files"] == 1:
                break
            await asyncio.sleep(0.05)
        got: list[SearchResults] = []
        b.bus.subscribe(SearchResults, got.append)
        await b.search("cancion")
        for _ in range(100):
            if got:
                break
            await asyncio.sleep(0.05)
        did = await b.download("alicia", got[0].items[0])
        assert await b.downloads.wait(did, 10) == "done"
    finally:
        await a.stop()
        await b.stop()

    blob = b"\n".join(sent)
    assert b"cancion" in blob and b"alicia" in blob  # el espía sí ve tráfico
    # la contraseña de tgshare sí viaja al hub (es su login, por WSS en producción), pero nada de Telegram:
    for secret in (phone, "APIHASH-SECRETO-XYZ", "DOSPASOS-77", a.source.code, "-1001", "1001"):
        assert secret.encode() not in blob, secret


# ───────────────────────── hub: nada en disco ─────────────────────────


async def test_hub_keeps_no_ips_or_searches_on_disk(tmp_path, hub, raws, caplog):
    caplog.set_level(logging.INFO)
    a, b = await raws(hub, "ana"), await raws(hub, "beto")
    await a.send({"t": "search", "tok": "00aa00aa00aa00aa", "q": "BUSQUEDA-UNICA-QWERTY"})
    await b.recv("search_in")
    await a.send({"t": "browse", "tok": "00bb00bb00bb00bb", "to": "beto"})
    await b.recv("browse_in")
    await hub.stop()
    data = b"".join(p.read_bytes() for p in Path(hub.cfg.db_path).parent.glob("hub.db*"))
    assert data, "no se encontró la base de datos del hub"
    assert b"127.0.0.1" not in data and b"BUSQUEDA-UNICA" not in data
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "127.0.0.1" not in text.replace("escuchando en 127.0.0.1", "") and "BUSQUEDA-UNICA" not in text


# ───────────────────────── red: nada se atasca ─────────────────────────


async def test_relay_pipe_gives_up_when_the_other_end_does_not_read():
    class Src:
        async def read(self, n):
            return b"x" * n

    class Dst:
        def write(self, data): ...

        async def drain(self):
            await asyncio.Event().wait()  # el destino nunca lee

        def can_write_eof(self):
            return False

        def close(self): ...

    from tgshare.hub.relay import Throttle

    relay = Relay(idle=0.2)
    await asyncio.wait_for(relay._pipe(Src(), Dst(), Throttle(0)), 3.0)


async def test_download_refuses_when_the_disk_cannot_hold_it(tmp_path, hub, pnodes, monkeypatch):
    """El tamaño lo anuncia el otro extremo: si no cabe en disco, la descarga falla sin escribir nada."""
    await pnodes(hub, "ana", [("grande.bin", 600_000)])
    b = await pnodes(hub, "beto")
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: shutil._ntuple_diskusage(10**9, 10**9 - 1000, 1000))
    got: list[SearchResults] = []
    b.bus.subscribe(SearchResults, got.append)
    await b.client.search("grande")
    for _ in range(100):
        if got:
            break
        await asyncio.sleep(0.05)
    did = await b.downloads.enqueue("ana", got[0].items[0])
    assert await b.downloads.wait(did, 10) == "failed"
    row = await b.db.get_download(did)
    assert row["error"] == "disk_full"
    assert not list(b.dl_dir.rglob("*.part")) or all(p.stat().st_size == 0 for p in b.dl_dir.rglob("*.part"))



@pytest.mark.parametrize("url", ["wss://hub.ejemplo.com", "ws://127.0.0.1:8765", "ws://localhost:8765",
                                 "ws://192.168.1.20:8765", "ws://[::1]:8765", "ws://100.101.102.103:8765"])
def test_hub_url_allowed(url):
    from tgshare.client.core import check_hub_url

    check_hub_url(url)


@pytest.mark.parametrize("url", ["ws://hub.ejemplo.com", "ws://8.8.8.8:8765", "http://hub", "hub.ejemplo.com",
                                 ""])
def test_hub_url_refused(url):
    from tgshare.client.core import InsecureHubUrl, check_hub_url

    with pytest.raises(InsecureHubUrl):
        check_hub_url(url)
