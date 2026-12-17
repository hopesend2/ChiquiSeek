"""Utilidades de test del hub: reloj manual, arranque del hub en proceso y cliente WebSocket «crudo»."""
from __future__ import annotations

import asyncio
import json

import pytest
from websockets.asyncio.client import connect

from tgshare.common import protocol as P
from tgshare.hub.config import HubConfig
from tgshare.hub.server import HubServer


class FakeClock:
    """Reloj manual para probar caducidades sin esperar."""

    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


def hub_config(tmp_path, **kw) -> HubConfig:
    base = dict(host="127.0.0.1", port=0, db_path=str(tmp_path / "hub.db"), relay_host="127.0.0.1",
                relay_port=0, relay_rate_bps=0, relay_wait=2.0, argon2_fast=True, login_timeout=2.0)
    base.update(kw)
    return HubConfig(**base)


async def start_hub(tmp_path, clock=None, **kw) -> HubServer:
    hub = await HubServer.create(hub_config(tmp_path, **kw))
    if clock is not None:
        hub.clock = clock
    await hub.start()
    return hub


class Raw:
    """Cliente WebSocket mínimo para hablar el protocolo a mano."""

    def __init__(self, ws, user: str):
        self.ws, self.user = ws, user
        self.inbox: list[dict] = []

    @classmethod
    async def open(cls, hub: HubServer, user: str | None = None, pw: str = "secreto1", port: int = 4000,
                   register: bool = True, ver: int = P.PROTOCOL_VERSION, expect_ok: bool = True) -> Raw:
        ws = await connect(f"ws://127.0.0.1:{hub.port}", max_size=hub.cfg.max_message, ping_interval=None)
        c = cls(ws, user or "")
        if user is not None:
            await c.send(P.Login(user, pw, ver, port, register).to_dict())
            if expect_ok:
                ok = await c.recv("login_ok")
                assert ok["ip"] == "127.0.0.1"
        return c

    async def send(self, d: dict) -> None:
        await self.ws.send(json.dumps(d))

    async def recv(self, t: str | None = None, timeout: float = 2.0) -> dict:
        """Siguiente mensaje (del tipo `t` si se indica; los otros se guardan en `inbox`)."""
        for i, m in enumerate(self.inbox):
            if t is None or m["t"] == t:
                return self.inbox.pop(i)
        while True:
            m = json.loads(await asyncio.wait_for(self.ws.recv(), timeout))
            if t is None or m["t"] == t:
                return m
            self.inbox.append(m)

    async def expect_silence(self, t: str, timeout: float = 0.3) -> None:
        with pytest.raises(TimeoutError):
            await self.recv(t, timeout)

    async def closed(self, timeout: float = 2.0):
        """Espera a que el servidor cierre y devuelve el código de cierre."""
        try:
            while True:
                await asyncio.wait_for(self.ws.recv(), timeout)
        except Exception:
            return self.ws.close_code

    async def close(self) -> None:
        await self.ws.close()
