import asyncio
import base64
import json
import zlib

from hubutil import FakeClock, Raw

from tgshare.common import protocol as P

ITEM = {"id": 1, "path": "Música/Audio/a.mp3", "size": 10, "kind": "audio", "dur": 3, "key": "tg-d1"}


async def trio(hub, raws):
    return [await raws(hub, n) for n in ("ana", "bob", "cris")]


async def test_search_reaches_everyone_but_the_author(hub, raws):
    ana, bob, cris = await trio(hub, raws)
    await ana.send(P.Search("tok1", "artista -live").to_dict())
    for c in (bob, cris):
        expected = {"t": "search_in", "tok": "tok1", "from": "ana", "q": "artista -live"}
        assert await c.recv("search_in") == expected
    await ana.expect_silence("search_in")


async def test_results_are_routed_back_only_for_live_tokens(hub, raws):
    ana, bob, cris = await trio(hub, raws)
    await ana.send(P.Search("tok1", "x").to_dict())
    await bob.recv("search_in")
    await cris.recv("search_in")
    await bob.send(P.Results("tok1", "ana", [ITEM], 2, 1).to_dict())
    got = await ana.recv("results_in")
    assert got == {"t": "results_in", "tok": "tok1", "from": "bob", "items": [ITEM], "slots": 2, "queue": 1}
    # token que no existe, o dirigido a quien no lo creó, o a uno mismo: se descarta sin avisar
    await bob.send(P.Results("inventado", "ana", [ITEM], 0, 0).to_dict())
    await bob.send(P.Results("tok1", "cris", [ITEM], 0, 0).to_dict())
    await ana.send(P.Results("tok1", "ana", [ITEM], 0, 0).to_dict())
    await ana.expect_silence("results_in")
    await cris.expect_silence("results_in")


async def test_results_after_expiry_are_dropped(make_hub, raws):
    clock = FakeClock()
    hub = await make_hub(clock)
    ana, bob = await raws(hub, "ana"), await raws(hub, "bob")
    await ana.send(P.Search("tok1", "x").to_dict())
    await bob.recv("search_in")
    clock.advance(59)
    await bob.send(P.Results("tok1", "ana", [ITEM], 0, 0).to_dict())
    await ana.recv("results_in")
    clock.advance(2)  # 61 s
    await bob.send(P.Results("tok1", "ana", [ITEM], 0, 0).to_dict())
    await ana.expect_silence("results_in")


async def test_search_rate_limit_one_per_two_seconds(make_hub, raws):
    clock = FakeClock()
    hub = await make_hub(clock)
    ana, bob = await raws(hub, "ana"), await raws(hub, "bob")
    await ana.send(P.Search("t1", "uno").to_dict())
    await ana.send(P.Search("t2", "dos").to_dict())
    err = await ana.recv("error")
    assert err == {"t": "error", "reason": "rate_limit", "ref_t": "search"}
    assert (await bob.recv("search_in"))["tok"] == "t1"
    await bob.expect_silence("search_in")
    clock.advance(1.0)  # una por segundo sigue siendo demasiado
    await ana.send(P.Search("t3", "tres").to_dict())
    assert (await ana.recv("error"))["reason"] == "rate_limit"
    clock.advance(1.0)
    await ana.send(P.Search("t4", "cuatro").to_dict())
    assert (await bob.recv("search_in"))["tok"] == "t4"


async def test_duplicate_live_search_token_is_refused(make_hub, raws):
    clock = FakeClock()
    hub = await make_hub(clock)
    ana, bob = await raws(hub, "ana"), await raws(hub, "bob")
    await ana.send(P.Search("t1", "uno").to_dict())
    await bob.recv("search_in")
    clock.advance(3)
    await bob.send(P.Search("t1", "secuestro").to_dict())  # intenta reutilizar el token de ana
    assert (await bob.recv("error"))["reason"] == "bad_token"
    await ana.expect_silence("search_in")  # y no se difunde a nadie
    await bob.send(P.Results("t1", "ana", [ITEM], 0, 0).to_dict())  # el token sigue siendo de ana
    await ana.recv("results_in")


