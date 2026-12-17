"""4.5: hub en proceso + clientes con FakeTelegramSource."""
import asyncio
import json
import os
from dataclasses import dataclass, field

import pytest
from hubutil import FakeClock, start_hub

from tgshare.client.db import Database
from tgshare.client.events import BrowseResult, EventBus, HubError, HubStatus, SearchResults, SharesChanged
from tgshare.client.net.hub_client import (
    HubClient,
    LoginRejected,
    pack_listing,
    unpack_listing,
)
from tgshare.client.shares.indexer import Indexer
from tgshare.client.shares.tree import ShareTree
from tgshare.client.telegram.fake_source import FakeTelegramSource, make_file
from tgshare.client.telegram.source import TgChat
from tgshare.common.protocol import MAX_BROWSE_DATA, ProtocolError


@dataclass
class Node:
    name: str
    db: Database
    tree: ShareTree
    bus: EventBus
    client: HubClient
    results: list = field(default_factory=list)
    browses: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    status: list = field(default_factory=list)


async def until(pred, timeout=3.0):
    async def wait():
        while not pred():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(wait(), timeout)


async def make_node(tmp_path, hub, name, names, *, pw="secreto1", register=True, start=True, **kw) -> Node:
    db = await Database.open(tmp_path / f"{name}.db")
    chat = TgChat(-1001, f"Chat de {name}", "channel", False, 3)
    files = [make_file(-1001, i + 1, "audio", name=n, size=1000 + i, duration=60 + i)
             for i, n in enumerate(names)]
    src = FakeTelegramSource([chat], files, authorized=True)
    await src.connect()
    await db.upsert_chats([chat])
    await db.set_shared(-1001, True)
    await Indexer(db, src).index_chat(-1001)
    bus = EventBus()
    tree = ShareTree(db, bus)
    kw.setdefault("backoff", (0.05, 0.2))
    client = HubClient(f"ws://127.0.0.1:{hub.port}", name, pw, db, tree, bus, register=register, **kw)
    node = Node(name, db, tree, bus, client)
    bus.subscribe(SearchResults, node.results.append)
    bus.subscribe(BrowseResult, node.browses.append)
    bus.subscribe(HubError, node.errors.append)
    bus.subscribe(HubStatus, node.status.append)
    if start:
        client.start()
        await client.wait_connected()
    return node


@pytest.fixture
async def nodes(tmp_path):
    made: list[Node] = []

    async def make(hub, name, names, **kw) -> Node:
        n = await make_node(tmp_path, hub, name, names, **kw)
        made.append(n)
        return n

    yield make
    for n in made:
        await n.client.stop()
        await n.db.close()


async def test_acceptance_search_browse_login_ratelimit(hub, nodes):
    ana = await nodes(hub, "ana", ["Tema de Ana.mp3", "otra cosa.pdf"])
    bob = await nodes(hub, "bob", ["Tema de Bob.mp3", "Tema (live).mp3"])
    cris = await nodes(hub, "cris", ["tema de cris.mp3", "nada.txt"])

    # A busca y recibe resultados de B y C, pero no los suyos
    tok = await ana.client.search("tema -live")
    await until(lambda: len(ana.results) >= 2)
    await asyncio.sleep(0.2)
    assert sorted(r.user for r in ana.results) == ["bob", "cris"]
    assert all(r.tok == tok for r in ana.results)
    by_user = {r.user: r for r in ana.results}
    assert [i["path"] for i in by_user["bob"].items] == ["Chat de bob/Audio/Tema de Bob.mp3"]  # sin «live»
    assert by_user["cris"].items[0]["kind"] == "audio" and by_user["cris"].items[0]["dur"] == 60
    assert not ana.errors

    # B explora a C
    await bob.client.browse("cris")
    await until(lambda: bob.browses)
    assert bob.browses[0].user == "cris"
    assert bob.browses[0].items == await cris.tree.items()
    assert len(bob.browses[0].items) == 2

    # (el cuarto login con contraseña incorrecta se prueba en test_wrong_password_is_rejected)

    # una búsqueda por segundo es limitada
    await ana.client.search("uno")
    await ana.client.search("dos")
    await until(lambda: ana.errors)
    assert ana.errors[0] == HubError("rate_limit", "search")
    await asyncio.sleep(1.0)
    await ana.client.search("tres")  # 1 s después sigue siendo demasiado pronto
    await until(lambda: len(ana.errors) >= 2)
    assert ana.errors[1].reason == "rate_limit"


