# ruff: noqa: E501
"""Lógica de la GUI sin GTK: modelos y puente asyncio."""
from __future__ import annotations

import asyncio
import queue
import threading

from tgshare.client.events import EventBus, SearchResults, TransferUpdate
from tgshare.client.gui.bridge import AsyncBridge
from tgshare.client.gui.models import (
    ChatSelectorModel,
    SearchModel,
    TransfersModel,
    collect_files,
    format_speed,
    tree_rows,
)
from tgshare.client.shares.tree import build_tree


def item(i, path, size=1000, kind="audio", dur=60):
    return {"id": i, "path": path, "size": size, "kind": kind, "dur": dur}


def test_transferencias_progreso_y_botones():
    m = TransfersModel()
    row, new = m.apply(TransferUpdate("down", 1, "ana", "a.mp3", 200, 50, "transferring", 2048.0, mode="direct"))
    assert new and row.percent == 25 and row.can_pause and not row.can_resume
    assert row.cells()[5] == "Transfiriendo · directo" and row.cells()[6] == "2,0 KB/s"
    row, new = m.apply(TransferUpdate("down", 1, "ana", "a.mp3", 200, 50, "paused"))
    assert not new and row.can_resume and row.mode == "direct"  # el modo se recuerda
    row, _ = m.apply(TransferUpdate("down", 1, "ana", "a.mp3", 200, 200, "done"))
    assert row.percent == 100 and not row.can_cancel
    up, _ = m.apply(TransferUpdate("up", 1, "bob", "b", 0, 0, "queued_remote", pos=3))
    assert not up.can_pause and up.percent == 0 and "puesto 3" in up.state_text
    assert [r.direction for r in m.ordered()] == ["down", "up"]
    m.clear_finished()
    assert ("down", 1) not in m.rows


def test_speed():
    assert format_speed(0) == ""


def test_busqueda_filtros():
    sm = SearchModel("t", "tema")
    sm.add(SearchResults("t", "ana", [item(1, "Música/Audio/a.mp3", 5_000_000), item(2, "Vídeos/Vídeo/v.mp4", 50, "video")], 2, 0))
    sm.add(SearchResults("t", "bob", [item(3, "X/Y/z.mp3", 10)], 0, 4))
    assert len(sm.visible()) == 3 and sm.rows[0].folder == "Música/Audio" and sm.rows[0].name == "a.mp3"
    sm.min_size = 100
    assert [r.user for r in sm.visible()] == ["ana"]
    sm.min_size, sm.kind = 0, "audio"
    assert [r.name for r in sm.visible()] == ["a.mp3", "z.mp3"]
    assert sm.rows[2].cells()[5:7] == ["0", "4"]


def test_arbol_y_descarga_de_carpeta():
    root = build_tree([item(1, "A/Audio/b.mp3"), item(2, "A/Audio/a.mp3"), item(3, "A/Vídeo/c.mp4")])
    (a, cells), = tree_rows(root)
    assert cells == ["A", "3 archivos", ""]
    assert [it["id"] for it in collect_files(a)] == [2, 1, 3]
    audio = a.children["Audio"]
    assert [c[1][0] for c in tree_rows(audio)] == ["a.mp3", "b.mp3"]


def row(**kw):
    base = dict(chat_id=1, title="Música", kind="channel", protected=0, shared=0, alias=None,
                types="document,audio,video", available=1)
    return {**base, **kw}


def test_selector_chats():
    m = ChatSelectorModel([row(), row(chat_id=2, title="Familia", kind="supergroup"),
                           row(chat_id=3, title="Secreto", protected=1), row(chat_id=4, title="Viejo", available=0)])
    e1, e2, e3, e4 = m.edits
    assert not m.set_shared(e3, True) and not m.set_shared(e4, True)
    assert e3.tooltip and e4.tooltip and not e1.tooltip
    assert m.needs_warning(e2) and not m.needs_warning(e1)
    assert m.set_shared(e1, True)
    e1.alias = " Mis canciones "
    e1.toggle_type("video")
    e1.toggle_type("photo")
    assert e1.types_text == "Documentos, Audio, Fotos"
    assert m.changes() == {1: (True, "Mis canciones", ["document", "audio", "photo"])}
    m.filter = "famil"
    assert [e.chat_id for e in m.visible()] == [2]
    m.warned = True
    assert not m.needs_warning(e2)
    for t in ("document", "audio", "photo"):  # no se puede quedar sin tipos
        e1.toggle_type(t)
    assert e1.types == ("photo",)


async def test_bridge_entrega_en_el_hilo_de_la_gui():
    ui: queue.Queue = queue.Queue()
    gui_thread = threading.current_thread()
    bridge = AsyncBridge(ui.put)
    bridge.start()
    try:
        out = []

        async def work():
            assert threading.current_thread() is not gui_thread
            return 42

        bridge.submit(work(), out.append)
        bus = EventBus()
        bridge.on(bus, SearchResults, out.append)
        bridge.run_sync(_emit(bus))
        bridge.submit(_boom(), err=out.append)
        for _ in range(3):
            ui.get(timeout=2)()  # lo que ejecutaría el bucle de GTK
        assert 42 in out
        assert any(isinstance(o, SearchResults) for o in out)
        assert any(isinstance(o, ValueError) for o in out)
        assert threading.current_thread() is gui_thread
    finally:
        await asyncio.to_thread(bridge.stop)


async def _emit(bus):
    bus.emit(SearchResults("t", "u", [], 0, 0))


async def _boom():
    raise ValueError("x")


