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
    row, new = m.apply(TransferUpdate("down", 1, "ana", "a.mp3", 200, 50, "transferring", 2048.0))
    assert new and row.percent == 25 and row.can_pause and not row.can_resume
    assert row.cells()[5] == "Transfiriendo" and row.cells()[6] == "2,0 KB/s"
    row, new = m.apply(TransferUpdate("down", 1, "ana", "a.mp3", 200, 50, "paused"))
    assert not new and row.can_resume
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
    from tgshare.client.slsk.net import LoginRejected
    from tgshare.client.telegram.source import BadCode

    assert "incorrecta" in error_text(LoginRejected("INVALIDPASS"))
    assert "incorrecto" in error_text(BadCode())
    assert "Soulseek" in error_text(TimeoutError())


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
    down = TransferRow("down", 2, "ana", "a.mp3", 10, 10, "done")
    assert up.style == ("go-up-symbolic", "info")
    assert down.style == ("emblem-ok-symbolic", "ok") and down.status_text == "Completada"
    m = ChatModel("Bruno", clock=lambda: time.struct_time((2026, 1, 1, 9, 5, 0, 0, 1, 0)))
    c = m.on_room_message("Café", "bruno", "hola")
    c2 = m.on_room_message("Café", "Ana", "buenas")
    assert [x.kind for x in c2.msgs] == ["me", "other"] and c.msgs[0].stamp == "09:05"
    m.on_presence("Café", "Ana", True)
    assert c.msgs[-1].kind == "system" and "Ana entra" in c.msgs[-1].text


def test_red_en_transferencias_y_busquedas():
    from tgshare.client.events import SearchResults, TransferUpdate
    from tgshare.client.gui.models import SearchModel, TransfersModel

    row, _ = TransfersModel().apply(TransferUpdate("down", 1_000_000_001, "bob", "a.mp3", 10, 5, "transferring"))
    assert row.net == "slsk" and row.cells()[-1] == "Soulseek"
    m = SearchModel("slsk:7", "tema")
    [a] = m.add(SearchResults("slsk:7", "bob", [{"path": "x/a.mp3", "size": 5}], 1, 0))
    assert a.cells()[-1] == "Soulseek"


def test_limpiar_terminadas_incluye_las_fallidas():
    from tgshare.client.gui.models import TransfersModel

    m = TransfersModel()
    for i, st in enumerate(["transferring", "paused", "failed", "done", "cancelled"], start=1):
        m.apply(TransferUpdate("down", i, "bob", "a.mp3", 10, 5, st))
    assert sorted(r.state for r in m.finished()) == ["cancelled", "done", "failed"]
    m.clear_finished()
    assert sorted(r.state for r in m.rows.values()) == ["paused", "transferring"]


def test_arbol_de_busqueda_usuario_carpeta_archivo():
    from tgshare.client.events import SearchResults
    from tgshare.client.gui.models import SearchModel, collect_files, search_rows

    def it(path, size=1000):
        return {"net": "slsk", "id": "@@" + path, "path": path, "size": size, "kind": "audio", "dur": 60}

    m = SearchModel("slsk:1", "tema")
    m.add(SearchResults("slsk:1", "Bob", [it("Música/Rock/a.mp3"), it("Música/Rock/b.mp3"),
                                          it("Música/Jazz/c.mp3", 5000)], 2, 1))
    m.add(SearchResults("slsk:1", "ana", [it("Otra/d.mp3")], 0, 7))
    m.add(SearchResults("slsk:1", "bob", [it("Música/Rock/e.mp3")], 2, 1))  # mismo usuario: se agrupa

    root = m.tree()
    users = search_rows(root)
    assert [c[0] for _n, c in users] == ["ana", "Bob"]  # usuarios por nombre
    assert users[1][1] == ["Bob", "4 archivos", "", "", "2", "1"]
    bob = users[1][0]
    folders = search_rows(bob)
    assert [c[0] for _n, c in folders] == ["Música/Jazz", "Música/Rock"]
    assert folders[1][1][1] == "3 archivos"
    files = search_rows(folders[1][0])
    assert [c[0] for _n, c in files] == ["a.mp3", "b.mp3", "e.mp3"] and files[0][1][4:] == ["2", "1"]
    # descargar una carpeta o un usuario entero recoge sus archivos, cada uno con su usuario
    assert {i["_user"].casefold() for i in collect_files(folders[1][0])} == {"bob"}
    assert len(collect_files(bob)) == 4 and len(collect_files(root)) == 5
    m.min_size = 2000  # los filtros reducen el árbol
    assert [c[0] for _n, c in search_rows(m.tree())] == ["Bob"]