async def test_wrong_password_is_rejected(hub, nodes, tmp_path):
    await nodes(hub, "bob", [], pw="clave-buena")
    bad = await make_node(tmp_path, hub, "bob2", [], start=False)
    bad.client.username, bad.client._password, bad.client.register = "bob", "clave-incorrecta", False
    bad.client.start()
    with pytest.raises(LoginRejected) as e:
        await bad.client.wait_connected()
    assert e.value.reason == "bad_credentials"
    await asyncio.sleep(0.3)  # y no se queda reintentando
    assert bad.client._task.done() and not bad.client.connected.is_set()
    assert bad.status[-1] == HubStatus(False, reason="bad_credentials")
    await bad.client.stop()
    await bad.db.close()


async def test_nobody_answers_with_no_matches(hub, nodes):
    ana = await nodes(hub, "ana", ["x.mp3"])
    await nodes(hub, "bob", ["nada que ver.mp3"])
    await ana.client.search("zzzz")
    await asyncio.sleep(0.4)
    assert ana.results == [] and ana.errors == []


async def test_results_for_unknown_token_are_ignored(hub, nodes):
    from tgshare.common import protocol as P

    ana = await nodes(hub, "ana", ["x.mp3"])
    await ana.client._on_results(P.ResultsIn("nunca-lo-pedi", "bob", [], 0, 0))
    await ana.client._on_browse_data(P.BrowseDataIn("nunca-lo-pedi", "bob", pack_listing([])))
    assert ana.results == [] and ana.browses == []


async def test_browse_data_from_the_wrong_user_is_ignored(hub, nodes):
    from tgshare.common import protocol as P

    ana = await nodes(hub, "ana", ["x.mp3"])
    await nodes(hub, "bob", [])
    tok = await ana.client.browse("bob")
    await ana.client._on_browse_data(P.BrowseDataIn(tok, "mallory", pack_listing([])))
    assert ana.browses == []
    await ana.client._on_browse_data(P.BrowseDataIn(tok, "bob", "basura!!"))  # ilegible: error, no excepción
    assert ana.browses == [] and ana.errors[-1].reason == "bad_listing"


async def test_ignored_users_are_not_answered_nor_shown(make_hub, nodes):
    clock = FakeClock()
    hub = await make_hub(clock)
    ana = await nodes(hub, "ana", ["a.mp3"])
    await nodes(hub, "bob", ["tema.mp3"])
    cris = await nodes(hub, "cris", ["tema.mp3"])

    await ana.db.set_ignored("BOB")  # sin distinguir mayúsculas
    await ana.client.search("tema")
    await until(lambda: ana.results)
    await asyncio.sleep(0.2)
    assert [r.user for r in ana.results] == ["cris"]  # lo de bob se descarta al llegar

    ana.results.clear()
    clock.advance(2.1)  # para no chocar con el rate limit de búsquedas
    await ana.db.set_ignored("bob", False)
    await cris.db.set_ignored("ana")  # cris no contesta a ana
    await ana.client.search("tema")
    await until(lambda: ana.results)
    await asyncio.sleep(0.2)
    assert [r.user for r in ana.results] == ["bob"]


async def test_hub_receives_status_and_updates_on_changes(hub, nodes):
    bob = await nodes(hub, "bob", ["a.mp3", "b.mp3", "c.mp3"])
    await until(lambda: hub.sessions["bob"].files == 3)
    assert hub.sessions["bob"].folders == 2  # «Chat de bob» y «Audio»
    async with bob.db.transaction():
        await bob.db.add_files([make_file(-1001, 50, "audio", name="d.mp3")], "Chat de bob")
    bob.bus.emit(SharesChanged(-1001))
    await until(lambda: hub.sessions["bob"].files == 4, timeout=4)


