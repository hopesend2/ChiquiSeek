"""Pestaña «Buscar»: una pestaña interna por búsqueda (PLAN.md 6.5)."""
from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ..events import SearchResults  # noqa: E402
from .context import GuiContext  # noqa: E402
from .models import KIND_FILTERS, SearchModel, collect_files, search_rows  # noqa: E402
from .widgets import Table, confirm  # noqa: E402

MB = 1024 * 1024
SIZE_FILTERS = [("Cualquier tamaño", 0), ("≥ 1 MB", MB), ("≥ 10 MB", 10 * MB), ("≥ 100 MB", 100 * MB),
                ("≥ 1 GB", 1024 * MB)]


class SearchView(Gtk.Box):
    """Resultados de una búsqueda como árbol Usuario → Carpeta → Archivos (como SoulseekQt)."""

    def __init__(self, tab: SearchTab, model: SearchModel):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.tab, self.model = tab, model
        self._rebuild_id = 0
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

        self.table = Table(tree=True, children_fn=search_rows)
        for i, (h, w, x) in enumerate([("Usuario / carpeta / archivo", 520, 0.0), ("Tamaño", 100, 1.0), ("Duración", 80, 1.0),
                        ("Huecos", 70, 1.0), ("Cola", 60, 1.0)]):
            self.table.text_col(h, i, width=w, expand=(i == 0), xalign=x)
        self.table.on_activate(lambda r: tab.download([r]), toggle_dirs=True)
        self.table.set_menu(self._menu)
        self.append(self.table.widget)

    def _filters_changed(self) -> None:
        self.model.min_size = SIZE_FILTERS[self.size_dd.get_selected()][1]
        self.model.kind = list(KIND_FILTERS)[self.kind_dd.get_selected()]
        self.rebuild()

    def add(self, r: SearchResults) -> None:
        self.model.add(r)
        self._schedule_rebuild()

    def _schedule_rebuild(self) -> None:
        """Llegan muchas respuestas seguidas: se agrupan para no reconstruir el árbol en cada una."""
        if not self._rebuild_id:
            self._rebuild_id = GLib.timeout_add(250, self._rebuild_timer)

    def _rebuild_timer(self) -> bool:
        self._rebuild_id = 0
        self.rebuild()
        return GLib.SOURCE_REMOVE

    def rebuild(self) -> None:
        state = self.table.tree_state()
        self.table.set_tree(search_rows(self.model.tree()))
        self.table.restore_tree_state(state)
        self._count()

    def _count(self) -> None:
        vis = self.model.visible()
        users = len({r.user.casefold() for r in vis})
        self.count.set_text(f"{len(vis)} de {len(self.model.rows)} archivos · {users} usuarios")

    def _menu(self) -> list[tuple[str, Callable[[], None]]]:
        rows = self.table.selected()
        if not rows:
            return []
        user = rows[0].node.user
        return [("Descargar", lambda: self.tab.download(rows)),
                (f"Explorar a {user}", lambda: self.tab.browse_user(user)),
                (f"Mensaje privado a {user}", lambda: self.tab.open_pm(user)),
                (f"Ignorar a {user}", lambda: self.tab.ignore(user))]


class SearchTab(Gtk.Box):
    def __init__(self, window: Gtk.Window, ctx: GuiContext, browse_user: Callable[[str], None],
                 open_pm: Callable[[str], None]):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                         margin_start=8, margin_end=8)
        self.window, self.ctx, self.browse_user, self.open_pm = window, ctx, browse_user, open_pm
        self.views: dict[str, SearchView] = {}
        self.entry = Gtk.SearchEntry(placeholder_text="Buscar archivos en Soulseek…", hexpand=True)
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

        def started(toks: list[str]) -> None:
            view = SearchView(self, SearchModel(toks[0], q))
            for tok in toks:
                self.views[tok] = view
            page = self.tabs.append(view)
            page.set_title(view.model.title)
            self.tabs.set_selected_page(page)
            self.hint.set_visible(False)
            view.rebuild()

        self.ctx.run(self.ctx.app.search(q), started)

    def _on_results(self, r: SearchResults) -> None:
        view = self.views.get(r.tok)
        if view is not None:
            view.add(r)

    def download(self, rows: list) -> None:
        """Descarga los archivos de las filas elegidas: un archivo, una carpeta o todo lo de un usuario."""
        by_user: dict[str, dict[str, dict]] = {}
        for r in rows:
            for it in collect_files(r.node):
                by_user.setdefault(it["_user"], {})[it["id"]] = it
        for user, items in by_user.items():
            self.ctx.run(self.ctx.app.download_many(user, list(items.values())),
                         lambda ids, u=user: self.ctx.toast(f"{len(ids)} archivo(s) de {u} en cola."))

    def ignore(self, user: str) -> None:
        confirm(self.window, f"¿Ignorar a {user}?", "No verás sus resultados ni podrás descargar de él. "
                "Puedes quitarlo en Ajustes.", "Ignorar",
                lambda: self.ctx.run(self.ctx.app.set_ignored(user), lambda _r: self.ctx.toast(f"{user} ignorado.")),
                destructive=True)
