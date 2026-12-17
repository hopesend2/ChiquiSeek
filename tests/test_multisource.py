"""Fase 9: descarga desde varias fuentes (mismo archivo = misma `key` en varios peers)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from tgshare.client.events import SearchResults
from tgshare.client.telegram.fake_source import fake_content

FILES = [("cancion.mp3", 700_000)]


async def search(node, q, expect_users, timeout=8.0):
    got: dict[str, SearchResults] = {}
    node.bus.subscribe(SearchResults, lambda e: got.__setitem__(e.user, e))
    await node.client.search(q)
    for _ in range(int(timeout / 0.05)):
        if len(got) >= expect_users:
            break
        await asyncio.sleep(0.05)
    return got


async def test_same_file_has_same_key_on_both_peers(hub, pnodes):
    await pnodes(hub, "ana", FILES)
    await pnodes(hub, "beto", FILES)
    carl = await pnodes(hub, "carl")
    got = await search(carl, "cancion", 2)
    assert got["ana"].items[0]["key"] == got["beto"].items[0]["key"]


async def test_switches_source_when_the_first_is_offline(hub, pnodes):
    ana = await pnodes(hub, "ana", FILES)
    await pnodes(hub, "beto", FILES)
    carl = await pnodes(hub, "carl")
    got = await search(carl, "cancion", 2)
    await ana.client.stop()  # ana se desconecta del hub
    await asyncio.sleep(0.3)
    did = await carl.downloads.enqueue("ana", got["ana"].items[0], [("beto", got["beto"].items[0]["id"])])
    assert await carl.downloads.wait(did, 10) == "done"
    row = await carl.db.get_download(did)
    assert row["peer"] == "beto"
    data = await asyncio.to_thread(Path(row["local_path"]).read_bytes)
    assert data == fake_content(1, 700_000)


async def test_switches_source_when_the_first_does_not_share_it_any_more(hub, pnodes):
    ana = await pnodes(hub, "ana", FILES)
    await pnodes(hub, "beto", FILES)
    carl = await pnodes(hub, "carl")
    got = await search(carl, "cancion", 2)
    await ana.db.set_shared(-1001, False)
    did = await carl.downloads.enqueue("ana", got["ana"].items[0], [("beto", got["beto"].items[0]["id"])])
    assert await carl.downloads.wait(did, 10) == "done"
    assert (await carl.db.get_download(did))["peer"] == "beto"


async def test_without_alternatives_denied_still_fails(hub, pnodes):
    ana = await pnodes(hub, "ana", FILES)
    carl = await pnodes(hub, "carl")
    got = await search(carl, "cancion", 1)
    await ana.db.set_shared(-1001, False)
    did = await carl.downloads.enqueue("ana", got["ana"].items[0])
    assert await carl.downloads.wait(did, 10) == "failed"


async def test_all_sources_down_waits_and_recovers(hub, pnodes):
    """Si ninguna fuente responde, la descarga no se pierde: espera y vuelve a intentarlo."""
    ana = await pnodes(hub, "ana", FILES)
    beto = await pnodes(hub, "beto", FILES)
    carl = await pnodes(hub, "carl")
    got = await search(carl, "cancion", 2)
    await ana.db.set_shared(-1001, False)
    await beto.db.set_shared(-1001, False)
    did = await carl.downloads.enqueue("ana", got["ana"].items[0], [("beto", got["beto"].items[0]["id"])])
    await asyncio.sleep(0.6)
    assert (await carl.db.get_download(did))["state"] != "done"
    await beto.db.set_shared(-1001, True)
    assert await carl.downloads.wait(did, 15) == "done"
