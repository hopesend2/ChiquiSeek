"""5.3: descargas persistentes, reanudación, verificación y reintento en cola (hub + 2 clientes con fake)."""
import asyncio
import hashlib
from pathlib import Path

import pytest
from nodeutil import make_pnode

from tgshare.client.events import SearchResults
from tgshare.client.net.connector import ConnectFailed, PeerOffline
from tgshare.client.telegram.fake_source import fake_content
from tgshare.client.transfers.downloads import DownloadManager, IgnoredUser

MB5 = 5 * 1024 * 1024


async def until(pred, timeout=8.0):
    async def wait():
        while not pred():
            await asyncio.sleep(0.02)

    await asyncio.wait_for(wait(), timeout)


class CutReader:
    """Envuelve el lector de una conexión y simula un corte (EOF) tras `limit` bytes."""

    def __init__(self, reader, limit):
        self._r, self.left = reader, limit

    async def read(self, n=-1):
        if self.left <= 0:
            return b""
        data = await self._r.read(min(n, self.left))
        self.left -= len(data)
        return data

    def __getattr__(self, name):
        return getattr(self._r, name)


def flaky(node, cut_at: int, times: int = 1):
    """Hace que las primeras `times` conexiones de `node` se corten tras `cut_at` bytes de cuerpo."""
    real = node.connector.connect
    state = {"left": times}

    async def connect(user):
        conn = await real(user)
        if state["left"] > 0:
            state["left"] -= 1
            # antes del cuerpo llegan la respuesta `ready`; contamos solo bytes tras ella: se aplica en _talk
            conn.reader = CutAfterReady(conn.reader, cut_at)
        return conn

    node.downloads._connect = connect


class CutAfterReady(CutReader):
    """Deja pasar el frame `ready` (4 bytes de longitud + JSON) y corta tras `limit` bytes del cuerpo."""

    def __init__(self, reader, limit):
        super().__init__(reader, 1 << 60)
        self.limit, self.stage, self.header_left = limit, "len", 4

    async def readexactly(self, n):
        data = await self._r.readexactly(n)
        if self.stage == "len":
            self.stage, self.header_left = "json", int.from_bytes(data, "big")
        elif self.stage == "json":
            self.stage = "body"
        return data

    async def read(self, n=-1):
        if self.stage != "body":
            return await self._r.read(n)
        if self.limit <= 0:
            return b""
        data = await self._r.read(min(n, self.limit))
        self.limit -= len(data)
        return data


def item_of(node, name):
    async def find():
        return next(i for i in await node.tree.items() if i["path"].endswith("/" + name))

    return find()


async def test_acceptance_search_download_cut_at_40_percent_resume(hub, pnodes):
    u = await pnodes(hub, "ulises", [("grande.mp3", MB5), ("otro.mp3", 1000)])
    d = await pnodes(hub, "dora")
    # buscar
    found = []
    d.bus.subscribe(SearchResults, found.append)
    await d.client.search("grande")
    await until(lambda: found)
    item = found[0].items[0]
    assert found[0].user == "ulises" and item["size"] == MB5
    # descargar y cortar la conexión al 40 %
    flaky(d, cut_at=int(MB5 * 0.4))
    did = await d.downloads.enqueue("ulises", item)
    await until(lambda: any(r.error and "cortada" in r.error for r in d.ups("down")))
    part = Path((await d.db.get_download(did))["local_path"] + ".part")
    cut_size = part.stat().st_size
    assert 0 < cut_size <= int(MB5 * 0.4) + 262144
    # reanudar (reintento automático) → bytes idénticos
    assert await d.downloads.wait(did, 30) == "done"
    row = await d.db.get_download(did)
    final = Path(row["local_path"])
    assert final.read_bytes() == fake_content(1, MB5)
    assert row["sha256"] == hashlib.sha256(fake_content(1, MB5)).hexdigest()
    assert not part.exists() and final.is_relative_to(d.dl_dir.resolve())
    # el segundo intento pidió desde donde se quedó, no desde cero
    assert any(call[2] > 0 for call in u.src.stream_calls) or u.cache.contains("tg-d1")
    assert any(e.mode == "direct" for e in d.ups("down", "transferring"))


