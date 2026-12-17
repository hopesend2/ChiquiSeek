"""Pestaña «Compartidos»: tu árbol virtual, progreso de indexado y acciones (PLAN.md 6.4)."""
from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from ..cli import format_size  # noqa: E402
from ..events import IndexDone, IndexPaused, IndexProgress, SharesChanged  # noqa: E402
from .chat_selector import ChatSelector  # noqa: E402
from .context import GuiContext  # noqa: E402
from .models import tree_rows  # noqa: E402
from .widgets import Table, save_file  # noqa: E402


class SharedTab(Gtk.Box):
    def __init__(self, window: Gtk.Window, ctx: GuiContext):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                         margin_start=8, margin_end=8)
        self.window, self.ctx = window, ctx
        self.titles: dict[int, str] = {}

        choose = Gtk.Button(label="Elegir chats…", css_classes=["suggested-action"])
        choose.connect("clicked", lambda _b: ChatSelector(window, ctx, self.refresh).present())
        reindex = Gtk.Button(label="Reindexar")
        reindex.set_tooltip_text("Busca archivos nuevos en tus chats compartidos")
        reindex.connect("clicked", lambda _b: self._reindex())
        export = Gtk.Button(label="Exportar lista…")
        export.connect("clicked", lambda _b: save_file(window, "Exportar lista", "compartidos.csv", self._export))
        bar = Gtk.Box(spacing=6)
        for b in (choose, reindex, export):
            bar.append(b)
        self.totals = Gtk.Label(xalign=1, hexpand=True, css_classes=["dim-label"])
        bar.append(self.totals)
        self.append(bar)

        self.table = Table(tree=True, multi=False)
        self.table.text_col("Nombre", 0, width=480, expand=True)
        self.table.text_col("Tamaño", 1, width=120, xalign=1.0)
        self.table.text_col("Duración", 2, width=90, xalign=1.0)
        self.append(self.table.widget)

        self.progress = Gtk.Label(xalign=0, css_classes=["dim-label"])
        self.bar = Gtk.ProgressBar(visible=False)
        self.append(self.bar)
        self.append(self.progress)

        ctx.on(SharesChanged, lambda _e: self.refresh())
        ctx.on(IndexProgress, self._on_progress)
        ctx.on(IndexDone, self._on_done)
        ctx.on(IndexPaused, lambda e: self.progress.set_text(f"Telegram pide esperar {e.seconds} s…"))
        self.refresh()

    async def _load(self):
        app = self.ctx.app
        self.titles = {r["chat_id"]: (r["alias"] or r["title"]) for r in await app.db.list_chats()}
        return await app.tree.tree(), await app.tree.totals()

    def refresh(self) -> None:
        def show(res) -> None:
            root, t = res
            self.table.set_tree(tree_rows(root))
            self.totals.set_text(f"{t.files} archivos · {t.folders} carpetas · {format_size(t.size)}")

        self.ctx.run(self._load(), show)

    def _reindex(self) -> None:
        if self.ctx.app.tg_state != "connected":
            self.ctx.toast("Telegram no está conectado: solo se reescanean las carpetas locales.")
        self.ctx.run(self._reindex_coro(), lambda _r: self.ctx.toast("Reindexando en segundo plano…"))

    async def _reindex_coro(self) -> None:
        self.ctx.app.reindex()

    def _on_progress(self, e: IndexProgress) -> None:
        self.bar.set_visible(True)
        self.bar.pulse()
        name = self.titles.get(e.chat_id, str(e.chat_id))
        self.progress.set_text(f"Indexando «{name}»: {e.count} archivos…")

    def _on_done(self, e: IndexDone) -> None:
        self.bar.set_visible(False)
        self.progress.set_text(f"«{self.titles.get(e.chat_id, e.chat_id)}»: {e.total} archivos indexados.")

    def _export(self, path: str) -> None:
        self.ctx.run(self.ctx.app.export(Path(path)), lambda n: self.ctx.toast(f"{n} archivos exportados."))
