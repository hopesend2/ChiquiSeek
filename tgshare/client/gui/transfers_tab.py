"""Pestaña «Transferencias»: descargas y subidas (PLAN.md 6.7)."""
from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, Gtk  # noqa: E402

from ...common.i18n import _  # noqa: E402
from ..events import TransferUpdate  # noqa: E402
from .context import GuiContext  # noqa: E402
from .models import TransferRow, TransfersModel  # noqa: E402
from .widgets import Row, Table  # noqa: E402

LEVELS = ("ok", "warn", "err", "info", "muted")


def _progress_setup() -> Gtk.Widget:
    box = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
    bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, width_request=80, hexpand=True)
    box.append(bar)
    box.append(Gtk.Label(xalign=1, width_chars=7, hexpand=False, css_classes=["figure"]))
    return box


def _progress_bind(box: Gtk.Box, row: TransferRow) -> None:
    bar, label = box.get_first_child(), box.get_last_child()
    live = row.state == "transferring"
    frac = row.percent / 100 if not row.size else min(1.0, row.done / row.size)
    bar.set_fraction(max(frac, 0.02) if live else frac)  # que una subida en curso siempre se vea
    label.set_text(row.percent_text)
    for w in (bar, label):
        (w.add_css_class if live else w.remove_css_class)("xfer-live")


def _state_setup() -> Gtk.Widget:
    box = Gtk.Box(spacing=6)
    box.append(Gtk.Image())
    box.append(Gtk.Label(xalign=0, ellipsize=3))  # 3 = Pango.EllipsizeMode.END
    return box


def _state_bind(box: Gtk.Box, row: TransferRow) -> None:
    img, label = box.get_first_child(), box.get_last_child()
    icon, level = row.style
    img.set_from_icon_name(icon)
    label.set_text(row.status_text)
    for lv in LEVELS:
        box.remove_css_class("state-" + lv)
    box.add_css_class("state-" + level)


class TransfersTab(Gtk.Box):
    def __init__(self, window: Gtk.Window, ctx: GuiContext, browse_user=lambda _u: None, open_pm=lambda _u: None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                         margin_start=8, margin_end=8)
        self.window, self.ctx = window, ctx
        self.browse_user, self.open_pm = browse_user, open_pm
        self.model = TransfersModel()
        self.objs: dict[tuple[str, int], Row] = {}

        def btn(label: str, fn) -> Gtk.Button:
            b = Gtk.Button(label=label)
            b.connect("clicked", lambda _b: fn())
            return b

        bar = Gtk.Box(spacing=6)
        for label, fn in [(_("Pausar"), lambda: self._act("pause", lambda r: r.can_pause)),
                          (_("Reanudar"), lambda: self._act("resume", lambda r: r.can_resume)),
                          (_("Cancelar"), lambda: self._act("cancel", lambda r: r.can_cancel)),
                          (_("Abrir carpeta"), self._open_folder), (_("Quitar"), self._remove_selected),
                          (_("Limpiar terminadas"), self._clear)]:
            bar.append(btn(label, fn))
        self.append(bar)

        self.table = Table()
        for i, (h, w, x) in enumerate([("", 30, 0.5), (_("Archivo"), 360, 0.0), (_("Usuario"), 110, 0.0),
                                       (_("Tamaño"), 90, 1.0)]):
            self.table.text_col(h, i, width=w, expand=(i == 1), xalign=x)
        self.table.widget_col(_("Progreso"), _progress_setup, _progress_bind, width=150)
        self.table.widget_col(_("Estado"), _state_setup, _state_bind, width=240)
        self.table.text_col(_("Velocidad"), 6, width=100, xalign=1.0)
        self.table.text_col(_("Red"), 7, width=90)
        self.table.set_menu(self._menu)
        self.append(self.table.widget)
        ctx.on_coalesced(TransferUpdate, self._on_update, key=lambda e: (e.direction, e.id))

    def _menu(self) -> list:
        entries = [(_("Pausar"), lambda: self._act("pause", lambda r: r.can_pause)),
                   (_("Reanudar"), lambda: self._act("resume", lambda r: r.can_resume)),
                   (_("Cancelar"), lambda: self._act("cancel", lambda r: r.can_cancel)),
                   (_("Abrir carpeta"), self._open_folder)]
        rows = self.table.selected()
        if rows and rows[0].net == "slsk" and rows[0].peer:
            user = rows[0].peer
            entries += [(_("Ver archivos de {user}", user=user), lambda: self.browse_user(user)),
                        (_("Mensaje privado a {user}", user=user), lambda: self.open_pm(user))]
        return entries

    def _on_update(self, u: TransferUpdate) -> None:
        row, new = self.model.apply(u)
        key = (u.direction, u.id)
        if new:
            self.objs[key] = self.table.append(row)
        else:
            self.objs[key].data = row
            self.table.refresh(self.objs[key])

    def _selected(self, ok) -> list[TransferRow]:
        return [r for r in self.table.selected() if ok(r)]

    def _act(self, name: str, ok) -> None:
        app = self.ctx.app
        for r in self._selected(ok):
            self.ctx.run(getattr(app, name)(r.id))

    def _open_folder(self) -> None:
        rows = self.table.selected()
        if rows and rows[0].direction == "down":
            async def path() -> str | None:
                d = await self.ctx.app.db.get_download(rows[0].id)
                return d["local_path"] if d else None

            def show(p: str | None) -> None:
                if p:
                    target = Path(p) if Path(p).exists() else Path(p).parent
                    Gtk.FileLauncher.new(Gio.File.new_for_path(str(target))).open_containing_folder(
                        self.window, None, None)

            self.ctx.run(path(), show)
        else:
            Gtk.FileLauncher.new(Gio.File.new_for_path(
                str(self.ctx.app.paths.download_dir(self.ctx.app.cfg)))).launch(self.window, None, None)

    def _remove_selected(self) -> None:
        """Quita de la lista las filas seleccionadas que no estén en curso (también las fallidas)."""
        rows = [r for r in self.table.selected() if not r.active and r.state != "paused"]
        self._drop(rows)

    def _drop(self, rows: list[TransferRow]) -> None:
        """Quita filas de la lista. Solo olvida las que el backend confirma: si una sigue viva, se queda."""
        if not rows:
            return

        async def remove() -> list[TransferRow]:
            done = []
            for r in rows:
                if await self.ctx.app.remove_transfer(r.id, r.direction) is not False:
                    done.append(r)
            return done

        def forget(done: list[TransferRow]) -> None:
            for r in done:
                self.model.rows.pop((r.direction, r.id), None)
            self.objs = {k: o for k, o in self.objs.items() if k in self.model.rows}
            self.table.set_rows(self.objs.values())

        self.ctx.run(remove(), forget)

    def _clear(self) -> None:
        self._drop(self.model.finished())
