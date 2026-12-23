"""Tarea 11.4: mapping y SlskNet con un cliente de aioslsk falso (sin red)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import pytest
from aioslsk import events as E
from aioslsk.events import EventBus as SlskBus
from aioslsk.exceptions import AuthenticationError
from aioslsk.protocol.primitives import Attribute, DirectoryData, FileData
from aioslsk.transfer.model import Transfer, TransferDirection
from aioslsk.transfer.state import TransferState

from tgshare.client.config import Config, Paths, load_config
from tgshare.client.db import Database
from tgshare.client.events import (
    BrowseResult,
    EventBus,
    PmReceived,
    RoomListEvent,
    RoomMessage,
    RoomPresenceEvent,
    RoomUsersEvent,
    SearchResults,
    SlskStatus,
    TransferUpdate,
)
from tgshare.client.shares.tree import ShareTree
from tgshare.client.slsk import mapping
from tgshare.client.slsk.net import SLSK_ID_BASE, LoginRejected, SlskNet, TgSoulSeekClient


def fd(name, size=1000, dur=None):
    return FileData(1, name, size, name.rsplit(".", 1)[-1],
                    [Attribute(1, dur)] if dur is not None else [])


# ───────────── mapping ─────────────
def test_result_items():
    items = mapping.result_items([fd("@@abc\\Música\\Rock\\tema.MP3", 4_000_000, 215), fd("@@abc\\x\\n.txt")])
    assert items[0] == {
        "net": "slsk", "id": "@@abc\\Música\\Rock\\tema.MP3", "path": "abc/Música/Rock/tema.MP3",
        "size": 4_000_000, "kind": "audio", "dur": 215, "kbps": None, "key": ""}
    assert items[1]["kind"] == "document" and items[1]["dur"] is None


def test_listing_items_join_directory_and_name():
    items = mapping.listing_items(
        [DirectoryData("@@abc\\Fotos", [fd("a.jpg", 5)]), DirectoryData("", [fd("b.mkv")])])
    assert [(i["id"], i["path"], i["kind"]) for i in items] == [
        ("@@abc\\Fotos\\a.jpg", "abc/Fotos/a.jpg", "photo"), ("b.mkv", "b.mkv", "video")]


def test_state_mapping_covers_every_state():
    S = TransferState.State
    got = {s: mapping.map_state(s) for s in S}
    assert got[S.QUEUED] == "queued" and got[S.INITIALIZING] == "connecting"
    assert got[S.DOWNLOADING] == got[S.UPLOADING] == "transferring"
    assert got[S.COMPLETE] == "done" and got[S.FAILED] == got[S.INCOMPLETE] == "failed"
    assert got[S.ABORTED] == "cancelled" and got[S.PAUSED] == "paused"
    assert mapping.map_state(S.QUEUED, remotely_queued=True) == "queued_remote"


# ───────────── SlskNet con cliente falso ─────────────
class FakeClient:
    def __init__(self, settings, fail=None):
        self.settings = settings
        self.events = SlskBus()
        self.session = None
        self.fail = fail
        self.started = self.stopped = False
        self.searches = MagicMock(search=AsyncMock(return_value=NS(ticket=77)))
        self.transfers = MagicMock(
            download=AsyncMock(), pause=AsyncMock(), queue=AsyncMock(), abort=AsyncMock())
        self.execute = AsyncMock()

    async def start(self):
        self.started = True

    async def login(self):
        if self.fail:
            raise AuthenticationError(self.fail, "nope")
        self.session = NS(user=NS(name="ana_slsk"))
        await self.events.emit(E.SessionInitializedEvent(session=self.session, raw_message=None))

    async def stop(self):
        self.stopped = True


@pytest.fixture
async def env(tmp_path):
    db = await Database.open(tmp_path / "t.db")
    bus = EventBus()
    seen: list = []
    for cls in (SlskStatus, SearchResults, BrowseResult, TransferUpdate, PmReceived, RoomMessage,
                RoomUsersEvent, RoomPresenceEvent, RoomListEvent):
        bus.subscribe(cls, seen.append)
    clients: list[FakeClient] = []

    def factory(settings, _net):
        clients.append(FakeClient(settings, fail=getattr(factory, "fail", None)))
        return clients[-1]

    cfg = Config(upnp=False, max_uploads=3, slsk_server="example.org:2999")
    paths = Paths(tmp_path / "d")
    net = SlskNet(paths, cfg, db, ShareTree(db, bus), bus, MagicMock(), MagicMock(), client_factory=factory)
    yield net, seen, clients, factory, cfg, paths
    await db.close()


def of(seen, cls):
    return [e for e in seen if isinstance(e, cls)]


async def test_start_builds_settings_and_saves_port(env):
    net, seen, clients, _f, cfg, paths = env
    await net.start("ana_slsk", "pw")
    s = clients[0].settings
    assert (s.network.server.hostname, s.network.server.port) == ("example.org", 2999)
    assert s.network.server.reconnect.auto and not s.network.peer.obfuscate and not s.network.upnp.enabled
    assert s.transfers.limits.upload_slots == 3 and s.shares.download == str(paths.download_dir(cfg))
    assert cfg.slsk_port and s.network.listening.port == cfg.slsk_port
    assert load_config(paths).slsk_port == cfg.slsk_port  # se guardó
    assert of(seen, SlskStatus)[-1] == SlskStatus(True, "ana_slsk")
    assert "pw" not in repr(of(seen, SlskStatus))


async def test_login_rejected_stops_client(env):
    net, seen, clients, factory, *_ = env
    factory.fail = "INVALIDPASS"
    with pytest.raises(LoginRejected) as ei:
        await net.start("ana", "mal")
    assert ei.value.reason == "INVALIDPASS" and clients[0].stopped and not net.connected
    assert of(seen, SlskStatus)[-1].reason == "login_err"


async def test_search_results_bridge(env):
    net, seen, clients, *_ = env
    await net.start("ana", "pw")
    assert await net.search("tema") == "slsk:77"
    req = NS(ticket=77)
    res = NS(username="bob", has_free_slots=True, queue_size=4, shared_items=[fd("@@x\\a.flac", 9, 60)],
             locked_results=[fd("@@x\\secreto.flac")])
    await clients[0].events.emit(E.SearchResultEvent(query=req, result=res))
    [r] = of(seen, SearchResults)
    assert (r.tok, r.user, r.slots, r.queue, r.net) == ("slsk:77", "bob", 1, 4, "slsk")
    assert [i["id"] for i in r.items] == ["@@x\\a.flac"]  # el bloqueado no aparece
    res.shared_items = []
    await clients[0].events.emit(E.SearchResultEvent(query=req, result=res))
    assert len(of(seen, SearchResults)) == 1  # sin resultados visibles no se emite nada


async def test_browse_bridge(env):
    net, seen, clients, *_ = env
    await net.start("ana", "pw")
    assert await net.browse("bob") == "slsk:b:bob"
    cmd = clients[0].execute.await_args.args[0]
    assert type(cmd).__name__ == "PeerGetSharesCommand" and cmd.username == "bob"
    await clients[0].events.emit(E.UserSharesReplyEvent(
        user=NS(name="bob"), directories=[DirectoryData("@@x\\D", [fd("f.mp3", 3)])], locked_directories=[],
        raw_message=None))
    [b] = of(seen, BrowseResult)
    assert (b.tok, b.user, b.net, b.total) == ("slsk:b:bob", "bob", "slsk", 1)
    assert b.items[0]["id"] == "@@x\\D\\f.mp3"


async def test_transfer_ids_updates_and_actions(env):
    net, seen, clients, *_ = env
    await net.start("ana", "pw")
    t = Transfer("bob", "@@x\\D\\f.mp3", TransferDirection.DOWNLOAD)
    t.filesize = 100
    clients[0].transfers.download.return_value = t
    did = await net.download("bob", {"id": "@@x\\D\\f.mp3"})
    assert did == SLSK_ID_BASE + 1
    await net.download("bob", {"id": "@@x\\D\\f.mp3"})
    assert await net.download("bob", {"id": "@@x\\D\\f.mp3"}) == did  # misma transferencia, mismo id

    up = Transfer("carl", "@@y\\g.mp3", TransferDirection.UPLOAD)
    await clients[0].events.emit(E.TransferAddedEvent(transfer=up))
    snap = lambda state, n, sp: NS(state=state, bytes_transfered=n, speed=sp)  # noqa: E731
    t.bytes_transfered = 40
    await clients[0].events.emit(E.TransferProgressEvent(updates=[
        (t, snap(TransferState.QUEUED, 0, 0), snap(TransferState.DOWNLOADING, 40, 1234.0))]))
    upd = of(seen, TransferUpdate)
    last = [u for u in upd if u.id == did][-1]
    assert (last.direction, last.peer, last.name, last.size, last.done, last.state, last.speed, last.net) == (
        "down", "bob", "f.mp3", 100, 40, "transferring", 1234.0, "slsk")
    mine = [u for u in upd if u.peer == "carl"][0]
    assert mine.direction == "up" and mine.id != did and mine.id > SLSK_ID_BASE

    await net.pause(did)
    clients[0].transfers.pause.assert_awaited_with(t)
    await net.resume(did)
    clients[0].transfers.queue.assert_awaited_with(t)
    await net.cancel(did)
    clients[0].transfers.abort.assert_awaited_with(t)
    with pytest.raises(KeyError):
        await net.pause(SLSK_ID_BASE + 999)


async def test_chat_bridge_and_commands(env):
    net, seen, clients, *_ = env
    await net.start("ana", "pw")
    ev = clients[0].events
    bob, room = NS(name="bob"), NS(name="Rock", users=[NS(name="bob"), NS(name="ana")], user_count=2)
    await ev.emit(E.PrivateMessageEvent(message=NS(user=bob, message="hola"), raw_message=None))
    await ev.emit(E.RoomMessageEvent(message=NS(room=room, user=bob, message="eh"), raw_message=None))
    await ev.emit(E.RoomJoinedEvent(room=room, raw_message=None))
    await ev.emit(E.RoomJoinedEvent(room=room, user=NS(name="zed"), raw_message=None))
    await ev.emit(E.RoomLeftEvent(room=room, user=NS(name="zed"), raw_message=None))
    await ev.emit(E.RoomListEvent(rooms=[room], raw_message=None))
    assert of(seen, PmReceived) == [PmReceived("bob", "hola", net="slsk")]
    assert of(seen, RoomMessage) == [RoomMessage("Rock", "bob", "eh", net="slsk")]
    assert of(seen, RoomUsersEvent) == [RoomUsersEvent("Rock", ["bob", "ana"], net="slsk")]
    assert [(p.user, p.joined) for p in of(seen, RoomPresenceEvent)] == [("zed", True), ("zed", False)]
    assert of(seen, RoomListEvent) == [RoomListEvent([{"name": "Rock", "users": 2}], net="slsk")]

    names = []
    for coro in (net.send_pm("bob", "x"), net.join_room("Rock"), net.say("Rock", "y"), net.leave_room("Rock"),
                 net.list_rooms()):
        await coro
        names.append(type(clients[0].execute.await_args.args[0]).__name__)
    assert names == ["PrivateMessageCommand", "JoinRoomCommand", "RoomMessageCommand", "LeaveRoomCommand",
                     "GetRoomListCommand"]


async def test_stop_closes_client_and_reports(env):
    net, seen, clients, *_ = env
    await net.start("ana", "pw")
    await net.stop()
    assert clients[0].stopped and of(seen, SlskStatus)[-1] == SlskStatus(False, None, "desconectado")


async def test_stop_waits_for_the_polling_task(env):
    net, *_ = env
    await net.start("ana", "pw")
    task = net._queue_task
    assert task is not None and not task.done()
    await net.stop()
    assert task.done() and net._queue_task is None


async def test_default_factory_wires_our_managers(env, tmp_path):
    from tgshare.client.slsk.shares import DbSharesManager
    from tgshare.client.slsk.transfers import TgTransferManager

    net, *_ = env
    net._factory = net._default_factory
    c = net._factory(net.build_settings("ana", "pw"), net)
    assert isinstance(c, TgSoulSeekClient)
    assert isinstance(c.shares, DbSharesManager) and isinstance(c.transfers, TgTransferManager)
    await asyncio.sleep(0)


async def test_download_path_is_confined_and_sanitized(env):
    from tgshare.client.slsk.shares import DbSharesManager

    net, *_ = env
    c = net._default_factory(net.build_settings("ana", "pw"), net)
    mgr: DbSharesManager = c.shares
    base = mgr.get_download_directory()
    for hostile in ("@@x\\..\\..\\evil.exe", "C:\\Windows\\..\\CON", "@@x\\a:b*?.mp3"):
        d, f = mgr.calculate_download_path(hostile)
        assert d == base and not set(':*?\\/"<>|') & set(f) and f not in ("", ".", "..")


async def test_download_goes_into_source_folder(env):
    import os

    net, *_ = env
    c = net._default_factory(net.build_settings("ana", "pw"), net)
    mgr = c.shares
    base = mgr.get_download_directory()
    d, f = mgr.calculate_download_path("@@Comunidad\\Audio\\Libro: uno?\\Cap 1.mp3")
    assert d == os.path.join(base, "Libro uno") and f == "Cap 1.mp3"
    # sin carpeta utilizable (raíz compartida, unidad, ..) → directamente en la carpeta de descargas
    for p in ("@@Comunidad\\x.mp3", "C:\\x.mp3", "x.mp3", "@@a\\..\\x.mp3"):
        assert mgr.calculate_download_path(p)[0] == base


async def test_queue_place_is_polled_for_remotely_queued_downloads(env):
    net, seen, clients, *_ = env
    await net.start("ana", "pw")
    t = Transfer("bob", "@@x\\D\\f.mp3", TransferDirection.DOWNLOAD)
    t.filesize = 100
    clients[0].transfers.download.return_value = t
    did = await net.download("bob", {"id": "@@x\\D\\f.mp3"})
    t.state.VALUE = TransferState.QUEUED
    t.remotely_queued = True

    async def place(tr):
        tr.place_in_queue = 7
        return 7
    clients[0].transfers.request_place_in_queue = AsyncMock(side_effect=place)
    await net.refresh_queue_places()
    last = [u for u in of(seen, TransferUpdate) if u.id == did][-1]
    assert last.state == "queued_remote" and last.pos == 7


async def test_network_skips_finished_expected_responses():
    import asyncio

    from tgshare.client.slsk.net import TgNetwork

    net = TgNetwork.__new__(TgNetwork)
    net._MESSAGE_MAP = {}
    net._event_bus = NS(emit=AsyncMock())
    loop = asyncio.get_running_loop()
    dead, alive = loop.create_future(), loop.create_future()
    dead.cancel()  # waiter vencido por timeout
    mk = lambda f: NS(done=f.done, matches=lambda *_: True, set_result=f.set_result)  # noqa: E731
    net._expected_response_futures = [mk(dead), mk(alive)]
    await net.on_message_received("msg", "conn")
    assert alive.result() == ("conn", "msg")


async def test_stalled_download_is_cut_and_becomes_incomplete(env):
    net, seen, clients, *_ = env
    await net.start("ana", "pw")
    t = Transfer("athena74", "m\\f.mp3", TransferDirection.DOWNLOAD)
    t.filesize, t.bytes_transfered = 100, 40
    t.state.VALUE = TransferState.DOWNLOADING
    t.state.incomplete = AsyncMock()
    clients[0].transfers.get_downloading = lambda: [t]
    await net.sweep_stalled_downloads(now=1000.0)
    await net.sweep_stalled_downloads(now=1100.0)        # 100 s sin datos: aún no
    t.state.incomplete.assert_not_awaited()
    t.bytes_transfered = 50                               # llegan datos: se reinicia la cuenta
    await net.sweep_stalled_downloads(now=1200.0)
    await net.sweep_stalled_downloads(now=1340.0)        # 140 s desde el último avance
    t.state.incomplete.assert_not_awaited()
    await net.sweep_stalled_downloads(now=1360.0)        # ≥150 s sin un byte
    t.state.incomplete.assert_awaited_once()


async def test_peer_address_wait_has_a_limit(monkeypatch):
    """Si el servidor no contesta, la espera acaba: antes la tarea y sus resultados quedaban para siempre."""
    from aioslsk.exceptions import PeerConnectionError
    from aioslsk.settings import Settings

    from tgshare.client.slsk import net as net_mod

    monkeypatch.setattr(net_mod, "PEER_ADDRESS_TIMEOUT", 0.02)
    net = net_mod.TgNetwork(Settings(credentials={"username": "u", "password": "p"}), SlskBus())
    net.server_connection.send_message = AsyncMock()
    with pytest.raises(PeerConnectionError):
        await net._get_peer_address("mudo")
    assert net._expected_response_futures == []