async def test_request_for_an_id_of_an_unshared_chat_is_denied(hub, pnodes):
    u = await pnodes(hub, "ulises", [("a.mp3", 1000)])
    d = await pnodes(hub, "dora")
    item = await item_of(u, "a.mp3")
    await u.db.set_shared(-1001, False)
    did = await d.downloads.enqueue("ulises", item)
    assert await d.downloads.wait(did, 10) == "failed"
    assert (await d.db.get_download(did))["error"] == "not_shared"
    assert not Path((await d.db.get_download(did))["local_path"]).exists()


async def test_integrity_failure_discards_the_file(hub, pnodes):
    u = await pnodes(hub, "ulises", [("a.mp3", 50_000)])
    d = await pnodes(hub, "dora")
    item = await item_of(u, "a.mp3")
    did = await d.downloads.enqueue("ulises", item)
    assert await d.downloads.wait(did, 10) == "done"
    assert u.cache.contains("tg-d1")  # ahora U enviará el sha256
    u.cache.sha256 = lambda key: "00" * 32  # y es incorrecto
    did2 = await d.downloads.enqueue("ulises", item)
    assert await d.downloads.wait(did2, 10) == "failed"
    row = await d.db.get_download(did2)
    assert row["error"] == "integrity"
    assert not Path(row["local_path"]).exists() and not Path(row["local_path"] + ".part").exists()


async def test_second_downloader_is_queued_remotely_and_finishes_after(hub, pnodes):
    u = await pnodes(hub, "ulises", [("a.mp3", 300_000)], max_uploads=1, chunk_delay=0.05)
    d1 = await pnodes(hub, "dora")
    d2 = await pnodes(hub, "dario")
    item = await item_of(u, "a.mp3")
    id1 = await d1.downloads.enqueue("ulises", item)
    await until(lambda: u.uploads.active == 1)
    id2 = await d2.downloads.enqueue("ulises", item)
    await until(lambda: any(e.state == "queued_remote" and e.pos == 1 for e in d2.updates))
    assert (await d2.db.get_download(id2))["state"] in ("queued_remote", "connecting", "queued_local")
    assert await d1.downloads.wait(id1, 20) == "done"
    assert await d2.downloads.wait(id2, 20) == "done"
    assert Path((await d2.db.get_download(id2))["local_path"]).read_bytes() == fake_content(1, 300_000)


async def test_pause_resume_and_cancel(hub, pnodes):
    u = await pnodes(hub, "ulises", [("a.mp3", 600_000), ("b.mp3", 600_000)], chunk_delay=0.03)
    d = await pnodes(hub, "dora")
    did = await d.downloads.enqueue("ulises", await item_of(u, "a.mp3"))
    await until(lambda: (p := Path((d.dl_dir / "Música" / "Audio" / "a.mp3").as_posix() + ".part")).exists()
                and p.stat().st_size > 50_000)
    await d.downloads.pause(did)
    row = await d.db.get_download(did)
    assert row["state"] == "paused"
    size_at_pause = Path(row["local_path"] + ".part").stat().st_size
    assert 0 < size_at_pause < 600_000
    await asyncio.sleep(0.2)
    assert Path(row["local_path"] + ".part").stat().st_size == size_at_pause  # no sigue bajando
    while u.uploads.active:  # el peer tarda un instante en notar el corte
        await asyncio.sleep(0.02)
    await d.downloads.resume(did)
    assert await d.downloads.wait(did, 20) == "done"
    assert Path(row["local_path"]).read_bytes() == fake_content(1, 600_000)

    did2 = await d.downloads.enqueue("ulises", await item_of(u, "b.mp3"))
    await until(lambda: Path((d.dl_dir / "Música" / "Audio" / "b.mp3").as_posix() + ".part").exists())
    await d.downloads.cancel(did2)
    row2 = await d.db.get_download(did2)
    assert row2["state"] == "cancelled" and not Path(row2["local_path"] + ".part").exists()


