"""Pestaña «Transferencias»: descargas y subidas (PLAN.md 6.7)."""
from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, Gtk  # noqa: E402

from ..events import TransferUpdate  # noqa: E402
from .context import GuiContext  # noqa: E402
from .models import TransferRow, TransfersModel  # noqa: E402
from .widgets import Row, Table  # noqa: E402


class TransfersTab(Gtk.Box):
    def __init__(self, window: Gtk.Window, ctx: GuiContext):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                         margin_start=8, margin_end=8)
        self.window, self.ctx = window, ctx
        self.model = TransfersModel()
        self.objs: dict[tuple[str, int], Row] = {}

        def btn(label: str, fn) -> Gtk.Button:
            b = Gtk.Button(label=label)
            b.connect("clicked", lambda _b: fn())
            return b

        bar = Gtk.Box(spacing=6)
        for label, fn in [("Pausar", lambda: self._act("pause", lambda r: r.can_pause)),
                          ("Reanudar", lambda: self._act("resume", lambda r: r.can_resume)),
                          ("Cancelar", lambda: self._act("cancel", lambda r: r.can_cancel)),
                          ("Abrir carpeta", self._open_folder), ("Limpiar terminadas", self._clear)]:
            bar.append(btn(label, fn))
        self.append(bar)

        self.table = Table()
        for i, (h, w, x) in enumerate([("", 30, 0.5), ("Archivo", 360, 0.0), ("Usuario", 110, 0.0),
                                       ("Tamaño", 90, 1.0), ("Progreso", 80, 1.0), ("Estado", 240, 0.0),
                                       ("Velocidad", 100, 1.0)]):
            self.table.text_col(h, i, width=w, expand=(i == 1), xalign=x)
        self.table.set_menu(lambda: [("Pausar", lambda: self._act("pause", lambda r: r.can_pause)),
                                     ("Reanudar", lambda: self._act("resume", lambda r: r.can_resume)),
                                     ("Cancelar", lambda: self._act("cancel", lambda r: r.can_cancel)),
                                     ("Abrir carpeta", self._open_folder)])
        self.append(self.table.widget)
        ctx.on(TransferUpdate, self._on_update)

    def load_existing(self) -> None:
        """Descargas guardadas de sesiones anteriores."""
        async def load():
            return [TransferUpdate("down", r["id"], r["peer"], Path(r["local_path"]).name, r["size"], r["received"],
                                   r["state"], error=r["error"]) for r in await self.ctx.app.db.list_downloads()]

        def show(updates) -> None:
            for u in updates:
                self._on_update(u)

        self.ctx.run(load(), show)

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

    def _clear(self) -> None:
        self.model.clear_finished()
        self.objs = {k: o for k, o in self.objs.items() if k in self.model.rows}
        self.table.set_rows(self.objs.values())
