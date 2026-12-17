"""Prueba de humo MANUAL de la GUI (necesita GTK4 + libadwaita; no corre en el CI).

Terminal 1:  tgshare-hub --port 8799 --db hub.db        (con argon2 instalado)
Terminal 2:  python tests/gui_smoke.py [--show]          (con el Python que tenga PyGObject)

Una instancia «alicia» (solo núcleo) comparte 3 archivos falsos; la GUI de «bruno» busca, descarga y abre
los diálogos. Sale con código 0 si todo funcionó. Con --show deja la ventana abierta al terminar.
"""
from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib  # noqa: E402

from tgshare.client.config import Config, Paths  # noqa: E402
from tgshare.client.core import App  # noqa: E402
from tgshare.client.gui import style  # noqa: E402
from tgshare.client.gui.bridge import AsyncBridge  # noqa: E402
from tgshare.client.gui.chat_selector import ChatSelector  # noqa: E402
from tgshare.client.gui.context import GuiContext  # noqa: E402
from tgshare.client.gui.main_window import MainWindow  # noqa: E402
from tgshare.client.gui.settings_dialog import SettingsDialog  # noqa: E402
from tgshare.client.gui.wizard import Wizard  # noqa: E402
from tgshare.client.telegram.fake_source import FakeTelegramSource, make_file  # noqa: E402
from tgshare.client.telegram.source import TgChat  # noqa: E402

CHAT = TgChat(-1001, "Música", "channel", False, 3)
HUB = "ws://127.0.0.1:8799"
SHOW = "--show" in sys.argv
SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, info: str = "") -> None:
    results.append((name, ok, info))
    print(("OK   " if ok else "FALLO"), name, info, flush=True)


def shot(widget, name: str) -> None:
    """Captura `widget` a PNG con el renderizador de GTK (no depende de la pantalla)."""
    import gi
    gi.require_version("Graphene", "1.0")
    from gi.repository import Gdk, Graphene, Gtk
    w, h = widget.get_width(), widget.get_height()
    if not w or not h:
        print("sin tamaño:", name)
        return
    snap = Gtk.Snapshot()
    Gdk.Paintable.snapshot(Gtk.WidgetPaintable.new(widget), snap, w, h)
    node = snap.to_node()
    native = widget.get_native()
    tex = native.get_renderer().render_texture(node, Graphene.Rect().init(0, 0, w, h))
    SHOTS.mkdir(parents=True, exist_ok=True)
    tex.save_to_png(str(SHOTS / f"{name}.png"))
    print("captura", name, w, h, flush=True)


def post(fn) -> None:
    GLib.idle_add(lambda: (fn(), GLib.SOURCE_REMOVE)[1])


