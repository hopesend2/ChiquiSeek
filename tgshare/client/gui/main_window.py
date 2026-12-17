"""Ventana principal: pestañas, barra de estado y avisos (PLAN.md 6.8)."""
from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from ..events import HubStatus, PortStatus, SharesChanged, TelegramStatus  # noqa: E402
from .browse_tab import BrowseTab  # noqa: E402
from .chat_tab import ChatTab  # noqa: E402
from .context import GuiContext  # noqa: E402
from .search_tab import SearchTab  # noqa: E402
from .settings_dialog import SettingsDialog  # noqa: E402
from .shared_tab import SharedTab  # noqa: E402
from .transfers_tab import TransfersTab  # noqa: E402
from .wishlist_tab import WishlistTab  # noqa: E402
from .wizard import Wizard  # noqa: E402

TG_TEXT = {"no_api": "Telegram: sin configurar", "need_login": "Telegram: falta iniciar sesión",
           "connected": "Telegram: conectado", "offline": "Telegram: sin conexión"}
PORT_TEXT = {"upnp": "Puerto: abierto (UPnP)", "failed": "Puerto: cerrado (sin UPnP)",
             "disabled": "Puerto: UPnP desactivado", "no_listener": "Puerto: sin escucha"}


def ctx_toast(ctx: GuiContext) -> Callable[[str], None]:
    """Los toasts se enganchan después de crear la ventana: se resuelve `ctx.toast` en el momento de usarlo."""
    return lambda msg: ctx.toast(msg)


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, ctx: GuiContext, can_hide: Callable[[], bool],
                 quit_: Callable[[], None]):
        super().__init__(application=app, default_width=1100, default_height=700, title="tgshare")
        self.ctx, self._can_hide, self._quit = ctx, can_hide, quit_
        self.overlay = Adw.ToastOverlay()
        ctx.toast = lambda msg: self.overlay.add_toast(Adw.Toast(title=msg, timeout=5))

        self.stack = Adw.ViewStack()
        self.browse = BrowseTab(ctx, lambda: self.stack.set_visible_child_name("browse"))
        self.chat = ChatTab(self, ctx, ctx_toast(ctx), lambda: self.stack.set_visible_child_name("chat"))
        self.search = SearchTab(self, ctx, self.browse.open_user, self.chat.open_pm)
        self.shared = SharedTab(self, ctx)
        self.transfers = TransfersTab(self, ctx)
        self.wishes = WishlistTab(ctx, ctx_toast(ctx))
        for name, title, icon, w in [("search", "Buscar", "system-search-symbolic", self.search),
                                     ("shared", "Compartidos", "folder-symbolic", self.shared),
                                     ("browse", "Explorar", "avatar-default-symbolic", self.browse),
                                     ("transfers", "Transferencias", "folder-download-symbolic", self.transfers),
                                     ("wishes", "Deseos", "starred-symbolic", self.wishes),
                                     ("chat", "Chat", "user-available-symbolic", self.chat)]:
            self.stack.add_titled_with_icon(w, name, title, icon)

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        menu = Gio.Menu()
        menu.append("Ajustes", "win.settings")
        menu.append("Cuenta y Telegram…", "win.wizard")
        menu.append("Salir", "win.quit")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu))
        for name, fn in [("settings", lambda *_: SettingsDialog(self, ctx).present()),
                         ("wizard", lambda *_: self.show_wizard("api")), ("quit", lambda *_: quit_())]:
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", fn)
            self.add_action(act)

        self.hub_l, self.tg_l = Gtk.Label(label="Hub: desconectado"), Gtk.Label(label=TG_TEXT["no_api"])
        self.port_l, self.files_l = Gtk.Label(label="Puerto: …"), Gtk.Label(label="0 archivos compartidos")
        status = Gtk.Box(spacing=18, margin_start=12, margin_end=12, margin_top=4, margin_bottom=4)
        for lbl in (self.hub_l, self.tg_l, self.port_l, self.files_l):
            lbl.add_css_class("dim-label")
            status.append(lbl)

        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(self.stack)
        view.add_bottom_bar(status)
        self.overlay.set_child(view)
        self.set_content(self.overlay)

        ctx.on(HubStatus, self._on_hub)
        ctx.on(TelegramStatus, lambda e: self.tg_l.set_text(TG_TEXT.get(e.state, e.state)))
        ctx.on(PortStatus, lambda e: self.port_l.set_text(
            PORT_TEXT.get(e.status, e.status) + (f" {e.port}" if e.port else "")))
        ctx.on(SharesChanged, lambda _e: self._count_files())
        self.tg_l.set_text(TG_TEXT[ctx.app.tg_state])
        self._count_files()
        self.connect("close-request", self._on_close)

    # ───── estado ─────
    def _on_hub(self, e: HubStatus) -> None:
        if e.connected:
            self.hub_l.set_text(f"Hub: conectado como {e.user}")
        else:
            self.hub_l.set_text("Hub: desconectado" + (f" ({e.reason})" if e.reason else ""))

    def _count_files(self) -> None:
        async def n() -> int:
            return (await self.ctx.app.status())["files"]

        self.ctx.run(n(), lambda c: self.files_l.set_text(f"{c} archivos compartidos"))

    def _on_close(self, _w) -> bool:
        if self._can_hide():
            self.set_visible(False)
            return True
        self._quit()
        return True

    # ───── asistente ─────
    def show_wizard(self, step: str) -> None:
        Wizard(self, self.ctx, step, self._after_wizard).present()

    def _after_wizard(self) -> None:
        self.transfers.load_existing()
        self.shared.refresh()
        self.wishes.refresh()
        self.ctx.toast("Conectado a la red tgshare.")

    def first_step(self) -> str | None:
        """Primer paso del asistente que falta, o None si solo hay que entrar en la red."""
        return {"no_api": "api", "need_login": "phone"}.get(self.ctx.app.tg_state)