def test_arbol_de_busqueda_incremental():
    from tgshare.client.events import SearchResults
    from tgshare.client.gui.models import SearchModel, SearchNode, add_to_tree, search_cells

    def it(path):
        return {"net": "slsk", "id": "@@" + path, "path": path, "size": 10, "kind": "audio", "dur": 1}

    m, root = SearchModel("t", "q"), SearchNode("", level=-1)
    [a, b] = m.add(SearchResults("t", "Bob", [it("A/x.mp3"), it("A/y.mp3")], 1, 0))
    created, anc = add_to_tree(root, a)
    assert created == (root, root.children["bob"]) and [n.n for n in anc] == [1, 1]  # lo nuevo más alto: el usuario
    created, anc = add_to_tree(root, b)
    assert created[0].name == "A" and created[1].name == "y.mp3"  # carpeta ya existía: solo el archivo es nuevo
    assert search_cells(root.children["bob"])[1] == "2 archivos"
    assert add_to_tree(root, b) == (None, [])  # el mismo archivo otra vez: se ignora
    [c] = m.add(SearchResults("t", "Bob", [it("B/z.mp3")], 1, 0))
    created, _ = add_to_tree(root, c)
    assert created[0].name == "Bob" and created[1].name == "B"  # carpeta nueva bajo un usuario existente
    assert root.children["bob"].n == 3


def test_percent_text_decimal_and_upload_cancel():
    from tgshare.client.gui.models import TransfersModel

    m = TransfersModel()
    row, _ = m.apply(TransferUpdate("up", 7, "u", "f.m4a", 1000, 8, "transferring", 0.0, None))
    assert row.percent_text == "0,8 %" and row.can_cancel and not row.can_pause
    row, _ = m.apply(TransferUpdate("up", 7, "u", "f.m4a", 1000, 8, "failed", 0.0, None))
    assert not row.can_cancel


def test_chat_history_restores_private_conversations():
    import time

    from tgshare.client.gui.models import ChatModel

    m = ChatModel("yo", clock=lambda: time.struct_time((2026, 1, 1, 9, 5, 0, 0, 1, 0)))
    m.load_history([("bob", False, "2020-01-02T10:30:00+00:00", "hola"),
                    ("bob", True, "2020-01-02T10:31:00+00:00", "qué tal")])
    c = m.convs["pm:bob"]
    assert [(x.kind, x.user, x.text) for x in c.msgs] == [("other", "bob", "hola"), ("me", "yo", "qué tal")]
    assert c.unread == 0 and "/" in c.msgs[0].stamp


async def test_bridge_agrupa_eventos_por_clave():
    ui: queue.Queue = queue.Queue()
    bridge = AsyncBridge(ui.put)
    bridge.start()
    try:
        bus = EventBus()
        out: list[TransferUpdate] = []
        bridge.on_coalesced(bus, TransferUpdate, out.append, key=lambda e: (e.direction, e.id), interval=0.05)

        async def burst():
            for i in range(100):
                bus.emit(TransferUpdate("down", 1, "u", "a.mp3", 100, i, "transferring"))
            bus.emit(TransferUpdate("down", 2, "u", "b.mp3", 100, 5, "transferring"))
            bus.emit(TransferUpdate("down", 1, "u", "a.mp3", 100, 100, "done"))

        bridge.run_sync(burst())
        ui.get(timeout=2)()  # un solo post con todo el lote
        assert ui.empty()
        assert sorted((e.id, e.state) for e in out) == [(1, "done"), (2, "transferring")]
    finally:
        await asyncio.to_thread(bridge.stop)


def test_list_splice_toca_lo_minimo():
    from tgshare.client.gui.models import list_splice

    cases = [([], ["a"]), (["a", "c"], ["a", "b", "c"]), (["a", "b", "c"], ["a", "c"]), (["a", "a"], ["a"]),
             (["a"], ["a", "a"]), (["a", "b"], []), (["a", "b"], ["x", "y", "z"]), (["a"], ["a"])]
    for old, new in cases:
        pos, removed, added = list_splice(old, new)
        assert old[:pos] + added + old[pos + removed:] == new
    assert list_splice(["a", "c"], ["a", "b", "c"]) == (1, 0, ["b"])
    assert list_splice(["a", "b", "c"], ["a", "c"]) == (1, 1, [])


def test_total_de_mensajes_sigue_contando_al_recortar():
    from tgshare.client.gui.models import MAX_LINES, ChatModel

    m = ChatModel("yo")
    for i in range(MAX_LINES + 5):
        c = m.on_room_message("sala", "ana", str(i))
    assert c.total == MAX_LINES + 5 and len(c.msgs) == MAX_LINES