async def test_downloads_survive_a_restart(hub, pnodes, tmp_path):
    u = await pnodes(hub, "ulises", [("a.mp3", 100_000)])
    d = await pnodes(hub, "dora")
    item = await item_of(u, "a.mp3")

    async def offline(user):
        raise PeerOffline(user)

    d.downloads._connect = offline
    did = await d.downloads.enqueue("ulises", item)
    await until(lambda: d.ups("down", "queued_remote"))
    await d.downloads.stop()  # «cerrar el programa»
    assert (await d.db.get_download(did))["state"] in ("queued_remote", "connecting", "queued_local")

    reborn = DownloadManager(d.db, d.connector.connect, d.dl_dir, d.bus, retry_interval=0.3, retry_delay=0.1)
    await reborn.start()  # al arrancar vuelven a la cola
    try:
        assert await reborn.wait(did, 15) == "done"
        assert Path((await d.db.get_download(did))["local_path"]).read_bytes() == fake_content(1, 100_000)
    finally:
        await reborn.stop()


async def test_paused_and_failed_do_not_restart_by_themselves(hub, pnodes):
    d = await pnodes(hub, "dora")
    a = await d.db.add_download("x", 1, "c/Audio/a.mp3", 10, str(d.dl_dir / "a.mp3"), "paused")
    b = await d.db.add_download("x", 2, "c/Audio/b.mp3", 10, str(d.dl_dir / "b.mp3"), "failed")
    await d.downloads.start()
    await asyncio.sleep(0.2)
    assert [(await d.db.get_download(i))["state"] for i in (a, b)] == ["paused", "failed"]


async def test_gives_up_after_max_attempts(hub, pnodes):
    d = await pnodes(hub, "dora", max_attempts=3)

    async def never(user):
        raise ConnectFailed(user)

    d.downloads._connect = never
    did = await d.downloads.enqueue("x", {"id": 1, "path": "c/Audio/a.mp3", "size": 10})
    assert await d.downloads.wait(did, 10) == "failed"
    assert "sin conexión" in (await d.db.get_download(did))["error"]


async def test_size_changed_at_origin_restarts_with_the_new_size(hub, pnodes):
    u = await pnodes(hub, "ulises", [("a.mp3", 100_000)])
    d = await pnodes(hub, "dora")
    item = {**await item_of(u, "a.mp3"), "size": 777}  # el listado quedó viejo
    did = await d.downloads.enqueue("ulises", item)
    assert await d.downloads.wait(did, 10) == "done"
    row = await d.db.get_download(did)
    assert row["size"] == 100_000 and Path(row["local_path"]).read_bytes() == fake_content(1, 100_000)


# ───────────── enqueue: seguridad de rutas, duplicados, ignorados ─────────────

async def test_remote_paths_are_confined_to_the_download_dir(hub, pnodes):
    d = await pnodes(hub, "dora")

    async def never(user):
        raise PeerOffline(user)

    d.downloads._connect = never
    evils = ("../../evil.txt", "..\\..\\evil.txt", "C:\\Windows\\x.dll", "/etc/passwd", "a/CON.txt",
             "a/../../b")
    for evil in evils:
        did = await d.downloads.enqueue("x", {"id": hash(evil) % 10_000, "path": evil, "size": 1})
        local = Path((await d.db.get_download(did))["local_path"])
        assert local.resolve().is_relative_to(d.dl_dir.resolve()), evil
    await d.downloads.stop()


async def test_duplicate_enqueue_and_unique_names(hub, pnodes):
    u = await pnodes(hub, "ulises", [("a.mp3", 5000)])
    d = await pnodes(hub, "dora")
    item = await item_of(u, "a.mp3")
    id1 = await d.downloads.enqueue("ulises", item)
    assert await d.downloads.enqueue("ulises", item) == id1  # ya está en curso
    assert await d.downloads.wait(id1, 10) == "done"
    id2 = await d.downloads.enqueue("ulises", item)  # descarga terminada: es una nueva, sin pisar la anterior
    assert id2 != id1
    assert await d.downloads.wait(id2, 10) == "done"
    p1, p2 = [Path((await d.db.get_download(i))["local_path"]) for i in (id1, id2)]
    assert p1 != p2 and p2.name == "a (2).mp3" and p1.exists() and p2.exists()


async def test_ignored_user_cannot_be_downloaded_from(hub, pnodes):
    d = await pnodes(hub, "dora")
    await d.db.set_ignored("Ulises")
    with pytest.raises(IgnoredUser):
        await d.downloads.enqueue("ulises", {"id": 1, "path": "c/Audio/a.mp3", "size": 1})


async def test_make_pnode_helper_is_importable():
    assert callable(make_pnode)
