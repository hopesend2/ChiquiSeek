"""5.1: listener, verificación del hello y los tres modos de conexión (directa, inversa, relay)."""
import asyncio

import pytest
from hubutil import FakeClock
from nodeutil import closed_port

from tgshare.client.net.connector import ConnectFailed, PeerOffline
from tgshare.client.net.peer_listener import PeerListener
from tgshare.client.telegram.fake_source import fake_content
from tgshare.common import protocol as P
from tgshare.common.framing import recv, send
from tgshare.common.secure import SecureError, open_channel

SIZE = 300_000


# ───────────── PeerListener sin hub ─────────────

@pytest.fixture
async def listener():
    got = []

    async def on_peer(r, w, user):
        got.append(user)
        await send(w, {"t": "queued", "pos": 7})  # respuesta de prueba

    ls = PeerListener(on_peer, expect_wait=0.3)
    await ls.start("127.0.0.1", 0)
    ls.got = got
    yield ls
    await ls.stop()


async def hello(ls, user, tok, v=1, key_tok=None):
    """Abre el canal cifrado (con `key_tok`, un token distinto del anunciado) y manda el hello."""
    r, w = await asyncio.open_connection("127.0.0.1", ls.port)
    sr, sw = await open_channel(r, w, key_tok or tok)
    await send(sw, P.Hello(v, user, tok).to_dict())
    return sr, sw


async def hello_or_closed(ls, user, tok, v=1):
    """Como `hello`, pero devuelve (None, None) si el servidor corta ya en el intercambio de claves."""
    try:
        return await hello(ls, user, tok, v)
    except (SecureError, ConnectionError):
        return None, None


async def closed_without_answer(r) -> bool:
    if r is None:  # cerrado durante el intercambio de claves
        return True
    return await asyncio.wait_for(r.read(), 3) == b""


async def test_valid_hello_reaches_the_handler(listener):
    listener.expect_inbound("tok1", "Bob")
    r, w = await hello(listener, "bob", "tok1")  # el usuario se compara sin distinguir mayúsculas
    assert await recv(r) == {"t": "queued", "pos": 7}
    assert listener.got == ["Bob"]
    w.close()


@pytest.mark.parametrize("who,tok,v", [
    ("mallory", "tok1", 1),  # usuario distinto del que anunció el hub
    ("bob", "inventado", 1),  # token desconocido
    ("bob", "tok1", 99),  # versión de protocolo
])
async def test_bad_hello_closes_without_answer(listener, who, tok, v):
    listener.expect_inbound("tok1", "bob")
    r, w = await hello_or_closed(listener, who, tok, v)
    assert await closed_without_answer(r)
    assert listener.got == []
    if w:
        w.close()


async def test_token_is_single_use(listener):
    listener.expect_inbound("tok1", "bob")
    r, w = await hello(listener, "bob", "tok1")
    await recv(r)
    w.close()
    r2, w2 = await hello_or_closed(listener, "bob", "tok1")
    assert await closed_without_answer(r2)


async def test_expired_token_is_refused():
    clock = FakeClock()
    ls = PeerListener(lambda r, w, u: None, clock=clock, expect_wait=0.0)
    await ls.start("127.0.0.1", 0)
    try:
        ls.expect_inbound("tok1", "bob")
        clock.advance(61)
        r, w = await hello_or_closed(ls, "bob", "tok1")
        assert await closed_without_answer(r)
    finally:
        await ls.stop()


async def test_hello_may_arrive_before_the_hub_notice(listener):
    task = asyncio.create_task(hello(listener, "bob", "tok-tarde"))
    await asyncio.sleep(0.1)
    listener.expect_inbound("tok-tarde", "bob")  # el aviso del hub llega después de la conexión
    r, w = await asyncio.wait_for(task, 2)
    assert await recv(r) == {"t": "queued", "pos": 7}
    w.close()


async def test_garbage_and_oversize_are_dropped(listener):
    for payload in (b"\x00\x00\x00\x05{mal}", b"\xff\xff\xff\xff", b"\x00\x00\x00\x02{}"):
        r, w = await asyncio.open_connection("127.0.0.1", listener.port)
        w.write(payload)
        await w.drain()
        assert await closed_without_answer(r)
        w.close()


