"""Arranque de la GUI: GTK4 + libadwaita, con el núcleo (`core.App`) en un hilo asyncio (PLAN.md 6.1)."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from ..config import Paths, load_config
from ..logs import setup_logging

MISSING_GTK = """No se encontró GTK4 + libadwaita para Python (PyGObject).

  Linux (Debian/Ubuntu):  sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
  Linux (Fedora):         sudo dnf install python3-gobject gtk4 libadwaita
  Windows:                instala MSYS2 (https://www.msys2.org) y en la consola UCRT64:
                            pacman -S mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-libadwaita \\
                                      mingw-w64-ucrt-x86_64-python-gobject
                          o bien gvsbuild (https://github.com/wingtk/gvsbuild); y ejecuta tgshare con ese Python.
"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="tgshare-gui", description="ChiquiSeek: comparte los archivos de tus chats.")
    p.add_argument("--data-dir", type=Path, help="directorio de datos (permite varias instancias)")
    p.add_argument("--hub", help="URL del hub (sustituye a la de la configuración)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, GLib, Gtk
    except (ImportError, ValueError) as e:
        print(MISSING_GTK + f"\nDetalle: {e!r}", file=sys.stderr)
        return 2

    from ..cli import default_source_factory
    from ..core import App
    from . import style
    from .bridge import AsyncBridge
    from .context import GuiContext
    from .main_window import MainWindow
    from .tray import try_make_tray

    paths = Paths(args.data_dir)
    paths.ensure()
    # DEBUG: la app se está depurando. Los secretos se ocultan (SecretFilter) y las bibliotecas de red no bajan de INFO.
    setup_logging(paths.logs, level=logging.DEBUG, console=sys.stderr is not None and not getattr(sys, "frozen", False))
    log = logging.getLogger("tgshare.gui")
    from .. import trace
    trace.install_excepthooks()
    n_traced = trace.trace_package("tgshare.client")
    log.info("=== ChiquiSeek GUI arrancando · python %s · frozen=%s · exe=%s", sys.version.split()[0],
             getattr(sys, "frozen", False), sys.executable)
    log.info("argv=%s · datos=%s · logs=%s · métodos trazados=%d", sys.argv, paths.data_dir, paths.logs, n_traced)
    log.info("GTK %s.%s.%s · libadwaita %s.%s.%s", Gtk.get_major_version(), Gtk.get_minor_version(),
             Gtk.get_micro_version(), Adw.get_major_version(), Adw.get_minor_version(), Adw.get_micro_version())
    cfg = load_config(paths)
    log.info("config: hub_url=%r username=%r slsk_enabled=%s slsk_username=%r api_id_set=%s",
             cfg.hub_url, cfg.username, cfg.slsk_enabled, getattr(cfg, "slsk_username", ""), bool(cfg.api_id))
    if args.hub:
        cfg.hub_url = args.hub

    def post(fn) -> None:
        GLib.idle_add(lambda: (fn(), GLib.SOURCE_REMOVE)[1])

    bridge = AsyncBridge(post)
    bridge.start()
    core = App(paths, cfg, default_source_factory)
    bridge.run_sync(core.start())
    ctx = GuiContext(core, bridge)

    gtk_app = Adw.Application(application_id="io.github.tgshare" + (f".i{abs(hash(str(paths.data_dir))) % 10**6}"
                                                                    if args.data_dir else ""))
    state: dict = {"tray": None, "win": None, "quitting": False}

    def quit_() -> None:
        state["quitting"] = True
        if state["tray"]:
            state["tray"].stop()
        win = state["win"]
        if win is not None:
            win.destroy()
        gtk_app.quit()

    def activate(app: Adw.Application) -> None:
        win = state["win"]
        if win is not None:  # segunda activación: traer la ventana
            win.set_visible(True)
            win.present()
            return
        style.install()
        win = MainWindow(app, ctx, lambda: state["tray"] is not None and not state["quitting"], quit_)
        state["win"] = win
        state["tray"] = try_make_tray(post, lambda: (win.set_visible(True), win.present()), quit_)
        if state["tray"]:
            state["tray"].start()
        win.present()
        win.transfers.load_existing()
        step = win.first_step()
        if step is not None or core.hub is None:
            win.show_wizard(step or "account")

    gtk_app.connect("activate", activate)
    gtk_app.connect("shutdown", lambda _a: log.info("GTK shutdown"))
    try:
        code = gtk_app.run([sys.argv[0]])
    finally:
        try:
            bridge.run_sync(core.stop(), timeout=15)
        except Exception:
            logging.getLogger(__name__).exception("al cerrar")
        bridge.stop()
    log.info("=== ChiquiSeek GUI terminado (código %s)", code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
