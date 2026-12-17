"""Fase 9: mensajes privados y salas de chat (el hub solo reenvía; nada se guarda)."""
from __future__ import annotations

import asyncio

from hubutil import FakeClock

from tgshare.client.events import PmReceived, RoomMessage, RoomPresenceEvent, RoomUsersEvent


async def test_pm_is_forwarded_and_offline_is_an_error(hub, raws):
    a, b = await raws(hub, "ana"), await raws(hub, "beto")
    await a.send({"t": "pm", "to": "Beto", "text": "hola"})
    assert (await b.recv("pm_in")) == {"t": "pm_in", "from": "ana", "text": "hola"}
    await a.send({"t": "pm", "to": "nadie", "text": "hola"})
    err = await a.recv("error")
    assert err["reason"] == "user_offline" and err["ref_t"] == "pm"
    await a.send({"t": "pm", "to": "ana", "text": "a mí"})  # no a uno mismo
    assert (await a.recv("error"))["reason"] == "user_offline"


async def test_rooms_join_say_presence_leave(hub, raws):
    a, b, c = await raws(hub, "ana"), await raws(hub, "beto"), await raws(hub, "carl")
    await a.send({"t": "join", "room": "Música"})
    assert (await a.recv("room_users"))["users"] == ["ana"]
    await b.send({"t": "join", "room": "música"})  # la sala no distingue mayúsculas
    users = await b.recv("room_users")
    assert users["room"] == "Música" and users["users"] == ["ana", "beto"]
    presence = await a.recv("room_presence")
    assert presence == {"t": "room_presence", "room": "Música", "user": "beto", "joined": True}

    await b.send({"t": "say", "room": "MÚSICA", "text": "hola a todos"})
    for who in (a, b):  # llega también a quien habla
        msg = await who.recv("room_in")
        assert msg == {"t": "room_in", "room": "Música", "from": "beto", "text": "hola a todos"}
    await c.send({"t": "say", "room": "Música", "text": "me cuelo"})  # no está dentro
    assert (await c.recv("error"))["reason"] == "not_in_room"
    await c.expect_silence("room_in")

    await c.send({"t": "list_rooms"})
    assert (await c.recv("room_list"))["rooms"] == [{"name": "Música", "users": 2}]

    await b.send({"t": "leave", "room": "Música"})
    assert (await a.recv("room_presence"))["joined"] is False
    await a.send({"t": "leave", "room": "Música"})
    await c.send({"t": "list_rooms"})
    assert (await c.recv("room_list"))["rooms"] == []  # sala vacía = desaparece


async def test_disconnect_leaves_rooms(hub, raws):
    a, b = await raws(hub, "ana"), await raws(hub, "beto")
    await a.send({"t": "join", "room": "x"})
    await b.send({"t": "join", "room": "x"})
    await a.recv("room_presence")
    await b.close()
    p = await a.recv("room_presence")
    assert p["user"] == "beto" and p["joined"] is False


async def test_room_limit_per_user(make_hub, raws):
    clock = FakeClock()
    hub = await make_hub(clock)
    a = await raws(hub, "ana")
    for i in range(10):
        await a.send({"t": "join", "room": f"sala{i}"})
        await a.recv("room_users")
        clock.advance(2)  # que el límite de «chat» no interfiera
    await a.send({"t": "join", "room": "una-mas"})
    assert (await a.recv("error"))["reason"] == "room_limit"


async def test_chat_is_rate_limited(hub, raws):
    a, _b = await raws(hub, "ana"), await raws(hub, "beto")
    for _ in range(12):  # con muchos más, el hub desconecta (y descarta los avisos pendientes)
        await a.send({"t": "pm", "to": "beto", "text": "spam"})
    errors = []
    try:
        while True:
            errors.append(await a.recv("error", timeout=0.5))
    except TimeoutError:
        pass
    assert errors and all(e["reason"] == "rate_limit" for e in errors)