async def test_reverse_expectation_hands_the_connection_to_d(listener):
    fut = listener.expect_reverse("tokR", "ulises")
    r, w = await hello(listener, "ulises", "tokR")
    cr, cw = await asyncio.wait_for(fut, 2)
    assert listener.got == []  # no se trata como petición entrante
    cw.write(b"x")  # la conexión sigue abierta y es utilizable
    await cw.drain()
    assert await asyncio.wait_for(r.read(1), 2) == b"x"
    w.close()
    cw.close()


# ───────────── los tres modos, con hub ─────────────

async def fetch_via(node_d, user, file_id=1, modes=("direct", "reverse", "relay")):
    """Abre conexión con `user`, pide el archivo y devuelve (modo, bytes recibidos)."""
    conn = await node_d.connector.connect(user, modes)
    try:
        await send(conn.writer, P.Xfer(file_id, 0).to_dict())
        ready = P.parse_peer(await asyncio.wait_for(recv(conn.reader), 5))
        assert isinstance(ready, P.Ready), ready
        data = await asyncio.wait_for(conn.reader.readexactly(ready.size), 10)
        return conn.mode, data
    finally:
        conn.writer.close()


async def test_direct(hub, pnodes):
    await pnodes(hub, "ulises", [("a.mp3", SIZE)])
    d = await pnodes(hub, "dora")
    mode, data = await fetch_via(d, "ulises")
    assert mode == "direct" and data == fake_content(1, SIZE)


async def test_reverse_when_the_port_of_u_is_closed(hub, pnodes):
    u = await pnodes(hub, "ulises", [("a.mp3", SIZE)], advertise=closed_port())  # puerto sin nadie
    d = await pnodes(hub, "dora")  # D sí escucha
    mode, data = await fetch_via(d, "ulises")
    assert mode == "reverse" and data == fake_content(1, SIZE)
    assert u.listener.port != 0  # U escucha, pero no en el puerto que el hub anunció


async def test_relay_when_both_ports_are_closed(hub, pnodes):
    await pnodes(hub, "ulises", [("a.mp3", SIZE)], listen=False)  # port=0 en el login
    d = await pnodes(hub, "dora", listen=False)
    mode, data = await fetch_via(d, "ulises")
    assert mode == "relay" and data == fake_content(1, SIZE)
    assert hub.relay.pairs_total == 1


async def test_forced_modes(hub, pnodes):
    u = await pnodes(hub, "ulises", [("a.mp3", SIZE)])
    d = await pnodes(hub, "dora")
    for mode in ("direct", "reverse", "relay"):  # todos funcionan aunque los otros estén disponibles
        got, data = await fetch_via(d, "ulises", modes=(mode,))
        assert got == mode and data == fake_content(1, SIZE)
        while u.uploads.active:  # un usuario solo puede tener 1 subida a la vez: esperar a que se cierre
            await asyncio.sleep(0.01)


async def test_forced_direct_fails_when_closed(hub, pnodes):
    await pnodes(hub, "ulises", [("a.mp3", 10)], listen=False)
    d = await pnodes(hub, "dora")
    with pytest.raises(ConnectFailed):
        await d.connector.connect("ulises", ("direct",))
    conn = await d.connector.connect("ulises", ("reverse",))  # U no escucha, pero sí puede conectar hacia D
    assert conn.mode == "reverse"
    conn.writer.close()
    d2 = await pnodes(hub, "dario", listen=False)  # si tampoco D escucha, la inversa es imposible
    with pytest.raises(ConnectFailed):
        await d2.connector.connect("ulises", ("direct", "reverse"))


async def test_offline_user(hub, pnodes):
    d = await pnodes(hub, "dora")
    with pytest.raises(PeerOffline):
        await d.connector.connect("fantasma")


async def test_relay_disabled_fails_fast(make_hub, pnodes):
    hub = await make_hub(relay_enabled=False)
    await pnodes(hub, "ulises", [("a.mp3", 10)], listen=False)
    d = await pnodes(hub, "dora", listen=False)
    with pytest.raises(ConnectFailed):
        await asyncio.wait_for(d.connector.connect("ulises"), 3)  # sin esperar el timeout del relay (10 s)
