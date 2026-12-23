"""Ajustes (PLAN.md 6.8). Se guardan al cerrar la ventana."""
from __future__ import annotations

from dataclasses import replace

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ...common.i18n import _  # noqa: E402
from .. import credentials  # noqa: E402
from .context import GuiContext, error_text  # noqa: E402
from .widgets import ask_slsk_warning, error_label, pick_folder, show_error, slsk_warning  # noqa: E402

LANGUAGES = ["auto", "es", "en"]  # en el mismo orden que el selector


def _spin(title: str, value: int, lo: int, hi: int, subtitle: str = "") -> Adw.SpinRow:
    row = Adw.SpinRow.new_with_range(lo, hi, 1)
    row.set_title(title)
    row.set_subtitle(subtitle)
    row.set_value(value)
    return row


class SettingsDialog(Adw.PreferencesWindow):
    def __init__(self, parent: Gtk.Window, ctx: GuiContext):
        super().__init__(transient_for=parent, modal=True, title=_("Ajustes"), default_width=560, default_height=640)
        self.ctx = ctx
        cfg = ctx.app.cfg
        self.original = replace(cfg)

        page = Adw.PreferencesPage(title=_("General"), icon_name="preferences-system-symbolic")
        g = Adw.PreferencesGroup(title=_("Descargas"))
        self.dl_dir = Adw.EntryRow(title=_("Carpeta de descargas"))
        self.dl_dir.set_text(str(ctx.app.paths.download_dir(cfg)))
        pick = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"])
        pick.connect("clicked", lambda _b: pick_folder(self, _("Carpeta de descargas"), self.dl_dir.set_text))
        self.dl_dir.add_suffix(pick)
        g.add(self.dl_dir)
        page.add(g)

        g = Adw.PreferencesGroup(title=_("Red"),
                                description=_("El cambio de UPnP se aplica al reiniciar ChiquiSeek."))
        self.upnp = Adw.SwitchRow(title=_("Abrir el puerto de Soulseek con UPnP"),
                                  subtitle=_("Permite que otros se conecten directamente a ti"))
        self.upnp.set_active(cfg.upnp)
        g.add(self.upnp)
        page.add(g)
        g = Adw.PreferencesGroup(title=_("Idioma"))
        self.lang = Adw.ComboRow(title=_("Idioma de la interfaz"),
                                 subtitle=_("El cambio se aplica al reiniciar la aplicación"))
        # los nombres de idioma van siempre en su propio idioma
        self.lang.set_model(Gtk.StringList.new([_("Automático"), "Español", "English"]))
        self.lang.set_selected(LANGUAGES.index(cfg.language) if cfg.language in LANGUAGES else 0)
        g.add(self.lang)
        page.add(g)
        self.add(page)

        page = Adw.PreferencesPage(name="soulseek", title=_("Soulseek"), icon_name="network-workgroup-symbolic")
        g = Adw.PreferencesGroup(
            title=_("Red Soulseek"),
            description=slsk_warning())
        self.slsk_on = Adw.SwitchRow(title=_("Usar la red Soulseek"),
                                    subtitle=_("Busca, explora y comparte también allí"))
        self.slsk_on.set_active(cfg.slsk_enabled)
        self.slsk_user = Adw.EntryRow(title=_("Usuario de Soulseek"))
        self.slsk_user.set_text(cfg.slsk_username)
        self.slsk_pw = Adw.PasswordEntryRow(title=_("Contraseña de Soulseek"))
        self.slsk_remember = Adw.SwitchRow(
            title=_("Recordar la contraseña y entrar al abrir"),
            subtitle=_("Se guarda cifrada en este equipo") if credentials.available()
            else _("Solo disponible en Windows"), sensitive=credentials.available())
        self.slsk_remember.set_active(cfg.slsk_remember and credentials.available())
        self.slsk_port = _spin(_("Puerto de escucha de Soulseek"), cfg.slsk_port, 0, 65535,
                               _("0 = elegir uno libre la primera vez. Cambiarlo exige reiniciar"))
        self.slsk_session = Adw.ActionRow(title=_("Sesión"))
        self.slsk_btn = Gtk.Button(valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        self.slsk_btn.connect("clicked", lambda _b: self._slsk_toggle())
        self.slsk_session.add_suffix(self.slsk_btn)
        self.slsk_err = error_label()
        for w in (self.slsk_on, self.slsk_user, self.slsk_pw, self.slsk_remember, self.slsk_port, self.slsk_session):
            g.add(w)
        g.add(self.slsk_err)
        page.add(g)
        self.add(page)
        self._slsk_refresh()

        page = Adw.PreferencesPage(name="transferencias", title=_("Transferencias"),
                                  icon_name="network-transmit-receive-symbolic")
        g = Adw.PreferencesGroup(title=_("Límites"))
        self.up_slots = _spin(_("Subidas simultáneas"), cfg.max_uploads, 1, 20)
        self.up_speed = _spin(_("Velocidad máxima de subida (KB/s)"), cfg.upload_speed_kbps, 0, 10_000_000,
                             _("0 = sin límite"))
        self.down_speed = _spin(_("Velocidad máxima de bajada (KB/s)"), cfg.download_speed_kbps, 0, 10_000_000,
                                _("0 = sin límite"))
        self.daily = _spin(_("Límite diario de Telegram (GB)"), cfg.tg_daily_limit_gb, 1, 1000,
                           _("Lo que tu cuenta descarga de Telegram para otros"))
        self.cache = _spin(_("Tamaño de la caché (GB)"), cfg.cache_max_gb, 1, 1000)
        self.wish_every = _spin(_("Repetir la lista de deseos cada (minutos)"), cfg.wish_interval_min, 5, 1440)
        for w in (self.up_slots, self.up_speed, self.down_speed, self.daily, self.cache,
                  self.wish_every):
            g.add(w)
        page.add(g)
        self.add(page)

        page = Adw.PreferencesPage(name="usuarios", title=_("Usuarios"), icon_name="system-users-symbolic")
        self.ignored_group = Adw.PreferencesGroup(
            title=_("Usuarios ignorados"),
            description=_("No verás sus resultados ni descargarás de ellos."))
        page.add(self.ignored_group)
        self.add(page)
        self._ignored_rows: list[Adw.ActionRow] = []
        ctx.run(ctx.app.db.list_ignored(), self._show_ignored)
        self.connect("close-request", self._on_close)

    # ───── Soulseek ─────
    def _slsk_refresh(self) -> None:
        net = self.ctx.app.slsk
        on = net is not None and net.connected
        self.slsk_session.set_subtitle(_("Conectado como {user}", user=net.user) if on else _("Desconectado"))
        self.slsk_btn.set_label(_("Desconectar") if on else _("Conectar"))
        self.slsk_btn.remove_css_class("destructive-action" if not on else "suggested-action")
        self.slsk_btn.add_css_class("suggested-action" if not on else "destructive-action")

    def _slsk_toggle(self) -> None:
        app = self.ctx.app
        show_error(self.slsk_err, None)
        if app.slsk is not None:
            return self.ctx.run(app.disconnect_slsk(), lambda _r: self._slsk_refresh())
        user, pw = self.slsk_user.get_text().strip(), self.slsk_pw.get_text()
        if not user or not (pw or app.has_saved_password(user)):
            return show_error(self.slsk_err, _("Escribe el usuario y la contraseña de Soulseek."))

        def go() -> None:
            self.slsk_btn.set_sensitive(False)

            def done(_r) -> None:
                self.slsk_btn.set_sensitive(True)
                self.slsk_on.set_active(True)
                self._slsk_refresh()
                self.ctx.toast(_("Conectado a Soulseek."))

            def fail(exc: BaseException) -> None:
                self.slsk_btn.set_sensitive(True)
                show_error(self.slsk_err, error_text(exc))

            self.ctx.run(app.connect_slsk(user, pw), done, fail)

        ask_slsk_warning(self, self.ctx, go)

    def _show_ignored(self, users: set[str]) -> None:
        for r in self._ignored_rows:
            self.ignored_group.remove(r)
        self._ignored_rows = []
        for u in sorted(users):
            row = Adw.ActionRow(title=u)
            b = Gtk.Button(label=_("Dejar de ignorar"), valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, u=u: self.ctx.run(
                self._unignore(u), self._show_ignored))
            row.add_suffix(b)
            self.ignored_group.add(row)
            self._ignored_rows.append(row)

    async def _unignore(self, user: str) -> set[str]:
        await self.ctx.app.set_ignored(user, False)
        return await self.ctx.app.db.list_ignored()

    def _on_close(self, _w) -> bool:
        base = self.ctx.app.paths.download_dir(self.original)
        folder = self.dl_dir.get_text().strip()
        new = replace(
            self.ctx.app.cfg, download_dir="" if folder == str(base) and not self.original.download_dir else folder,
            slsk_enabled=self.slsk_on.get_active(), slsk_username=self.slsk_user.get_text().strip(),
            slsk_remember=self.slsk_remember.get_active() if credentials.available() else self.original.slsk_remember,
            slsk_port=int(self.slsk_port.get_value()), language=LANGUAGES[self.lang.get_selected()],
            upnp=self.upnp.get_active(), max_uploads=int(self.up_slots.get_value()),
            upload_speed_kbps=int(self.up_speed.get_value()), download_speed_kbps=int(self.down_speed.get_value()),
            tg_daily_limit_gb=int(self.daily.get_value()), cache_max_gb=int(self.cache.get_value()), wish_interval_min=int(self.wish_every.get_value()))
        if new != self.ctx.app.cfg:
            self.ctx.run(self.ctx.app.apply_settings(new),
                         lambda restart: self.ctx.toast(
                             _("Guardado. Reinicia ChiquiSeek para aplicar los cambios.") if restart
                             else _("Ajustes guardados.")))
        return False