async def test_nothing_of_the_chat_is_stored_on_disk(hub, raws):
    from pathlib import Path

    a, b = await raws(hub, "ana"), await raws(hub, "beto")
    await a.send({"t": "pm", "to": "beto", "text": "MENSAJE-PRIVADO-UNICO"})
    await b.recv("pm_in")
    await a.send({"t": "join", "room": "SALA-UNICA"})
    await hub.stop()
    data = b"".join(p.read_bytes() for p in Path(hub.cfg.db_path).parent.glob("hub.db*"))
    assert b"MENSAJE-PRIVADO-UNICO" not in data and b"SALA-UNICA" not in data


async def test_client_events_and_ignored_users(tmp_path, hub):
    from test_core import make_app

    ana, beto = make_app(tmp_path, "ana"), make_app(tmp_path, "beto")
    for a in (ana, beto):
        a.cfg.hub_url = f"ws://127.0.0.1:{hub.port}"
    await ana.start()
    await beto.start()
    try:
        await ana.connect_hub("ana", "secreto1", register=True)
        await beto.connect_hub("beto", "secreto1", register=True)
        pms, msgs, users, pres = [], [], [], []
        beto.bus.subscribe(PmReceived, pms.append)
        beto.bus.subscribe(RoomMessage, msgs.append)
        beto.bus.subscribe(RoomUsersEvent, users.append)
        beto.bus.subscribe(RoomPresenceEvent, pres.append)

        await beto.join_room("Café")
        await ana.join_room("café")
        await ana.say("Café", "buenas")
        await ana.send_pm("beto", "privado")
        await _until(lambda: pms and msgs and pres and users)
        assert (pms[0].user, pms[0].text) == ("ana", "privado")
        assert (msgs[0].room, msgs[0].user, msgs[0].text) == ("Café", "ana", "buenas")
        assert users[0].users == ["beto"] and pres[0].user == "ana" and pres[0].joined

        await beto.set_ignored("ana")  # ignorados: ni mensajes privados ni de sala
        n = (len(pms), len(msgs))
        await asyncio.sleep(1.1)  # recargar el cubo de «chat»
        await ana.send_pm("beto", "otra vez")
        await ana.say("Café", "y otra")
        await asyncio.sleep(0.5)
        assert (len(pms), len(msgs)) == n
    finally:
        await ana.stop()
        await beto.stop()


async def _until(pred, timeout=5.0):
    async def wait():
        while not pred():
            await asyncio.sleep(0.02)

    await asyncio.wait_for(wait(), timeout)




async def test_big_rooms_group_presence_into_one_delta(hub, raws):
    """Con más de PRESENCE_BATCH_ABOVE miembros las entradas se agrupan (en vez de N² avisos sueltos)."""
    watcher = await raws(hub, "vigia")
    await watcher.send({"t": "join", "room": "Grande"})
    await watcher.recv("room_users")
    crowd, sinks = [], []

    async def _sink(c) -> None:
        try:
            async for _ in c.ws:
                pass
        except Exception:
            pass

    for i in range(60):  # supera de sobra el umbral de 25
        c = await raws(hub, f"u{i:02d}")
        await c.send({"t": "join", "room": "Grande"})
        await c.recv("room_users")
        crowd.append(c)
        sinks.append(asyncio.create_task(_sink(c)))  # que lean sus avisos: si no, el cierre espera 10 s

    async def drain() -> list[dict]:
        got = []
        while True:
            try:
                got.append(await watcher.recv(None, timeout=1.0))
            except TimeoutError:
                return got

    msgs = await drain()
    types = [m["t"] for m in msgs]
    assert "room_delta" in types
    joined = [m["user"] for m in msgs if m["t"] == "room_presence"]
    for m in msgs:
        if m["t"] == "room_delta":
            joined += m["joined"]
    assert sorted(set(joined)) == sorted(f"u{i:02d}" for i in range(60))  # nadie se pierde
    assert len(msgs) < 45  # y llegan agrupadas (los 25 primeros, sueltos; el resto, en pocos grupos)
    for c in crowd[:5]:
        await c.ws.close()
    lefts = [u for m in await drain() if m["t"] == "room_delta" for u in m["left"]]
    assert sorted(lefts) == [f"u{i:02d}" for i in range(5)]
    for t in sinks:
        t.cancel()
