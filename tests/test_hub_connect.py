import asyncio
import time

import pytest
from hubutil import FakeClock

from tgshare.common import protocol as P
from tgshare.common.framing import send
from tgshare.hub.relay import Relay, Throttle


async def pair(hub, raws, d_port=4001, u_port=4002):
    d = await raws(hub, "dora", port=d_port)
    u = await raws(hub, "ulises", port=u_port)
    return d, u


async def start_connect(d, u):
    await d.send(P.Connect("ulises").to_dict())
    info = await d.recv("connect_info")
    inn = await u.recv("connect_in")
    return info, inn


async def test_connect_gives_both_sides_the_same_token(hub, raws):
    d, u = await pair(hub, raws)
    info, inn = await start_connect(d, u)
    assert info["online"] and info["user"] == "ulises" and info["port"] == 4002 and info["ip"] == "127.0.0.1"
    assert inn == {"t": "connect_in", "tok": info["tok"], "from": "dora", "ip": "127.0.0.1", "port": 4001}
    assert len(info["tok"]) == 32  # 128 bits: también es la sal del canal cifrado


async def test_connect_offline_and_self(hub, raws):
    d, _ = await pair(hub, raws)
    await d.send(P.Connect("fantasma").to_dict())
    assert await d.recv("connect_info") == {"t": "connect_info", "tok": "", "user": "fantasma", "ip": "",
                                            "port": 0, "online": False}
    await d.send(P.Connect("dora").to_dict())
    assert (await d.recv("error"))["reason"] == "bad_target"


async def test_connect_is_case_insensitive(hub, raws):
    d, u = await pair(hub, raws)
    await d.send(P.Connect("ULISES").to_dict())
    assert (await d.recv("connect_info"))["user"] == "ulises"  # nombre canónico


async def test_reverse_goes_only_to_the_peer_and_only_from_requester(hub, raws):
    d, u = await pair(hub, raws)
    info, _ = await start_connect(d, u)
    tok = info["tok"]
    await d.send(P.Reverse(tok).to_dict())
    assert await u.recv("reverse_in") == {"t": "reverse_in", "tok": tok, "from": "dora", "ip": "127.0.0.1",
                                          "port": 4001}
    await u.send(P.Reverse(tok).to_dict())  # el otro extremo no puede pedirlo
    assert (await u.recv("error"))["reason"] == "bad_token"
    await d.expect_silence("reverse_in")


async def test_a_third_user_cannot_use_the_token(hub, raws):
    d, u = await pair(hub, raws)
    mallory = await raws(hub, "mallory")
    info, _ = await start_connect(d, u)
    for msg in (P.Reverse(info["tok"]), P.Relay(info["tok"])):
        await mallory.send(msg.to_dict())
        assert (await mallory.recv("error"))["reason"] == "bad_token"
    await mallory.send(P.Reverse("inventado").to_dict())
    assert (await mallory.recv("error"))["reason"] == "bad_token"
    await u.expect_silence("reverse_in")
    await u.expect_silence("relay_in")


async def test_reverse_needs_a_listening_port(hub, raws):
    d, u = await pair(hub, raws, d_port=0)
    info, _ = await start_connect(d, u)
    await d.send(P.Reverse(info["tok"]).to_dict())
    assert (await d.recv("error"))["reason"] == "no_listener"
    await u.expect_silence("reverse_in")


async def test_tokens_expire_after_60s(make_hub, raws):
    clock = FakeClock()
    hub = await make_hub(clock)
    d, u = await pair(hub, raws)
    info, _ = await start_connect(d, u)
    clock.advance(61)
    await d.send(P.Reverse(info["tok"]).to_dict())
    assert (await d.recv("error"))["reason"] == "bad_token"
    await d.send(P.Relay(info["tok"]).to_dict())
    assert (await d.recv("error"))["reason"] == "bad_token"


async def test_reverse_when_peer_left(hub, raws):
    d, u = await pair(hub, raws)
    info, _ = await start_connect(d, u)
    await u.close()
    await asyncio.sleep(0.1)
    await d.send(P.Reverse(info["tok"]).to_dict())
    assert (await d.recv("error"))["reason"] == "user_offline"


async def test_relay_in_goes_to_both(hub, raws):
    d, u = await pair(hub, raws)
    info, _ = await start_connect(d, u)
    await d.send(P.Relay(info["tok"]).to_dict())
    a, b = await d.recv("relay_in"), await u.recv("relay_in")
    assert a == b == {"t": "relay_in", "tok": info["tok"], "host": "127.0.0.1", "port": hub.relay.port}


async def test_relay_disabled(make_hub, raws):
    hub = await make_hub(relay_enabled=False)
    d, u = await pair(hub, raws)
    info, _ = await start_connect(d, u)
    await d.send(P.Relay(info["tok"]).to_dict())
    assert (await d.recv("error"))["reason"] == "relay_disabled"
    assert hub.relay is None