def test_textos_de_error():
    from tgshare.client.gui.context import error_text
    from tgshare.client.net.connector import PeerOffline
    from tgshare.client.net.hub_client import LoginRejected
    from tgshare.client.telegram.source import BadCode

    assert "ya existe" in error_text(LoginRejected("taken"))
    assert "incorrecto" in error_text(BadCode())
    assert "ana" in error_text(PeerOffline("ana"))
    assert "hub" in error_text(TimeoutError())


def test_alternativas_misma_key_mejores_primero():
    def it(i, key="tg-d1", size=1000):
        return {"id": i, "path": "A/Audio/x.mp3", "size": size, "kind": "audio", "dur": 5, "key": key}

    sm = SearchModel("t", "x")
    sm.add(SearchResults("t", "ana", [it(1)], 0, 9))
    sm.add(SearchResults("t", "beto", [it(2)], 0, 1))      # sin huecos
    sm.add(SearchResults("t", "carl", [it(3)], 2, 5))      # con huecos y cola 5
    sm.add(SearchResults("t", "dani", [it(4)], 2, 0))      # con huecos y sin cola: el mejor
    sm.add(SearchResults("t", "eva", [it(5, key="tg-d2")], 3, 0))      # otro archivo
    sm.add(SearchResults("t", "fran", [it(6, size=999)], 3, 0))        # mismo key pero otro tamaño
    sm.add(SearchResults("t", "ana", [it(7)], 0, 9))                   # mismo usuario: no cuenta
    assert [u for u, _ in sm.alternatives(sm.rows[0])] == ["dani", "carl", "beto"]


def test_hits_de_deseos():
    from types import SimpleNamespace

    from tgshare.client.gui.models import WishHitsModel

    m = WishHitsModel()
    new = m.add(SimpleNamespace(query="jazz", user="ana", items=[
        {"path": "Mis/Audio/a.mp3", "size": 2048, "key": "k"}]))
    assert new[0].cells() == ["jazz", "ana", "Mis/Audio", "a.mp3", "2,0 KB"]


def test_modelo_de_chat():
    import time

    from tgshare.client.gui.models import ChatModel

    m = ChatModel("yo", clock=lambda: time.struct_time((2026, 1, 1, 9, 5, 0, 0, 1, 0)))
    r = m.on_users("Café", ["zoe", "Ana"])
    assert r.users == ["Ana", "zoe"] and m.current == "room:café"
    m.on_room_message("café", "Ana", "hola")  # no distingue mayúsculas
    assert r.lines[-1] == "[09:05] Ana: hola" and r.unread == 0  # es la conversación actual
    pm = m.on_pm("beto", "psst")
    assert pm.unread == 1 and pm.title == "@ beto" and r.title == "# Café"
    m.select("pm:beto")
    assert pm.unread == 0
    m.on_own_pm("beto", "hola")
    assert pm.lines[-1] == "[09:05] yo: hola"
    m.on_presence("Café", "carl", True)
    m.on_presence("Café", "Ana", False)
    assert r.users == ["carl", "zoe"]
    m.close("pm:beto")
    assert m.current == "room:café" and "pm:beto" not in m.convs


def test_transfer_style_y_mensajes_estructurados():
    import time

    from tgshare.client.gui.models import ChatModel, TransferRow

    up = TransferRow("up", 1, "ana", "a.mp3", 10, 5, "transferring")
    down = TransferRow("down", 2, "ana", "a.mp3", 10, 10, "done", mode="relay")
    assert up.style == ("go-up-symbolic", "info")
    assert down.style == ("emblem-ok-symbolic", "ok") and down.status_text.endswith("· relé")
    m = ChatModel("Bruno", clock=lambda: time.struct_time((2026, 1, 1, 9, 5, 0, 0, 1, 0)))
    c = m.on_room_message("Café", "bruno", "hola")
    c2 = m.on_room_message("Café", "Ana", "buenas")
    assert [x.kind for x in c2.msgs] == ["me", "other"] and c.msgs[0].stamp == "09:05"
    m.on_presence("Café", "Ana", True)
    assert c.msgs[-1].kind == "system" and "Ana entra" in c.msgs[-1].text


def test_red_en_transferencias_busquedas_y_chat():
    import time

    from tgshare.client.events import SearchResults, TransferUpdate
    from tgshare.client.gui.models import ChatModel, SearchModel, TransfersModel

    row, _ = TransfersModel().apply(TransferUpdate("down", 1_000_000_001, "bob", "a.mp3", 10, 5, "transferring",
                                                   net="slsk"))
    assert row.net == "slsk" and row.cells()[-1] == "Soulseek"
    m = SearchModel("slsk:7", "tema")
    [a] = m.add(SearchResults("slsk:7", "bob", [{"path": "x/a.mp3", "size": 5, "key": "k"}], 1, 0, net="slsk"))
    [b] = m.add(SearchResults("t", "carl", [{"path": "x/a.mp3", "size": 5, "key": "k"}], 1, 0))
    assert a.cells()[-1] == "Soulseek" and b.cells()[-1] == "ChiquiSeek"
    assert m.alternatives(a) == []  # la misma `key` en otra red no es una fuente alternativa

    c = ChatModel("yo", clock=lambda: time.struct_time((2026, 1, 1, 9, 5, 0, 0, 1, 0)), me_slsk="yo_slsk")
    p1 = c.on_pm("ana", "hola")
    p2 = c.on_pm("ana", "hey", net="slsk")  # «ana» en Soulseek es otra persona
    assert p1 is not p2 and p2.key == "slsk:pm:ana" and p2.title == "@ ana · Soulseek"
    assert c.on_own_pm("ana", "yo", net="slsk").msgs[-1].user == "yo_slsk"
    assert c.on_room_message("Rock", "yo_slsk", "eh", net="slsk").msgs[-1].kind == "me"
    assert c.on_room_message("Rock", "yo_slsk", "eh").msgs[-1].kind == "other"  # en tgshare ese nombre no soy yo