def make_core(root: Path, name: str, files) -> App:
    src = FakeTelegramSource([CHAT], [make_file(-1001, i + 1, "audio", name=n, size=s, duration=60)
                                      for i, (n, s) in enumerate(files)], authorized=True)
    return App(Paths(root / name), Config(api_id=1, api_hash="h", hub_url=HUB, upnp=False), lambda *_: src)


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="tgshare-smoke-"))
    bridge = AsyncBridge(post)
    bridge.start()
    alicia = make_core(root, "alicia", [("tema uno.mp3", 700_000), ("tema dos.mp3", 40_000), ("otro.mp3", 10)])
    bruno = make_core(root, "bruno", [])
    bridge.run_sync(alicia.start())
    bridge.run_sync(bruno.start())

    folder = root / "carpeta_local" / "Rock"
    folder.mkdir(parents=True)
    (folder / "tema local.mp3").write_bytes(b"l" * 20_000)

    async def setup_alicia() -> None:
        await alicia.connect_hub("alicia", "secreto1", register=True)
        await alicia.list_chats()
        await alicia.apply_selection({CHAT.chat_id: (True, "Mi música", None)})
        await alicia.add_local_folder(root / "carpeta_local", alias="Disco duro")
        for _ in range(100):
            if (await alicia.status())["files"] == 4:
                return
            await asyncio.sleep(0.05)

    bridge.run_sync(setup_alicia(), 30)
    check("alicia comparte 3 de Telegram + 1 de carpeta local", bridge.run_sync(alicia.status())["files"] == 4)
    bridge.run_sync(bruno.connect_hub("bruno", "secreto1", register=True))

    app = Adw.Application(application_id="io.github.tgshare.smoke")
    ctx = GuiContext(bruno, bridge)

    def activate(a: Adw.Application) -> None:
        style.install()
        win = MainWindow(a, ctx, lambda: False, a.quit)
        win.present()
        # 1. búsqueda
        win.search.entry.set_text("tema")
        win.search.search()

        def after_search() -> None:
            views = list(win.search.views.values())
            n = views[0].table.store.get_n_items() if views else -1
            check("la búsqueda muestra 3 resultados (2 Telegram + 1 carpeta local)", n == 3, f"filas={n}")
            if n > 0:
                win.search.download([views[0].table.store.get_item(0).data], views[0].model)
            win.stack.set_visible_child_name("transfers")

        def after_download() -> None:
            rows = win.transfers.table.store.get_n_items()
            done = [r.data for r in map(win.transfers.table.store.get_item, range(rows))]
            check("la descarga aparece en Transferencias", rows == 1, f"filas={rows}")
            check("la descarga termina", bool(done) and done[0].state == "done",
                  done[0].state if done else "")
            files = list((root / "bruno" / "downloads").rglob("*.mp3"))
            check("el archivo está en disco", len(files) == 1, str(files))
            # 2. explorar a alicia
            win.browse.open_user("alicia")

        def after_browse() -> None:
            n = win.browse.table.store.get_n_items()
            check("explorar muestra el árbol de alicia", n == 2, f"raíz={n}")  # Mi música + Disco duro
            win.chat.join_room("Café")
            win.wishes.entry.set_text("tema")
            win.wishes._add()
            bridge.submit(alicia.send_pm("bruno", "hola desde alicia"))
            bridge.submit(alicia.join_room("Café"))
            # 3. diálogos
            sel = ChatSelector(win, ctx)
            sel.present()
            st = SettingsDialog(win, ctx)
            st.present()
            wiz = Wizard(win, ctx, "account", lambda: None)
            wiz.present()
            win.shared.refresh()
            if SHOTS:
                shots_run(win, sel, st, wiz)

        def shots_run(win, sel, st, wiz) -> None:
            steps = []
            for pg in ("api", "qr", "phone", "code", "password", "account"):
                steps.append(lambda pg=pg: (wiz.stack.set_visible_child_name(pg), None)[1])
                steps.append(lambda pg=pg: shot(wiz, f"wizard-{pg}"))
            steps.append(lambda: shot(sel, "chat-selector"))
            steps.append(lambda: shot(st, "ajustes-general"))
            for pn in ("Transferencias", "Usuarios"):
                steps.append(lambda pn=pn: _pref_page(st, pn))
                steps.append(lambda pn=pn: shot(st, "ajustes-" + pn.lower()))
            steps.append(lambda: (sel.close(), st.close(), wiz.close(), None)[3])
            def demo_chat() -> None:
                win.chat.model.on_own_pm("alicia", "Hola, ¿tienes el disco completo?")
                win.chat.model.on_pm("alicia", "Sí, te lo paso cuando quieras.")
                win.chat.model.select("pm:alicia")
                win.chat._rebuild()

            steps.append(demo_chat)
            for name in ("search", "shared", "browse", "transfers", "wishes", "chat"):
                steps.append(lambda n=name: win.stack.set_visible_child_name(n))
                steps.append(lambda n=name: shot(win, "main-" + n))
            for i, fn in enumerate(steps):
                GLib.timeout_add(2500 + 600 * i, lambda f=fn: (f(), GLib.SOURCE_REMOVE)[1])

        def _pref_page(st, title) -> None:
            st.set_visible_page_name(title.lower())

        def after_chat() -> None:
            win.wishes._run_now()

        def finish() -> None:
            convs = set(win.chat.model.convs)
            check("chat: sala y mensaje privado abiertos", {"room:café", "pm:alicia"} <= convs, str(convs))
            pm = win.chat.model.convs.get("pm:alicia")
            check("chat: el mensaje privado llegó", bool(pm and any("hola desde" in x for x in pm.lines)))
            check("deseos: aparecen resultados", win.wishes.table.store.get_n_items() >= 1,
                  f"filas={win.wishes.table.store.get_n_items()}")
            if not SHOW:
                a.quit()

        for delay, fn in ((2500, after_search), (6000, after_download), (7500, after_browse), (9500, after_chat),
                          (14500 if not SHOTS else 40000, finish)):
            GLib.timeout_add(delay, lambda f=fn: (f(), GLib.SOURCE_REMOVE)[1])

    app.connect("activate", activate)
    app.run([])
    bridge.run_sync(bruno.stop())
    bridge.run_sync(alicia.stop())
    bridge.stop()
    shutil.rmtree(root, ignore_errors=True)
    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} comprobaciones correctas")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