async def test_reconnects_with_backoff_when_hub_restarts(tmp_path, nodes):
    hub = await start_hub(tmp_path)
    port = hub.port
    ana = await nodes(hub, "ana", ["a.mp3"])
    await hub.stop()
    await until(lambda: any(not s.connected for s in ana.status))
    assert not ana.client.connected.is_set()
    await asyncio.sleep(0.3)  # varios reintentos fallidos
    hub2 = await start_hub(tmp_path, port=port)
    try:
        await ana.client.wait_connected(timeout=5)
        flags = [s.connected for s in ana.status]
        assert flags[0] is True and False in flags and flags[-1] is True
        assert "ana" in hub2.sessions
    finally:
        await hub2.stop()


async def test_backoff_doubles_up_to_the_maximum(tmp_path, nodes, monkeypatch):
    sleeps = []
    real_sleep = asyncio.sleep

    async def fake_sleep(d, *a):
        sleeps.append(d)
        await real_sleep(0)

    def refused(*args, **kwargs):  # sin esperar el rechazo real (en Windows tarda ~2 s por intento)
        raise ConnectionRefusedError

    hub = await start_hub(tmp_path)
    ana = await nodes(hub, "ana", [], start=False, backoff=(1.0, 8.0))
    await hub.stop()
    monkeypatch.setattr("tgshare.client.net.hub_client.connect", refused)
    monkeypatch.setattr("tgshare.client.net.hub_client.asyncio.sleep", fake_sleep)
    ana.client.start()
    def backoffs():
        return [d for d in sleeps if d >= 1.0]  # el resto son las esperas de `until`

    await until(lambda: len(backoffs()) >= 6, timeout=10)
    assert backoffs()[:6] == [1.0, 2.0, 4.0, 8.0, 8.0, 8.0]


async def test_client_drops_a_silent_hub_and_reconnects(hub, nodes):
    ana = await nodes(hub, "ana", [], idle_timeout=0.3, ping_interval=100)
    await until(lambda: any(not s.connected for s in ana.status), timeout=3)  # 0.3 s sin oír nada
    await ana.client.wait_connected(timeout=5)  # y vuelve a entrar solo


async def test_client_answers_hub_ping_and_sends_its_own(make_hub, nodes):
    hub = await make_hub(ping_interval=0.1, idle_timeout=0.45)
    ana = await nodes(hub, "ana", [], ping_interval=0.1, idle_timeout=5)
    await asyncio.sleep(1.0)  # más del idle_timeout del hub: sigue conectada
    assert "ana" in hub.sessions and ana.client.connected.is_set()
    assert len([s for s in ana.status if not s.connected]) == 0


async def test_send_without_connection_fails(tmp_path, nodes):
    hub = await start_hub(tmp_path)
    ana = await nodes(hub, "ana", [], start=False)
    with pytest.raises(ConnectionError):
        await ana.client.search("x")
    await hub.stop()


async def test_handlers_for_other_modules(hub, nodes):
    from tgshare.common import protocol as P

    ana = await nodes(hub, "ana", [])
    bob = await nodes(hub, "bob", [])
    got = []
    bob.client.on_message(P.ConnectIn, got.append)
    await ana.client.send(P.Connect("bob"))
    await until(lambda: got)
    assert got[0].from_ == "ana"


# ───────────── listados ─────────────

def item(i, path=None):
    return {"id": i, "path": path or f"c/Audio/{i}.mp3", "size": i, "kind": "audio", "dur": None,
            "key": f"tg-d{i}"}


def test_pack_unpack_roundtrip():
    items = [item(i) for i in range(1000)]
    assert unpack_listing(pack_listing(items)) == items
    assert unpack_listing(pack_listing([])) == []


def test_pack_truncates_when_over_4mb():
    items = [item(i, "c/Audio/" + os.urandom(24).hex() + ".mp3") for i in range(120_000)]
    data = pack_listing(items)
    assert len(data) <= MAX_BROWSE_DATA
    back = unpack_listing(data)
    assert 0 < len(back) < len(items) and back == items[: len(back)]


@pytest.mark.parametrize("make", [
    lambda: "no es base64!!",
    lambda: __import__("base64").b64encode(b"no es zlib").decode(),
    lambda: pack_raw({"no": "una lista"}),
    lambda: pack_raw([{"id": 1}]),
    lambda: pack_raw(["texto"]),
    lambda: pack_raw([{**item(1), "kind": "otro"}]),
])
def test_unpack_rejects_garbage(make):
    with pytest.raises(ProtocolError):
        unpack_listing(make())


