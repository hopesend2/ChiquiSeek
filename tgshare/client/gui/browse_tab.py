"""Pestaña «Explorar»: árbol de los archivos de otro usuario (PLAN.md 6.6)."""
from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from ..events import BrowseResult  # noqa: E402
from ..shares.tree import build_tree  # noqa: E402
from .context import GuiContext  # noqa: E402
from .models import NET_TEXT, collect_files, tree_rows  # noqa: E402
from .widgets import Table, TreeRow  # noqa: E402


class BrowseTab(Gtk.Box):
    def __init__(self, ctx: GuiContext, show: Callable[[], None]):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                         margin_start=8, margin_end=8)
        self.ctx, self.show = ctx, show
        self.pending: dict[str, str] = {}
        self.user = ""
        self.net_dd = Gtk.DropDown.new_from_strings([NET_TEXT["tgshare"], NET_TEXT["slsk"]])
        self.entry = Gtk.Entry(placeholder_text="Nombre de usuario…", hexpand=True)
        self.entry.connect("activate", lambda _e: self.open_user(self.entry.get_text().strip()))
        go = Gtk.Button(label="Explorar", css_classes=["suggested-action"])
        go.connect("clicked", lambda _b: self.open_user(self.entry.get_text().strip()))
        self.dl = Gtk.Button(label="Descargar selección")
        self.dl.connect("clicked", lambda _b: self._download(self.table.selected()))
        bar = Gtk.Box(spacing=6)
        for w in (self.net_dd, self.entry, go, self.dl):
            bar.append(w)
        self.append(bar)
        self.status = Gtk.Label(xalign=0, css_classes=["dim-label"])
        self.append(self.status)
        self.table = Table(tree=True)
        self.table.text_col("Nombre", 0, width=480, expand=True)
        self.table.text_col("Tamaño", 1, width=120, xalign=1.0)
        self.table.text_col("Duración", 2, width=90, xalign=1.0)
        self.table.on_activate(lambda r: self._download([r]))
        self.table.set_menu(lambda: [("Descargar", lambda: self._download(self.table.selected()))]
                            if self.table.selected() else [])
        self.append(self.table.widget)
        ctx.on(BrowseResult, self._on_result)

    @property
    def net(self) -> str:
        return "slsk" if self.net_dd.get_selected() == 1 else "tgshare"

    def open_user(self, user: str, net: str | None = None) -> None:
        """Pide la lista de `user` (en la red elegida) y muestra la pestaña."""
        if not user:
            return
        if net is not None:
            self.net_dd.set_selected(1 if net == "slsk" else 0)
        net = self.net
        self.entry.set_text(user)
        self.show()
        self.status.set_text(f"Pidiendo la lista de {user}…")

        def started(tok: str) -> None:
            self.pending[tok] = user

        self.ctx.run(self.ctx.app.browse(user, net), started,
                     lambda e: (self.status.set_text(""), self.ctx.toast(_msg(e))))

    def _on_result(self, r: BrowseResult) -> None:
        if self.pending.pop(r.tok, None) is None:
            return
        self.user = r.user
        root = build_tree(r.items)
        self.table.set_tree(tree_rows(root))
        n = len(r.items)
        if r.total > n:  # el listado no cabe en el tope de 4 MB del protocolo
            self.status.set_text(f"{r.user}: solo se muestran {n} de {r.total} archivos (lista demasiado grande). "
                                 "Usa Buscar para encontrar el resto.")
        else:
            self.status.set_text(f"{r.user}: {n} archivos")

    def _download(self, rows: list[TreeRow]) -> None:
        items = [it for row in rows for it in collect_files(row.node)]
        if not items or not self.user:
            return
        self.ctx.run(self.ctx.app.download_many(self.user, items),
                     lambda ids: self.ctx.toast(f"{len(ids)} archivo(s) en cola."))


def _msg(e: BaseException) -> str:
    from .context import error_text

    return error_text(e)
