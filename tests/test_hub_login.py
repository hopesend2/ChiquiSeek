import asyncio

import pytest
from hubutil import Raw

from tgshare.common import protocol as P
from tgshare.hub.users import UserStore


async def login_err(hub, **kw) -> str:
    c = await Raw.open(hub, expect_ok=False, **kw)
    err = await c.recv("login_err")
    assert await c.closed() is not None
    return err["reason"]


async def test_register_login_and_case_insensitive(hub, raws):
    a = await raws(hub, "Alice")
    await a.close()
    await asyncio.sleep(0.05)
    b = await raws(hub, "alice", register=False)  # mismo usuario sin distinguir mayúsculas
    assert b.ws.close_code is None
    # una sesión entra con el nombre canónico (el registrado)
    assert "alice" in hub.sessions and hub.sessions["alice"].user == "Alice"


@pytest.mark.parametrize("user", ["ab", "x" * 25, "con espacio", "ñandú", "a/b", ""])
async def test_invalid_name(hub, user):
    assert await login_err(hub, user=user) == "invalid_name"


async def test_bad_credentials(hub, raws):
    await raws(hub, "bob", pw="clave-buena")
    assert await login_err(hub, user="bob", pw="clave-mala", register=False) == "bad_credentials"
    assert await login_err(hub, user="nadie", register=False) == "bad_credentials"  # sin revelar si existe
    assert await login_err(hub, user="bob", pw="123", register=False) == "bad_credentials"  # demasiado corta


async def test_register_existing_name_with_other_password_is_taken(hub, raws):
    await raws(hub, "bob", pw="clave-buena")
    assert await login_err(hub, user="bob", pw="otra-clave", register=True) == "taken"
    ok = await raws(hub, "bob", pw="clave-buena", register=True)  # misma clave: simplemente entra
    assert ok.ws.close_code is None


async def test_wrong_version(hub):
    assert await login_err(hub, user="carol", ver=99) == "version"


async def test_banned(hub, raws):
    a = await raws(hub, "dave")
    await a.close()
    assert await hub.users.set_banned("dave")
    assert await login_err(hub, user="dave", register=False) == "banned"
    assert await login_err(hub, user="dave", pw="clave-mala", register=False) == "bad_credentials"
    assert not await hub.users.set_banned("fantasma")


async def test_single_session_new_login_closes_previous(hub, raws):
    first = await raws(hub, "erin")
    second = await raws(hub, "erin", register=False)
    assert await first.closed() == 4000
    assert hub.sessions["erin"].ws.remote_address is not None
    # el cierre de la sesión vieja no debe borrar la nueva
    await asyncio.sleep(0.1)
    assert "erin" in hub.sessions
    await second.send(P.Ping().to_dict())
    await second.recv("pong")


async def test_first_message_must_be_login(hub, raws):
    c = await raws(hub)
    await c.send(P.Ping().to_dict())
    assert await c.closed() == 1008
    c2 = await raws(hub)
    await c2.ws.send("esto no es json")
    assert await c2.closed() == 1008


async def test_login_timeout(make_hub, raws):
    hub = await make_hub(login_timeout=0.2)
    c = await raws(hub)
    assert await c.closed() == 1008


async def test_ping_pong_and_status(hub, raws):
    a = await raws(hub, "frank")
    await a.send(P.Ping().to_dict())
    assert (await a.recv("pong"))["t"] == "pong"
    await a.send(P.Status(120, 7).to_dict())
    await a.send(P.Ping().to_dict())
    await a.recv("pong")
    assert (hub.sessions["frank"].files, hub.sessions["frank"].folders) == (120, 7)


async def test_idle_client_gets_ping_then_is_disconnected(make_hub, raws):
    hub = await make_hub(ping_interval=0.1, idle_timeout=0.45)
    a = await raws(hub, "gina")
    assert (await a.recv("ping"))["t"] == "ping"  # el hub saluda a los silenciosos
    assert await a.closed() == 1001
    await asyncio.sleep(0.1)
    assert "gina" not in hub.sessions


async def test_answering_keeps_session_alive(make_hub, raws):
    hub = await make_hub(ping_interval=0.1, idle_timeout=0.45)
    a = await raws(hub, "hana")
    for _ in range(8):  # 0.8 s > idle_timeout, pero respondemos
        await a.recv("ping")
        await a.send(P.Pong().to_dict())
    assert "hana" in hub.sessions


async def test_invalid_messages_get_error_and_repeat_offenders_are_dropped(hub, raws):
    a = await raws(hub, "ivan")
    await a.send({"t": "search", "tok": "t", "q": 5})
    assert (await a.recv("error")) == {"t": "error", "reason": "protocol", "ref_t": "search"}
    await a.send({"t": "login_ok", "ip": "x"})  # mensaje de sentido contrario
    assert (await a.recv("error"))["reason"] == "protocol"
    await a.ws.send("{roto")
    for _ in range(2):
        await a.send({"t": "nada"})
    assert await a.closed() == 1008


async def test_rate_limit_any_message_and_insistent_client_disconnected(hub, raws):
    a = await raws(hub, "judy")
    for _ in range(200):  # muy por encima de 50/s
        await a.send(P.Ping().to_dict())
    assert await a.closed(timeout=3) == 1008
    assert "judy" not in hub.sessions


async def test_users_store_directly(tmp_path):
    from argon2 import PasswordHasher

    users = await UserStore.open(tmp_path / "u.db", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))
    assert await users.authenticate("Zoe", "secreto1", register=True) == "Zoe"
    cur = await users.conn.execute("SELECT pw_hash FROM users")
    assert (await cur.fetchone())["pw_hash"].startswith("$argon2id$")
    await users.close()


async def test_x_forwarded_for_only_from_trusted_proxy(make_hub, raws):
    from websockets.asyncio.client import connect

    async def login_with_xff(hub, name):
        headers = {"X-Forwarded-For": "9.9.9.9, 8.8.8.8"}
        ws = await connect(f"ws://127.0.0.1:{hub.port}", additional_headers=headers)
        c = Raw(ws, name)
        await c.send(P.Login(name, "secreto1", 1, 0, True).to_dict())
        ok = await c.recv("login_ok")
        await c.close()
        return ok["ip"]

    untrusted = await make_hub()
    assert await login_with_xff(untrusted, "kim") == "127.0.0.1"  # cabecera ignorada
    trusted = await make_hub(trusted_proxy="127.0.0.1")
    assert await login_with_xff(trusted, "leo") == "8.8.8.8"  # el último elemento: lo que vio nuestro proxy
