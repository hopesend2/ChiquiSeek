"""Sistema visual «papel» (docs/tgshare/tgshare): paleta clara/oscura y CSS de GTK.

Los valores salen de docs/tgshare/tgshare/tokens.json. GTK CSS no tiene `var()`, así que se generan
las reglas con la paleta del tema activo y se recargan al cambiar entre claro y oscuro.
"""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

LIGHT = {"bg0": "#fbf9f4", "bg1": "#f6f3ec", "bg2": "#ece7dc", "line": "#d9d2c4", "ink": "#1f2a2e",
         "muted": "#55626a", "accent": "#a8482a", "on_accent": "#ffffff", "soft": "#f3dcd0",
         "success": "#22663d", "warning": "#8a5a00", "error": "#a32424", "info": "#2f5d7c"}
DARK = {"bg0": "#232a2e", "bg1": "#1c2124", "bg2": "#14181a", "line": "#3a4348", "ink": "#ece7df",
        "muted": "#a3adb2", "accent": "#f5b894", "on_accent": "#1c2124", "soft": "#3a2e28",
        "success": "#7fd19b", "warning": "#f2c46d", "error": "#f08a8a", "info": "#8cc4e6"}

CSS = """
window.background, .background { background-color: %(bg1)s; color: %(ink)s; }
headerbar { background: %(bg0)s; color: %(ink)s; border-bottom: 1px solid %(line)s; box-shadow: none; }
.dim-label { color: %(muted)s; opacity: 1; }
.heading, .title-2 { color: %(ink)s; font-weight: 700; }
.error { color: %(error)s; }

button { border-radius: 6px; background: %(bg0)s; color: %(ink)s; border: 1px solid %(line)s; box-shadow: none; }
button:hover { background: %(soft)s; }
button.flat { background: transparent; border-color: transparent; }
button.flat:hover { background: %(soft)s; }
button.suggested-action { background: %(accent)s; color: %(on_accent)s; border-color: %(accent)s; font-weight: 700; }
button.suggested-action:hover { background: %(accent)s; opacity: 0.9; }
entry, searchentry, .card, text { border-radius: 6px; }
entry, searchentry { background: %(bg0)s; color: %(ink)s; border: 1px solid %(line)s; box-shadow: none; }
button:focus-visible, switch:focus-visible, tab:focus-visible { outline: 2px solid %(accent)s; outline-offset: 1px; }
entry:focus-within, searchentry:focus-within { border-color: %(accent)s; }
entry, entry text, searchentry, searchentry text, row.entry, row.entry *, row.entry:focus-within { outline: none; }

viewswitcher button { background: transparent; border-color: transparent; color: %(ink)s; opacity: 1; }
viewswitcher button:checked { background: %(accent)s; color: %(on_accent)s; font-weight: 700; }
tabbar, tabbar box { background: %(bg1)s; }
tabbar tab { border-radius: 6px; }
tabbar tab:selected { background: %(soft)s; }

columnview.data-table { background: %(bg0)s; color: %(ink)s; border: 1px solid %(line)s; border-radius: 10px; font-size: 13px; }
columnview.data-table > listview > row { min-height: 28px; border-bottom: 1px solid %(line)s; }
columnview.data-table > listview > row:selected { background: %(soft)s; color: %(ink)s; }
columnview.data-table > header > button { background: %(bg0)s; color: %(muted)s; font-weight: 400; font-size: 12px;
  border: none; border-bottom: 1px solid %(line)s; border-radius: 0; }

list.boxed-list, .boxed-list { background: %(bg0)s; border: 1px solid %(line)s; border-radius: 10px; }
list.boxed-list > row { background: transparent; }
list.navigation-sidebar, .navigation-sidebar { background: %(bg2)s; }
.navigation-sidebar row:selected { background: %(soft)s; color: %(ink)s; border-radius: 6px; }
textview, textview text { background: %(bg0)s; color: %(ink)s; }
list.boxed-list, scrolledwindow > listview, scrolledwindow > list { background: %(bg0)s; color: %(ink)s; }
progressbar progress { background: %(accent)s; border-radius: 6px; }
progressbar trough { background: %(bg2)s; border-radius: 6px; min-height: 6px; }
progressbar.xfer-live progress { background: %(accent)s; }
progressbar.xfer-live trough { min-height: 10px; }
label.xfer-live { font-weight: bold; }
toast { border-radius: 10px; }

.status-pill { background: %(bg2)s; color: %(ink)s; border-radius: 999px; padding: 3px 10px; font-size: 12px; }
.status-pill label.dot { font-size: 14px; }
.status-pill.ok label.dot { color: %(success)s; }
.status-pill.warn label.dot { color: %(warning)s; }
.status-pill.err label.dot { color: %(error)s; }
window:backdrop button, window:backdrop label, window:backdrop image, window:backdrop headerbar { opacity: 1; filter: none; }
scrolledwindow > viewport > list:not(.navigation-sidebar) { background: transparent; color: %(ink)s; }
.caption { font-size: 12px; color: %(muted)s; }
.figure { font-family: "Cascadia Mono", "Adwaita Mono", Consolas, monospace; font-size: 13px; }
.state-ok { color: %(success)s; }
.state-warn { color: %(warning)s; }
.state-err { color: %(error)s; }
.state-info { color: %(info)s; }
.state-muted { color: %(muted)s; }
.chat-view { background: %(bg1)s; }
.bubble { border-radius: 10px; padding: 6px 10px; border: 1px solid %(line)s; }
.bubble-other { background: %(bg0)s; }
.bubble-me { background: %(soft)s; border-color: %(soft)s; }
.bubble .heading { font-size: 13px; }
.avatar { background: %(soft)s; color: %(ink)s; border-radius: 999px; font-size: 11px; font-weight: 700; }
.bubble-me .avatar { background: %(accent)s; color: %(on_accent)s; }
.chat-system { color: %(muted)s; font-size: 12px; }
.status-bar { background: %(bg2)s; color: %(muted)s; font-size: 12px; border-top: 1px solid %(line)s; }
"""

_state: dict = {}


def css(dark: bool) -> str:
    return CSS % (DARK if dark else LIGHT)


def install() -> None:
    """Carga la hoja de estilos para toda la aplicación y la regenera al cambiar de tema."""
    display = Gdk.Display.get_default()
    if display is None or "provider" in _state:
        return
    provider = Gtk.CssProvider()
    _state["provider"] = provider
    manager = Adw.StyleManager.get_default()

    def load(*_a) -> None:
        provider.load_from_string(css(manager.get_dark()))

    load()
    manager.connect("notify::dark", load)
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


class StatusPill(Gtk.Box):
    """Indicador de estado: punto de color + texto (el color nunca es el único canal)."""

    def __init__(self, text: str = "", level: str = "warn"):
        super().__init__(spacing=6, valign=Gtk.Align.CENTER)
        self.add_css_class("status-pill")
        self._dot = Gtk.Label(label="●", css_classes=["dot"])
        self._text = Gtk.Label(label=text)
        self.append(self._dot)
        self.append(self._text)
        self._level = ""
        self.set_state(text, level)

    def set_state(self, text: str, level: str) -> None:
        self._text.set_text(text)
        if self._level:
            self.remove_css_class(self._level)
        self._level = level
        self.add_css_class(level)

    def set_text(self, text: str, level: str | None = None) -> None:
        self.set_state(text, level or self._level)