def pack_raw(obj):
    import base64
    import zlib

    return base64.b64encode(zlib.compress(json.dumps(obj).encode())).decode()


def test_unpack_rejects_zip_bomb(monkeypatch):
    monkeypatch.setattr("tgshare.client.net.hub_client.MAX_LISTING_BYTES", 1000)
    import base64
    import zlib

    bomb = base64.b64encode(zlib.compress(b"[" + b"0," * 50_000 + b"0]")).decode()
    with pytest.raises(ProtocolError):
        unpack_listing(bomb)


def test_fake_clock_is_usable():  # evita que ruff elimine la importación en tests futuros
    assert FakeClock(5)() == 5


async def test_browse_reports_when_the_listing_was_cut(hub, nodes):
    from tgshare.common import protocol as P

    ana = await nodes(hub, "ana", ["x.mp3"])
    await nodes(hub, "bob", [])
    tok = await ana.client.browse("bob")
    await ana.client._on_browse_data(P.BrowseDataIn(tok, "bob", pack_listing([]), 150_000))
    assert ana.browses[-1].total == 150_000 and ana.browses[-1].items == []  # la interfaz avisa del recorte


async def test_browse_total_travels_through_the_hub(hub, nodes):
    ana = await nodes(hub, "ana", ["x.mp3"])
    await nodes(hub, "bob", ["a.mp3", "b.mp3"])
    await ana.client.browse("bob")
    for _ in range(50):
        if ana.browses:
            break
        await asyncio.sleep(0.05)
    assert ana.browses[0].total == 2 == len(ana.browses[0].items)


def test_big_listings_are_split_into_parts(monkeypatch):
    from tgshare.client.net.hub_client import pack_listing_parts
    from tgshare.common import protocol as P

    monkeypatch.setattr(P, "MAX_BROWSE_DATA", 6_000)
    items = [{"id": i, "path": f"Carpeta {i % 7}/tema número {i}.mp3", "size": 1000 + i, "kind": "audio",
              "dur": 60, "key": f"tg-d{i}"} for i in range(400)]
    parts, sent = pack_listing_parts(items)
    assert 1 < len(parts) <= P.MAX_BROWSE_PARTS and sent == 400
    assert all(len(p) <= 6_000 for p in parts)
    assert [it for p in parts for it in unpack_listing(p)] == items
    assert pack_listing_parts([]) == (pack_listing_parts([])[0], 0) and len(pack_listing_parts([])[0]) == 1


async def test_listing_in_parts_goes_through_the_hub_and_is_reassembled(hub, nodes, monkeypatch):
    from tgshare.common import protocol as P

    monkeypatch.setattr(P, "MAX_BROWSE_DATA", 6_000)
    ana = await nodes(hub, "ana", ["x.mp3"])
    await nodes(hub, "bob", [f"tema número {i}.mp3" for i in range(300)])
    await ana.client.browse("bob")
    for _ in range(100):
        if ana.browses:
            break
        await asyncio.sleep(0.05)
    assert len(ana.browses) == 1
    assert len(ana.browses[0].items) == 300 == ana.browses[0].total  # llegó entero, en varias partes


async def test_hub_only_accepts_browse_parts_in_order(hub, raws):
    from tgshare.common import protocol as P

    ana, bob = await raws(hub, "ana"), await raws(hub, "bob")
    await ana.send(P.Browse("b9", "bob").to_dict())
    await bob.recv("browse_in")
    # empieza por la parte 1: no vale
    await bob.send(P.BrowseData("b9", "ana", pack_listing([]), 0, 1, 3).to_dict())
    assert (await bob.recv("error"))["reason"] == "bad_token"
    for k in range(3):
        await bob.send(P.BrowseData("b9", "ana", pack_listing([]), 0, k, 3).to_dict())
        got = await ana.recv("browse_data_in")
        assert (got["part"], got["parts"]) == (k, 3)
    # ya terminó: el token está gastado
    await bob.send(P.BrowseData("b9", "ana", pack_listing([]), 0, 0, 3).to_dict())
    assert (await bob.recv("error"))["reason"] == "bad_token"
