"""Ventana principal: pestañas, barra de estado y avisos (PLAN.md 6.8)."""
from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from ...common.i18n import _, tn  # noqa: E402
from ..events import SharesChanged, SlskStatus, TelegramStatus  # noqa: E402
from .browse_tab import BrowseTab  # noqa: E402
from .chat_tab import ChatTab  # noqa: E402
from .context import GuiContext, error_text  # noqa: E402
from .search_tab import SearchTab  # noqa: E402
from .settings_dialog import SettingsDialog  # noqa: E402
from .shared_tab import SharedTab  # noqa: E402
from .style import StatusPill  # noqa: E402
from .transfers_tab import TransfersTab  # noqa: E402
from .wishlist_tab import WishlistTab  # noqa: E402
from .wizard import Wizard  # noqa: E402


def slsk_reason(reason: str) -> str:
    """Motivo de una desconexión de Soulseek (códigos internos → texto en el idioma activo)."""
    return {"desconectado": _("desconectado"), "login_err": _("acceso rechazado"),
            "kicked": _("sesión abierta en otro sitio")}.get(reason, reason)


def tg_text(state: str) -> str:
    """Texto de la píldora de estado de Telegram (se traduce al usarlo)."""
    return {"no_api": _("Telegram: sin configurar"), "need_login": _("Telegram: falta iniciar sesión"),
            "connected": _("Telegram: conectado"), "offline": _("Telegram: sin conexión")}.get(state, state)


def ctx_toast(ctx: GuiContext) -> Callable[[str], None]:
    """Los toasts se enganchan después de crear la ventana: se resuelve `ctx.toast` en el momento de usarlo."""
    return lambda msg: ctx.toast(msg)


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, ctx: GuiContext, can_hide: Callable[[], bool],
                 quit_: Callable[[], None]):
        super().__init__(application=app, default_width=1240, default_height=700, title="ChiquiSeek")
        self.ctx, self._can_hide, self._quit = ctx, can_hide, quit_
        self.overlay = Adw.ToastOverlay()
        ctx.toast = lambda msg: self.overlay.add_toast(Adw.Toast(title=msg, timeout=5))

        self.stack = Adw.ViewStack()
        self.browse = BrowseTab(ctx, lambda: self.stack.set_visible_child_name("browse"))
        self.chat = ChatTab(self, ctx, ctx_toast(ctx), lambda: self.stack.set_visible_child_name("chat"),
                         self.browse.open_user)
        self.search = SearchTab(self, ctx, self.browse.open_user, self.chat.open_pm)
        self.shared = SharedTab(self, ctx)
        self.transfers = TransfersTab(self, ctx, self.browse.open_user, self.chat.open_pm)
        self.wishes = WishlistTab(ctx, ctx_toast(ctx))
        for name, title, icon, w in [("search", _("Buscar"), "system-search-symbolic", self.search),
                                     ("shared", _("Compartidos"), "folder-symbolic", self.shared),
                                     ("browse", _("Explorar"), "avatar-default-symbolic", self.browse),
                                     ("transfers", _("Transferencias"), "folder-download-symbolic",
                                      self.transfers),
                                     ("wishes", _("Deseos"), "starred-symbolic", self.wishes),
                                     ("chat", _("Chat"), "user-available-symbolic", self.chat)]:
            self.stack.add_titled_with_icon(w, name, title, icon)

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        menu = Gio.Menu()
        menu.append(_("Ajustes"), "win.settings")
        menu.append(_("Cuenta y Telegram…"), "win.wizard")
        menu.append(_("Salir"), "win.quit")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu))
        self.slsk_l = StatusPill(_("Soulseek: desactivado"), "warn")
        self.tg_l = StatusPill(tg_text("no_api"), "warn")
        header.pack_end(self.tg_l)
        header.pack_end(self.slsk_l)
        for name, fn in [("settings", lambda *_: SettingsDialog(self, ctx).present()),
                         ("wizard", lambda *_: self.show_wizard("api")), ("quit", lambda *_: quit_())]:
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", fn)
            self.add_action(act)

        self.files_l = Gtk.Label(label=tn("{n} archivo compartido", "{n} archivos compartidos", 0))
        status = Gtk.Box(spacing=18, margin_start=12, margin_end=12, margin_top=4, margin_bottom=4)
        status.add_css_class("status-bar")
        for lbl in (self.files_l,):
            lbl.add_css_class("dim-label")
            status.append(lbl)

        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(self.stack)
        view.add_bottom_bar(status)
        self.overlay.set_child(view)
        self.set_content(self.overlay)

        ctx.on(SlskStatus, self._on_slsk)
        ctx.on(TelegramStatus, lambda e: self._set_tg(e.state))
        ctx.on_coalesced(SharesChanged, lambda _e: self._count_files(), key=lambda _e: None, interval=2.0)
        self._set_tg(ctx.app.tg_state)
        self._on_slsk(None)
        self._count_files()
        self.connect("close-request", self._on_close)

    # ───── estado ─────
    def _set_tg(self, state: str) -> None:
        level = {"connected": "ok", "offline": "err"}.get(state, "warn")
        self.tg_l.set_state(tg_text(state), level)

    def _on_slsk(self, e: SlskStatus | None) -> None:
        """`e` = None: lee el estado actual (los eventos pudieron emitirse antes de crear la ventana)."""
        app = self.ctx.app
        if e is None:
            e = SlskStatus(bool(app.slsk and app.slsk.connected), app.slsk.user if app.slsk else None)
        if e.connected:
            self.slsk_l.set_state(_("Soulseek: {user}", user=e.user), "ok")
            self.slsk_l.set_tooltip_text(_("Conectado a Soulseek como {user}", user=e.user))
        elif app.cfg.slsk_enabled or e.reason:
            self.slsk_l.set_state(_("Soulseek: desconectado") + (f" ({slsk_reason(e.reason)})" if e.reason else ""), "err")
        else:
            self.slsk_l.set_state(_("Soulseek: desactivado"), "warn")

    def _count_files(self) -> None:
        async def n() -> int:
            return (await self.ctx.app.status())["files"]

        self.ctx.run(n(), lambda c: self.files_l.set_text(
            tn("{n} archivo compartido", "{n} archivos compartidos", c)))

    def _on_close(self, _w) -> bool:
        if self._can_hide():
            self.set_visible(False)
            return True
        self._quit()
        return True

    # ───── asistente ─────
    def show_wizard(self, step: str, error: str | None = None) -> None:
        Wizard(self, self.ctx, step, self._after_wizard, error).present()

    def auto_login(self) -> None:
        """Entra en Soulseek con la contraseña recordada; si falla, el asistente explica por qué."""
        self.slsk_l.set_state(_("Soulseek: conectando…"), "warn")

        def fail(exc: BaseException) -> None:
            self._on_slsk(None)
            self.show_wizard("account", error_text(exc))

        self.ctx.run(self.ctx.app.connect_slsk(self.ctx.app.cfg.slsk_username, ""),
                     lambda _r: self._after_wizard(), fail)

    def _after_wizard(self) -> None:
        self.shared.refresh()
        self.wishes.refresh()
        self.ctx.toast(_("Conectado."))

    def first_step(self) -> str | None:
        """Primer paso del asistente que falta, o None si solo hay que entrar en la red."""
        return {"no_api": "api", "need_login": "qr"}.get(self.ctx.app.tg_state)
