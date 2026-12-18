"""Fixtures compartidas: hub en proceso y fábrica de clientes crudos."""
from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from hubutil import Raw, start_hub

if TYPE_CHECKING:
    from tgshare.hub.server import HubServer


@pytest.fixture
async def hub(tmp_path):
    h = await start_hub(tmp_path)
    yield h
    await h.stop()


@pytest.fixture
async def make_hub(tmp_path):
    created: list[HubServer] = []

    async def make(clock=None, **kw) -> HubServer:
        h = await start_hub(tmp_path, clock, **kw)
        created.append(h)
        return h

    yield make
    for h in created:
        await h.stop()


@pytest.fixture
async def raws():
    opened: list[Raw] = []

    async def open_(hub, user=None, **kw) -> Raw:
        c = await Raw.open(hub, user, **kw)
        opened.append(c)
        return c

    yield open_
    for c in opened:
        await c.close()


@pytest.fixture
async def pnodes(tmp_path):
    """Fábrica de nodos completos (hub aparte); los cierra al terminar."""
    from nodeutil import make_pnode

    made = []

    async def make(hub, name, files=None, **kw):
        n = await make_pnode(tmp_path, hub, name, files, **kw)
        made.append(n)
        return n

    yield make
    for n in made:
        await n.close()


@pytest.fixture(autouse=True)
def _no_builtin_api(monkeypatch):
    """Un `_api_blob.py` generado en el árbol de desarrollo no debe colarse en las pruebas."""
    import sys

    monkeypatch.setitem(sys.modules, "tgshare.client._api_blob", None)
