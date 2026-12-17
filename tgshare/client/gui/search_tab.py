"""Pestaña «Buscar»: una pestaña interna por búsqueda (PLAN.md 6.5)."""
from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ..events import SearchResults  # noqa: E402
from .context import GuiContext  # noqa: E402
from .models import KIND_FILTERS, SearchModel, SearchRow  # noqa: E402
from .widgets import Row, Table, confirm  # noqa: E402

MB = 1024 * 1024
SIZE_FILTERS = [("Cualquier tamaño", 0), ("≥ 1 MB", MB), ("≥ 10 MB", 10 * MB), ("≥ 100 MB", 100 * MB),
                ("≥ 1 GB", 1024 * MB)]


class SearchView(Gtk.Box):
    """Resultados de una búsqueda."""

    def __init__(self, tab: SearchTab, model: SearchModel):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.tab, self.model = tab, model
        filters = Gtk.Box(spacing=6, margin_start=4, margin_end=4, margin_top=4)
        self.size_dd = Gtk.DropDown.new_from_strings([n for n, _ in SIZE_FILTERS])
        self.kind_dd = Gtk.DropDown.new_from_strings(list(KIND_FILTERS.values()))
        self.size_dd.connect("notify::selected", lambda *_: self._filters_changed())
        self.kind_dd.connect("notify::selected", lambda *_: self._filters_changed())
        filters.append(self.size_dd)
        filters.append(self.kind_dd)
        self.count = Gtk.Label(xalign=1, hexpand=True, css_classes=["dim-label"])
        filters.append(self.count)
        self.append(filters)

        self.table = Table()
        for i, (h, w, x) in enumerate([("Usuario", 110, 0.0), ("Carpeta", 220, 0.0), ("Archivo", 320, 0.0),
                                       ("Tamaño", 90, 1.0), ("Duración", 80, 1.0), ("Huecos", 70, 1.0),
                                       ("Cola", 60, 1.0), ("Red", 90, 0.0)]):
            self.table.text_col(h, i, width=w, expand=(h == "Archivo"), xalign=x)
        self.table.on_activate(lambda r: tab.download([r], self.model))
        self.table.set_menu(self._menu)
        self.append(self.table.widget)

    def _filters_changed(self) -> None:
        self.model.min_size = SIZE_FILTERS[self.size_dd.get_selected()][1]
        self.model.kind = list(KIND_FILTERS)[self.kind_dd.get_selected()]
        self.table.set_rows(self.model.visible())
        self._count()

    def add(self, r: SearchResults) -> None:
        new = self.model.add(r)
        m = self.model
        self.table.store.splice(self.table.store.get_n_items(), 0, [
            Row(x) for x in new
            if x.size >= m.min_size and (not m.kind or x.kind == m.kind)])
        self._count()

    def _count(self) -> None:
        self.count.set_text(f"{len(self.model.visible())} de {len(self.model.rows)} resultados")

    def _menu(self) -> list[tuple[str, Callable[[], None]]]:
        rows: list[SearchRow] = self.table.selected()
        if not rows:
            return []
        user, net = rows[0].user, rows[0].net
        return [("Descargar", lambda: self.tab.download(rows, self.model)),
                (f"Explorar a {user}", lambda: self.tab.browse_user(user, net)),
                (f"Mensaje privado a {user}", lambda: self.tab.open_pm(user, net)),
                (f"Ignorar a {user}", lambda: self.tab.ignore(user))]


class SearchTab(Gtk.Box):
    def __init__(self, window: Gtk.Window, ctx: GuiContext, browse_user: Callable[[str, str], None],
                 open_pm: Callable[[str, str], None]):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                         margin_start=8, margin_end=8)
        self.window, self.ctx, self.browse_user, self.open_pm = window, ctx, browse_user, open_pm
        self.views: dict[str, SearchView] = {}
        self.entry = Gtk.SearchEntry(placeholder_text="Buscar archivos en las redes conectadas…", hexpand=True)
        self.entry.connect("activate", lambda _e: self.search())
        go = Gtk.Button(label="Buscar", css_classes=["suggested-action"])
        go.connect("clicked", lambda _b: self.search())
        bar = Gtk.Box(spacing=6)
        bar.append(self.entry)
        bar.append(go)
        self.append(bar)

        self.tabs = Adw.TabView()
        self.append(Adw.TabBar(view=self.tabs, autohide=False))
        self.append(self.tabs)
        self.tabs.set_vexpand(True)
        self.hint = Gtk.Label(label="Escribe algo y pulsa Intro. Cada búsqueda abre su propia pestaña.",
                              css_classes=["dim-label"], vexpand=True)
        self.append(self.hint)
        ctx.on(SearchResults, self._on_results)

    def focus_search(self) -> None:
        self.entry.grab_focus()

    def search(self) -> None:
        q = self.entry.get_text().strip()
        if not q:
            return

        def started(toks: list[str]) -> None:  # un tok por red conectada: todos van a la misma pestaña
            view = SearchView(self, SearchModel(toks[0], q))
            for tok in toks:
                self.views[tok] = view
            page = self.tabs.append(view)
            page.set_title(view.model.title)
            self.tabs.set_selected_page(page)
            self.hint.set_visible(False)
            view._count()

        self.ctx.run(self.ctx.app.search(q), started)

    def _on_results(self, r: SearchResults) -> None:
        view = self.views.get(r.tok)
        if view is not None:
            view.add(r)

    def download(self, rows: list[SearchRow], model: SearchModel) -> None:
        """Si el mismo archivo (misma `key`) lo tienen varios usuarios, el resto quedan como fuentes de reserva."""
        for row in rows:
            self.ctx.run(self.ctx.app.download(row.user, row.item, model.alternatives(row)),
                         lambda _id, n=row.name: self.ctx.toast(f"En cola: {n}"))

    def ignore(self, user: str) -> None:
        confirm(self.window, f"¿Ignorar a {user}?", "No verás sus resultados ni podrás descargar de él. "
                "Puedes quitarlo en Ajustes.", "Ignorar",
                lambda: self.ctx.run(self.ctx.app.set_ignored(user), lambda _r: self.ctx.toast(f"{user} ignorado.")),
                destructive=True)
