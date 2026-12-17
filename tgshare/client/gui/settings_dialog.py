"""Ajustes (PLAN.md 6.8). Se guardan al cerrar la ventana."""
from __future__ import annotations

from dataclasses import replace

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from .context import GuiContext  # noqa: E402
from .widgets import pick_folder  # noqa: E402


def _spin(title: str, value: int, lo: int, hi: int, subtitle: str = "") -> Adw.SpinRow:
    row = Adw.SpinRow.new_with_range(lo, hi, 1)
    row.set_title(title)
    row.set_subtitle(subtitle)
    row.set_value(value)
    return row


class SettingsDialog(Adw.PreferencesWindow):
    def __init__(self, parent: Gtk.Window, ctx: GuiContext):
        super().__init__(transient_for=parent, modal=True, title="Ajustes", default_width=560, default_height=640)
        self.ctx = ctx
        cfg = ctx.app.cfg
        self.original = replace(cfg)

        page = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")
        g = Adw.PreferencesGroup(title="Descargas")
        self.dl_dir = Adw.EntryRow(title="Carpeta de descargas")
        self.dl_dir.set_text(str(ctx.app.paths.download_dir(cfg)))
        pick = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"])
        pick.connect("clicked", lambda _b: pick_folder(self, "Carpeta de descargas", self.dl_dir.set_text))
        self.dl_dir.add_suffix(pick)
        g.add(self.dl_dir)
        page.add(g)

        g = Adw.PreferencesGroup(title="Red", description="Los cambios de puerto, UPnP y hub se aplican al "
                                 "reiniciar tgshare.")
        self.port = _spin("Puerto de escucha", cfg.peer_port, 0, 65535, "0 = elegir uno libre automáticamente")
        self.upnp = Adw.SwitchRow(title="Abrir el puerto con UPnP", subtitle="Permite que otros se conecten "
                                  "directamente a ti")
        self.upnp.set_active(cfg.upnp)
        self.hub = Adw.EntryRow(title="Servidor (hub)")
        self.hub.set_text(cfg.hub_url)
        for w in (self.port, self.upnp, self.hub):
            g.add(w)
        page.add(g)
        self.add(page)

        page = Adw.PreferencesPage(name="transferencias", title="Transferencias", icon_name="network-transmit-receive-symbolic")
        g = Adw.PreferencesGroup(title="Límites")
        self.up_slots = _spin("Subidas simultáneas", cfg.max_uploads, 1, 20)
        self.down_slots = _spin("Descargas simultáneas", cfg.max_downloads, 1, 20)
        self.up_speed = _spin("Velocidad máxima de subida (KB/s)", cfg.upload_speed_kbps, 0, 10_000_000, "0 = sin límite")
        self.down_speed = _spin("Velocidad máxima de bajada (KB/s)", cfg.download_speed_kbps, 0, 10_000_000,
                                "0 = sin límite")
        self.daily = _spin("Límite diario de Telegram (GB)", cfg.tg_daily_limit_gb, 1, 1000,
                           "Lo que tu cuenta descarga de Telegram para otros")
        self.cache = _spin("Tamaño de la caché (GB)", cfg.cache_max_gb, 1, 1000)
        self.wish_every = _spin("Repetir la lista de deseos cada (minutos)", cfg.wish_interval_min, 5, 1440)
        for w in (self.up_slots, self.down_slots, self.up_speed, self.down_speed, self.daily, self.cache,
                  self.wish_every):
            g.add(w)
        page.add(g)
        self.add(page)

        page = Adw.PreferencesPage(name="usuarios", title="Usuarios", icon_name="system-users-symbolic")
        self.ignored_group = Adw.PreferencesGroup(title="Usuarios ignorados",
                                                  description="No verás sus resultados ni descargarás de ellos.")
        page.add(self.ignored_group)
        mine = Adw.PreferencesGroup(
            title="Tu identidad",
            description="Demuestra a los demás que eres tú, aunque el servidor mienta. Compara esta huella con "
                        "la que ve tu amigo (por teléfono, en persona…) la primera vez que habléis. "
                        "No pierdas el archivo identity.key: si cambia, los demás verán un aviso.")
        row = Adw.ActionRow(title="Tu huella", subtitle=ctx.app.my_fingerprint())
        row.set_subtitle_selectable(True)
        mine.add(row)
        page.add(mine)
        self.keys_group = Adw.PreferencesGroup(
            title="Huellas de otros usuarios",
            description="Se fijan la primera vez que conectas con alguien. Si la clave de alguien cambia, se "
                        "bloquea la conexión: bórrala aquí solo si sabes que es legítimo (p. ej. reinstaló).")
        page.add(self.keys_group)
        self.add(page)
        self._ignored_rows: list[Adw.ActionRow] = []
        self._key_rows: list[Adw.ActionRow] = []
        ctx.run(ctx.app.db.list_ignored(), self._show_ignored)
        ctx.run(ctx.app.known_fingerprints(), self._show_keys)
        self.connect("close-request", self._on_close)

    def _show_ignored(self, users: set[str]) -> None:
        for r in self._ignored_rows:
            self.ignored_group.remove(r)
        self._ignored_rows = []
        for u in sorted(users):
            row = Adw.ActionRow(title=u)
            b = Gtk.Button(label="Dejar de ignorar", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, u=u: self.ctx.run(
                self._unignore(u), self._show_ignored))
            row.add_suffix(b)
            self.ignored_group.add(row)
            self._ignored_rows.append(row)

    def _show_keys(self, keys: list[tuple[str, str]]) -> None:
        for r in self._key_rows:
            self.keys_group.remove(r)
        self._key_rows = []
        for user, fp in keys:
            row = Adw.ActionRow(title=user, subtitle=fp)
            row.set_subtitle_selectable(True)
            b = Gtk.Button(label="Olvidar", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, u=user: self.ctx.run(self._forget(u), self._show_keys))
            row.add_suffix(b)
            self.keys_group.add(row)
            self._key_rows.append(row)

    async def _forget(self, user: str) -> list[tuple[str, str]]:
        await self.ctx.app.forget_peer_key(user)
        return await self.ctx.app.known_fingerprints()

    async def _unignore(self, user: str) -> set[str]:
        await self.ctx.app.set_ignored(user, False)
        return await self.ctx.app.db.list_ignored()

    def _on_close(self, _w) -> bool:
        base = self.ctx.app.paths.download_dir(self.original)
        folder = self.dl_dir.get_text().strip()
        new = replace(
            self.ctx.app.cfg, download_dir="" if folder == str(base) and not self.original.download_dir else folder,
            peer_port=int(self.port.get_value()), upnp=self.upnp.get_active(), hub_url=self.hub.get_text().strip(),
            max_uploads=int(self.up_slots.get_value()), max_downloads=int(self.down_slots.get_value()),
            upload_speed_kbps=int(self.up_speed.get_value()), download_speed_kbps=int(self.down_speed.get_value()),
            tg_daily_limit_gb=int(self.daily.get_value()), cache_max_gb=int(self.cache.get_value()), wish_interval_min=int(self.wish_every.get_value()))
        if new != self.ctx.app.cfg:
            self.ctx.run(self.ctx.app.apply_settings(new),
                         lambda restart: self.ctx.toast("Guardado. Reinicia tgshare para aplicar el puerto, "
                                                        "UPnP, hub o caché." if restart else "Ajustes guardados."))
        return False
