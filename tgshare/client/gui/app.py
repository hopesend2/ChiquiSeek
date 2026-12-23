"""Arranque de la GUI: GTK4 + libadwaita, con el núcleo (`core.App`) en un hilo asyncio (PLAN.md 6.1)."""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sys
from pathlib import Path

from ...common.i18n import _, resolve_language, set_language
from ..config import Paths, load_config
from ..logs import setup_logging


def missing_gtk() -> str:
    """Aviso cuando falta GTK (se traduce al usarlo, no al importar)."""
    return (_("No se encontró GTK4 + libadwaita para Python (PyGObject).") + """

  Linux (Debian/Ubuntu):  sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
  Linux (Fedora):         sudo dnf install python3-gobject gtk4 libadwaita
  Windows:                """ + _("instala MSYS2 (https://www.msys2.org) y en la consola UCRT64:") + """
                            pacman -S mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-libadwaita \\
                                      mingw-w64-ucrt-x86_64-python-gobject
                          """ + _("o bien gvsbuild (https://github.com/wingtk/gvsbuild); y ejecuta tgshare con ese Python.")
            + "\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    pre = argparse.ArgumentParser(add_help=False)  # el idioma se fija antes de construir la ayuda
    pre.add_argument("--lang")
    set_language(resolve_language(pre.parse_known_args(argv)[0].lang))
    p = argparse.ArgumentParser(prog="tgshare-gui",
                                description=_("ChiquiSeek: comparte los archivos de tus chats."))
    p.add_argument("--data-dir", type=Path, help=_("directorio de datos (permite varias instancias)"))
    p.add_argument("--debug", action="store_true",
                   help=_("registro detallado (logs por área y trazado de métodos); también TGSHARE_DEBUG=1"))
    p.add_argument("--lang", choices=["es", "en"], help=_("idioma de la interfaz (también TGSHARE_LANG)"))
    return p.parse_args(argv)


def app_id_for(data_dir: Path | None) -> str:
    """Id de GApplication: uno por carpeta de datos, estable entre ejecuciones (`hash()` no lo es)."""
    if data_dir is None:
        return "io.github.tgshare"
    digest = hashlib.sha1(str(Path(data_dir).resolve()).encode("utf-8")).hexdigest()[:8]
    return f"io.github.tgshare.i{digest}"


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, GLib, Gtk
    except (ImportError, ValueError) as e:
        print(missing_gtk() + "\n" + _("Detalle: {error}", error=repr(e)), file=sys.stderr)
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
    debug = args.debug or os.environ.get("TGSHARE_DEBUG") == "1"
    # Los secretos se ocultan (SecretFilter) y las bibliotecas de red no bajan de INFO, incluso en DEBUG.
    setup_logging(paths.logs, level=logging.DEBUG if debug else logging.INFO,
                  console=sys.stderr is not None and not getattr(sys, "frozen", False))
    log = logging.getLogger("tgshare.gui")
    from .. import trace
    trace.install_excepthooks()
    n_traced = trace.trace_package("tgshare.client") if debug else 0  # el trazado solo bajo demanda
    log.info("=== ChiquiSeek GUI arrancando · python %s · frozen=%s · exe=%s", sys.version.split()[0],
             getattr(sys, "frozen", False), sys.executable)
    log.info("argv=%s · datos=%s · logs=%s · métodos trazados=%d", sys.argv, paths.data_dir, paths.logs, n_traced)
    log.info("GTK %s.%s.%s · libadwaita %s.%s.%s", Gtk.get_major_version(), Gtk.get_minor_version(),
             Gtk.get_micro_version(), Adw.get_major_version(), Adw.get_minor_version(), Adw.get_micro_version())
    cfg = load_config(paths)
    set_language(resolve_language(args.lang, cfg.language))
    log.info("config: slsk_enabled=%s slsk_username=%r api_id_set=%s",
             cfg.slsk_enabled, cfg.slsk_username, bool(cfg.api_id))

    def post(fn) -> None:
        GLib.idle_add(lambda: (fn(), GLib.SOURCE_REMOVE)[1])

    bridge = AsyncBridge(post)
    bridge.start()
    core = App(paths, cfg, default_source_factory)
    bridge.run_sync(core.start())
    ctx = GuiContext(core, bridge)

    gtk_app = Adw.Application(application_id=app_id_for(args.data_dir))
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
        step = win.first_step()
        if step is None and core.can_auto_login():
            win.auto_login()
        elif step is not None or core.slsk is None:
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
