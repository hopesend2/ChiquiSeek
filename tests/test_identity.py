"""Identidad por usuario fijada en el primer contacto (PLAN.md 10.4)."""
from __future__ import annotations

import asyncio
import base64
import os
import stat

import pytest
from test_core import make_app

from tgshare.client.db import Database
from tgshare.client.events import EventBus, KeyChanged, SearchResults
from tgshare.client.identity import Identity, fingerprint
from tgshare.client.net.peer_auth import ACCEPTOR, OPENER, IdentityError, PeerAuth
from tgshare.client.net.peer_listener import PeerListener
from tgshare.common import protocol as P
from tgshare.common.framing import recv, send
from tgshare.common.secure import open_channel


def test_identity_is_created_once_and_kept(tmp_path):
    path = tmp_path / "d" / "identity.key"
    a = Identity.load_or_create(path)
    b = Identity.load_or_create(path)
    assert a.pub == b.pub and len(a.pub) == 32
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    fp = a.fingerprint
    assert fp == fingerprint(a.pub) and len(fp.split()) == 5 and all(len(g) == 4 for g in fp.split())
    assert Identity.load_or_create(tmp_path / "otra.key").pub != a.pub


@pytest.fixture
async def auths(tmp_path):
    db = await Database.open(tmp_path / "t.db")
    bus = EventBus()
    seen: list[KeyChanged] = []
    bus.subscribe(KeyChanged, seen.append)
    me = PeerAuth(Identity.load_or_create(tmp_path / "me.key"), db, bus)
    me.me = "yo"
    other = PeerAuth(Identity.load_or_create(tmp_path / "otro.key"), db, EventBus())
    other.me = "ana"
    yield me, other, db, seen
    await db.close()


async def test_first_contact_pins_and_next_ones_match(auths):
    me, ana, db, _ = auths
    binding = b"b" * 32
    idb, sig = ana.sign(ACCEPTOR, binding)
    await me.verify("ana", ACCEPTOR, binding, idb, sig)
    assert await db.get_peer_key("ANA") == idb  # sin distinguir mayúsculas
    await me.verify("Ana", ACCEPTOR, binding, idb, sig)  # misma clave: bien


async def test_a_different_key_for_a_known_user_is_refused_and_reported(auths, tmp_path):
    me, ana, db, seen = auths
    binding = b"b" * 32
    await me.verify("ana", ACCEPTOR, binding, *ana.sign(ACCEPTOR, binding))
    impostor = PeerAuth(Identity.load_or_create(tmp_path / "imp.key"), db, EventBus())
    impostor.me = "ana"
    with pytest.raises(IdentityError) as e:
        await me.verify("ana", ACCEPTOR, binding, *impostor.sign(ACCEPTOR, binding))
    assert e.value.reason == "changed"
    assert len(seen) == 1 and seen[0].user == "ana" and seen[0].old_fp != seen[0].new_fp
    assert await db.get_peer_key("ana") == ana.identity.pub_b64  # la fijada no se pisa


async def test_signatures_are_bound_to_channel_role_and_user(auths):
    me, ana, _, _ = auths
    binding = b"c" * 32
    idb, sig = ana.sign(ACCEPTOR, binding)
    for args in ((ACCEPTOR, b"d" * 32, "ana"),  # otro canal (repetición)
                 (OPENER, binding, "ana"),  # otro papel
                 (ACCEPTOR, binding, "beto")):  # otro usuario
        with pytest.raises(IdentityError) as e:
            await me.verify(args[2], args[0], args[1], idb, sig)
        assert e.value.reason == "bad_sig"


GOOD_LEN_KEY = base64.b64encode(b"x" * 32).decode()


@pytest.mark.parametrize("idb,sig", [("", ""), ("%%%", "%%%"), (GOOD_LEN_KEY, "AAAA")])
async def test_missing_or_garbage_identity_is_refused(auths, idb, sig):
    me, _, db, _ = auths
    with pytest.raises(IdentityError):
        await me.verify("ana", OPENER, b"b" * 32, idb, sig)
    assert await db.get_peer_key("ana") is None  # nada se fija si no hay firma válida


