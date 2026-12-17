"""Canal cifrado entre peers (PLAN.md Fase 10)."""
from __future__ import annotations

import asyncio
import struct

import pytest
from test_core import make_app

from tgshare.client.events import SearchResults, TransferUpdate
from tgshare.client.net.connector import Connector
from tgshare.client.net.peer_listener import PeerListener
from tgshare.client.telegram.fake_source import fake_content
from tgshare.common import protocol as P
from tgshare.common.framing import recv, send
from tgshare.common.secure import (
    MAGIC,
    MAX_PLAIN,
    SecureError,
    SecureReader,
    SecureWriter,
    _keys,
    _pub,
    accept_channel,
    open_channel,
    tok_id,
)

TOK = "0123456789abcdef0123456789abcdef"


async def _find(tid):
    return TOK if tid == tok_id(TOK) else None


@pytest.fixture
async def link():
    """Un par de canales cifrados (abridor, aceptador) sobre TCP local."""
    fut = asyncio.get_running_loop().create_future()

    async def on_conn(r, w):
        fut.set_result(await accept_channel(r, w, _find))

    server = await asyncio.start_server(on_conn, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    r, w = await asyncio.open_connection("127.0.0.1", port)
    opener = await open_channel(r, w, TOK)
    sr, sw, tok = await asyncio.wait_for(fut, 3)
    assert tok == TOK
    yield opener, (sr, sw)
    w.close()
    sw.close()
    server.close()


async def test_roundtrip_both_directions_and_big_payload(link):
    (cr, cw), (sr, sw) = link
    data = bytes(range(256)) * 4000  # ~1 MB: varios registros
    cw.write(data)
    await cw.drain()
    assert await sr.readexactly(len(data)) == data
    sw.write(b"respuesta")
    await sw.drain()
    assert await cr.readexactly(9) == b"respuesta"


async def test_framing_works_over_the_secure_stream(link):
    (cr, cw), (sr, sw) = link
    await send(cw, P.Xfer(7, 0).to_dict())
    assert await recv(sr) == {"t": "xfer", "id": 7, "offset": 0}


async def test_read_semantics_and_clean_eof(link):
    (cr, cw), (sr, sw) = link
    cw.write(b"abcdef")
    await cw.drain()
    assert await sr.read(2) == b"ab"
    assert await sr.read(100) == b"cdef"
    cw.close()
    assert await asyncio.wait_for(sr.read(10), 2) == b""  # cierre limpio entre registros
    with pytest.raises(asyncio.IncompleteReadError):
        await sr.readexactly(1)


async def test_the_wire_never_carries_the_plaintext():
    wire = bytearray()
    done = asyncio.Event()

    async def tap(r, w):  # el "atacante en la red": un proxy que lo registra todo
        ur, uw = await asyncio.open_connection("127.0.0.1", up_port)

        async def pipe(src, dst):
            while d := await src.read(4096):
                wire.extend(d)
                dst.write(d)
                await dst.drain()
            dst.close()

        await asyncio.gather(pipe(r, uw), pipe(ur, w), return_exceptions=True)

    async def on_conn(r, w):
        sr, sw, _ = await accept_channel(r, w, _find)
        got.append(await sr.readexactly(len(secret)))
        done.set()

    got: list[bytes] = []
    secret = b"CONTENIDO-MUY-SECRETO-" * 50
    up = await asyncio.start_server(on_conn, "127.0.0.1", 0)
    up_port = up.sockets[0].getsockname()[1]
    proxy = await asyncio.start_server(tap, "127.0.0.1", 0)
    r, w = await asyncio.open_connection("127.0.0.1", proxy.sockets[0].getsockname()[1])
    cr, cw = await open_channel(r, w, TOK)
    cw.write(secret)
    await cw.drain()
    await asyncio.wait_for(done.wait(), 3)
    assert got == [secret]
    assert len(wire) > len(secret) and b"SECRETO" not in bytes(wire)
    w.close()
    up.close()
    proxy.close()


async def test_tampering_is_detected(link):
    (cr, cw), (sr, sw) = link
    raw = cw._w
    ct = cw._aead.encrypt(b"\0\0\0\0" + (0).to_bytes(8, "big"), b"hola", None)
    bad = bytearray(ct)
    bad[0] ^= 1  # un bit cambiado en tránsito
    raw.write(struct.pack(">H", len(bad)) + bytes(bad))
    await raw.drain()
    with pytest.raises(SecureError):
        await sr.readexactly(4)


async def test_replayed_or_reordered_records_are_rejected(link):
    (cr, cw), (sr, sw) = link
    sent: list[bytes] = []
    real = cw._w.write
    cw._w.write = lambda b: (sent.append(bytes(b)), real(b))[1]
    cw.write(b"uno")
    cw.write(b"dos")
    cw._w.write = real
    await cw.drain()
    await sr.readexactly(6)  # llegan en orden: bien
    cw._w.write(sent[0])  # repetición del primer registro
    await cw.drain()
    with pytest.raises(SecureError):
        await sr.readexactly(1)


async def test_a_wrong_token_gets_nothing_and_does_not_consume_the_real_one():
    """Quien conoce el `tokid` pero no el token no llega a las mismas claves: su hello no se puede leer."""
    got = []

    async def on_peer(r, w, user):
        got.append(user)
        await send(w, {"t": "queued", "pos": 1})

    ls = PeerListener(on_peer, expect_wait=0.3)
    await ls.start("127.0.0.1", 0)
    ls.expect_inbound(TOK, "bob")
    try:
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

        r, w = await asyncio.open_connection("127.0.0.1", ls.port)
        priv = X25519PrivateKey.generate()
        w.write(MAGIC + tok_id(TOK) + _pub(priv))  # tokid ajeno, pero…
        await w.drain()
        theirs = await asyncio.wait_for(r.readexactly(32), 2)
        k_oa, _ = _keys(priv, theirs, "token-inventado", _pub(priv), theirs)  # …sin conocer el token
        fake = SecureWriter(w, k_oa)
        await send(fake, P.Hello(1, "bob", TOK).to_dict())
        assert await asyncio.wait_for(r.read(), 3) == b""  # cortado, sin respuesta
        assert got == []
        w.close()
        # el token verdadero sigue valiendo
        r2, w2 = await asyncio.open_connection("127.0.0.1", ls.port)
        sr, sw = await open_channel(r2, w2, TOK)
        await send(sw, P.Hello(1, "bob", TOK).to_dict())
        assert await recv(sr) == {"t": "queued", "pos": 1}
        w2.close()
    finally:
        await ls.stop()


async def test_plaintext_clients_and_garbage_are_cut_immediately():
    async def on_conn(r, w):
        try:
            await accept_channel(r, w, _find)
        except SecureError:
            w.close()

    server = await asyncio.start_server(on_conn, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    r, w = await asyncio.open_connection("127.0.0.1", port)
    await send(w, P.Hello(1, "bob", TOK).to_dict())  # cliente antiguo, sin cifrado
    assert await asyncio.wait_for(r.read(), 2) == b""
    w.close()
    server.close()


async def test_low_order_public_key_is_refused():
    async def on_conn(r, w):
        with pytest.raises(SecureError):
            await accept_channel(r, w, _find)
        w.close()

    server = await asyncio.start_server(on_conn, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(MAGIC + tok_id(TOK) + b"\x00" * 32)  # punto nulo: clave compartida predecible
    await w.drain()
    assert await asyncio.wait_for(r.read(), 2) == b""
    w.close()
    server.close()


def test_record_size_limit():
    assert MAX_PLAIN + 16 < 65536  # cabe en el uint16 de longitud
    assert SecureReader and SecureWriter


# ───────────── de extremo a extremo: ninguna transferencia viaja en claro ─────────────

@pytest.mark.parametrize("modes", [("direct",), ("reverse",), ("relay",)])
async def test_file_transfer_is_encrypted_in_every_connection_mode(tmp_path, hub, monkeypatch, modes):
    wire: list[bytes] = []
    real_write = asyncio.StreamWriter.write

    def spy(self, data):
        wire.append(bytes(data))
        return real_write(self, data)

    monkeypatch.setattr(asyncio.StreamWriter, "write", spy)
    orig = Connector.connect

    async def only(self, user, _modes=None):  # restringe los modos para probar cada camino por separado
        return await orig(self, user, modes)

    monkeypatch.setattr(Connector, "connect", only)
    a = make_app(tmp_path, "a", files=[("tema.mp3", 200_000)])
    b = make_app(tmp_path, "b")
    a.cfg.hub_url = b.cfg.hub_url = f"ws://127.0.0.1:{hub.port}"
    await a.start()
    await b.start()
    try:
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
        b.connector.direct_timeout = 0.3
        seen: set[str] = set()
        b.bus.subscribe(TransferUpdate, lambda u: u.mode and seen.add(u.mode))
        did = await b.download("alicia", got[0].items[0])
        assert await b.downloads.wait(did, 15) == "done"
        assert seen == {modes[0]}  # de verdad se usó ese camino
    finally:
        await a.stop()
        await b.stop()
    blob = b"".join(wire)
    content = fake_content(1, 200_000)
    assert len(blob) > 200_000  # el archivo sí pasó por la red…
    for off in (0, 50_000, 150_000):
        assert content[off:off + 64] not in blob  # …pero cifrado