async def test_oversized_search_is_a_protocol_error(hub, raws):
    ana = await raws(hub, "ana")
    await ana.send({"t": "search", "tok": "t", "q": "x" * 201})
    assert (await ana.recv("error"))["reason"] == "protocol"
    await ana.send({"t": "search", "tok": "t", "q": "   "})
    assert (await ana.recv("error"))["reason"] == "protocol"
    await ana.send({"t": "search", "tok": "x" * 65, "q": "ok"})
    assert (await ana.recv("error"))["reason"] == "protocol"


def pack(items) -> str:
    return base64.b64encode(zlib.compress(json.dumps(items).encode())).decode()


async def test_browse_roundtrip(hub, raws):
    ana, bob = await raws(hub, "ana"), await raws(hub, "bob")
    await ana.send(P.Browse("b1", "bob").to_dict())
    assert await bob.recv("browse_in") == {"t": "browse_in", "tok": "b1", "from": "ana"}
    data = pack([ITEM])
    await bob.send(P.BrowseData("b1", "ana", data).to_dict())
    expected = {"t": "browse_data_in", "tok": "b1", "from": "bob", "data": data, "total": 0, "part": 0,
                "parts": 1}
    assert await ana.recv("browse_data_in") == expected
    # una respuesta por petición
    await bob.send(P.BrowseData("b1", "ana", data).to_dict())
    assert (await bob.recv("error"))["reason"] == "bad_token"


async def test_browse_offline_self_and_wrong_responder(make_hub, raws):
    clock = FakeClock()
    hub = await make_hub(clock)
    ana, bob, cris = await trio(hub, raws)
    await ana.send(P.Browse("b1", "fantasma").to_dict())
    assert (await ana.recv("error"))["reason"] == "user_offline"
    clock.advance(5)
    await ana.send(P.Browse("b1", "ana").to_dict())
    assert (await ana.recv("error"))["reason"] == "user_offline"
    clock.advance(5)
    await ana.send(P.Browse("b2", "bob").to_dict())
    await bob.recv("browse_in")
    await cris.send(P.BrowseData("b2", "ana", pack([])).to_dict())  # cris no es el explorado
    assert (await cris.recv("error"))["reason"] == "bad_token"
    await ana.expect_silence("browse_data_in")


async def test_browse_rate_limit(hub, raws):
    ana = await raws(hub, "ana")
    await raws(hub, "bob")
    await ana.send(P.Browse("b1", "bob").to_dict())
    await ana.send(P.Browse("b2", "bob").to_dict())
    assert (await ana.recv("error"))["reason"] == "rate_limit"


async def test_browse_data_over_limit_is_rejected(hub, raws):
    ana, bob = await raws(hub, "ana"), await raws(hub, "bob")
    await ana.send(P.Browse("b1", "bob").to_dict())
    await bob.recv("browse_in")
    await bob.send({"t": "browse_data", "tok": "b1", "to": "ana", "data": "A" * (P.MAX_BROWSE_DATA + 1)})
    assert (await bob.recv("error"))["reason"] == "protocol"
    await ana.expect_silence("browse_data_in")


async def test_browse_data_of_exactly_4mb_goes_through(hub, raws):
    ana, bob = await raws(hub, "ana"), await raws(hub, "bob")
    await ana.send(P.Browse("b1", "bob").to_dict())
    await bob.recv("browse_in")
    big = "A" * P.MAX_BROWSE_DATA
    await bob.send(P.BrowseData("b1", "ana", big).to_dict())
    got = await ana.recv("browse_data_in", timeout=10)
    assert len(got["data"]) == P.MAX_BROWSE_DATA


async def test_frame_over_websocket_limit_closes_connection(hub, raws):
    ana = await raws(hub, "ana")
    huge = {"t": "browse_data", "tok": "b", "to": "x", "data": "A" * (5 * 1024 * 1024)}
    await ana.ws.send(json.dumps(huge))
    assert await ana.closed(timeout=10) == 1009  # mensaje demasiado grande
    await asyncio.sleep(0.05)
    assert "ana" not in hub.sessions


async def test_disconnected_user_gets_nothing_and_search_still_works(hub, raws):
    ana, bob, cris = await trio(hub, raws)
    await bob.close()
    await asyncio.sleep(0.1)
    await ana.send(P.Search("t1", "x").to_dict())
    await cris.recv("search_in")
    assert "bob" not in hub.sessions
    assert isinstance(ana, Raw)