async def test_listener_refuses_a_peer_that_has_the_token_but_not_the_key(auths, tmp_path):
    """El hub conoce el token: aun así no puede entrar como `ana` si ya conocemos su clave."""
    me, ana, db, _ = auths
    got = []

    async def on_peer(r, w, user):
        got.append(user)

    ls = PeerListener(on_peer, expect_wait=0.3, auth=me)
    await ls.start("127.0.0.1", 0)
    try:
        # contacto legítimo previo: fijamos la clave de ana
        ls.expect_inbound("tokA", "ana")
        r, w = await asyncio.open_connection("127.0.0.1", ls.port)
        sr, sw = await open_channel(r, w, "tokA")
        await send(sw, P.Hello(1, "ana", "tokA", *ana.sign(OPENER, sr.binding)).to_dict())
        msg = P.parse_peer(await asyncio.wait_for(recv(sr), 3))
        assert isinstance(msg, P.Auth)  # el aceptador también se identifica
        await me.verify("yo", ACCEPTOR, sr.binding, msg.id, msg.sig)
        await asyncio.sleep(0.1)
        assert got == ["ana"]
        w.close()
        # el hub (o quien tenga el token) intenta pasar por ana con otra clave
        mallory = PeerAuth(Identity.load_or_create(tmp_path / "m.key"), db, EventBus())
        mallory.me = "ana"
        ls.expect_inbound("tokB", "ana")
        r, w = await asyncio.open_connection("127.0.0.1", ls.port)
        sr, sw = await open_channel(r, w, "tokB")
        await send(sw, P.Hello(1, "ana", "tokB", *mallory.sign(OPENER, sr.binding)).to_dict())
        assert await asyncio.wait_for(sr.read(), 3) == b""  # cortado sin respuesta
        assert got == ["ana"]
        assert ls.has_inbound("tokB")  # y el token no se gasta
        w.close()
    finally:
        await ls.stop()


# ───────────── de extremo a extremo, con el hub ─────────────

async def _setup(tmp_path, hub):
    a = make_app(tmp_path, "a", files=[("tema.mp3", 50_000)])
    b = make_app(tmp_path, "b")
    a.cfg.hub_url = b.cfg.hub_url = f"ws://127.0.0.1:{hub.port}"
    await a.start()
    await b.start()
    await a.connect_hub("alicia", "clave-alicia-1", register=True)
    await b.connect_hub("bruno", "clave-bruno-11", register=True)
    await a.list_chats()
    await a.apply_selection({-1001: (True, None, None)})
    for _ in range(100):
        if (await a.status())["files"] == 1:
            break
        await asyncio.sleep(0.05)
    got: list[SearchResults] = []
    b.bus.subscribe(SearchResults, got.append)
    await b.search("tema")
    for _ in range(100):
        if got:
            break
        await asyncio.sleep(0.05)
    return a, b, got[0].items[0]


async def test_end_to_end_tofu_then_key_change_blocks_until_forgotten(tmp_path, hub):
    a, b, item = await _setup(tmp_path, hub)
    changed: list[KeyChanged] = []
    b.bus.subscribe(KeyChanged, changed.append)
    try:
        d1 = await b.download("alicia", item)
        assert await b.downloads.wait(d1, 10) == "done"
        known = dict(await b.known_fingerprints())
        assert known == {"alicia": a.my_fingerprint()}  # bruno fijó la clave de alicia al conocerla
        assert dict(await a.known_fingerprints()) == {"bruno": b.my_fingerprint()}  # y ella la de él

        # alguien se hace pasar por alicia: su clave ya no coincide con la fijada
        await b.db.forget_peer_key("alicia")
        await b.db.pin_peer_key("alicia", base64.b64encode(b"\x01" * 32).decode())
        d2 = await b.download("alicia", item)
        assert await b.downloads.wait(d2, 10) == "failed"
        row = await b.db.get_download(d2)
        assert "clave" in row["error"] and changed and changed[0].user == "alicia"

        # el usuario decide fiarse de la nueva (p. ej. porque alicia reinstaló) y vuelve a funcionar
        await b.forget_peer_key("alicia")
        d3 = await b.download("alicia", item)
        assert await b.downloads.wait(d3, 10) == "done"
    finally:
        await a.stop()
        await b.stop()