async def test_connect_rate_limit_5_per_second(hub, raws):
    d, u = await pair(hub, raws)
    for _ in range(7):
        await d.send(P.Connect("ulises").to_dict())
    errors = []
    for _ in range(2):
        errors.append((await d.recv("error"))["reason"])
    assert errors == ["rate_limit"] * 2


# ───────────── relay TCP ─────────────

async def relay_open(relay: Relay, tok: str, role: str):
    r, w = await asyncio.open_connection("127.0.0.1", relay.port)
    await send(w, {"tok": tok, "role": role})
    return r, w


@pytest.fixture
async def relay():
    rl = Relay("127.0.0.1", 0, rate_bps=0, max_pairs=2, wait=1.0)
    await rl.start()
    yield rl
    await rl.stop()


async def test_relay_pairs_by_token_and_copies_both_ways(relay):
    relay.allow("tok", 60)
    dr, dw = await relay_open(relay, "tok", "D")
    ur, uw = await relay_open(relay, "tok", "U")
    dw.write(b"hola desde D")
    await dw.drain()
    assert await asyncio.wait_for(ur.readexactly(12), 2) == b"hola desde D"
    payload = bytes(range(256)) * 2000  # 512 KB
    uw.write(payload)
    await uw.drain()
    assert await asyncio.wait_for(dr.readexactly(len(payload)), 5) == payload
    for w in (dw, uw):
        w.close()
    await asyncio.sleep(0.1)
    assert relay.pairs_total == 1 and relay.pairs_active == 0 and relay.bytes_total >= len(payload)


async def test_relay_rejects_unauthorized_or_unknown_token(relay):
    r, w = await relay_open(relay, "no-autorizado", "D")
    assert await asyncio.wait_for(r.read(), 2) == b""  # cerrado sin más
    w.close()


async def test_relay_token_is_single_use_and_roles_unique(relay):
    relay.allow("tok", 60)
    d1r, d1w = await relay_open(relay, "tok", "D")
    d2r, d2w = await relay_open(relay, "tok", "D")  # segundo D con el mismo token: se cierra
    assert await asyncio.wait_for(d2r.read(), 2) == b""
    ur, uw = await relay_open(relay, "tok", "U")
    d1w.write(b"x")
    await d1w.drain()
    assert await asyncio.wait_for(ur.readexactly(1), 2) == b"x"
    for w in (d1w, uw, d2w):
        w.close()
    r3, w3 = await relay_open(relay, "tok", "D")  # el token ya se consumió
    assert await asyncio.wait_for(r3.read(), 2) == b""
    w3.close()


async def test_relay_expired_authorization():
    clock = FakeClock()
    rl = Relay("127.0.0.1", 0, wait=1.0, clock=clock)
    await rl.start()
    try:
        rl.allow("tok", 60)
        clock.advance(61)
        r, w = await relay_open(rl, "tok", "D")
        assert await asyncio.wait_for(r.read(), 2) == b""
        w.close()
    finally:
        await rl.stop()


async def test_relay_gives_up_waiting_for_the_other_side():
    rl = Relay("127.0.0.1", 0, wait=0.3)
    await rl.start()
    try:
        rl.allow("tok", 60)
        r, w = await relay_open(rl, "tok", "D")
        t = time.monotonic()
        assert await asyncio.wait_for(r.read(), 2) == b""
        assert time.monotonic() - t < 1.5
        w.close()
    finally:
        await rl.stop()


async def test_relay_max_pairs(relay):  # max_pairs=2
    conns = []
    for i in range(3):
        relay.allow(f"t{i}", 60)
        d = await relay_open(relay, f"t{i}", "D")
        u = await relay_open(relay, f"t{i}", "U")
        conns.append((d, u))
    await asyncio.sleep(0.2)
    assert relay.pairs_active == 2
    r, _ = conns[2][1]  # el tercer par se cierra
    assert await asyncio.wait_for(r.read(), 2) == b""
    for d, u in conns:
        d[1].close()
        u[1].close()


async def test_relay_garbage_hello_is_ignored(relay):
    r, w = await asyncio.open_connection("127.0.0.1", relay.port)
    w.write(b"\x00\x00\x00\x05{mal}")
    await w.drain()
    assert await asyncio.wait_for(r.read(), 2) == b""
    w.close()


async def test_throttle_limits_speed():
    th = Throttle(100_000)  # 100 KB/s con ráfaga de ~1 s
    t = time.monotonic()
    for _ in range(3):
        await th.consume(100_000)  # 300 KB → ≥ ~2 s teóricos, menos la ráfaga
    elapsed = time.monotonic() - t
    assert 0.9 < elapsed < 3.0
    t = time.monotonic()
    free = Throttle(0)
    await free.consume(10**9)
    assert time.monotonic() - t < 0.1
