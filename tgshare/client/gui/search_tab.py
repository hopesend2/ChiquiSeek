"""Pestaña «Buscar»: una pestaña interna por búsqueda (PLAN.md 6.5)."""
from __future__ import annotations

import time
from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ...common.i18n import _, tn  # noqa: E402
from ..events import SearchResults  # noqa: E402
from .context import GuiContext  # noqa: E402
from .models import (  # noqa: E402
    SearchModel,
    SearchNode,
    add_to_tree,
    collect_files,
    kind_filters,
    search_cells,
    search_key,
    search_rows,
)
from .widgets import Table, confirm  # noqa: E402

MB = 1024 * 1024
# Soulseek no avisa de cuándo termina una búsqueda (los usuarios van contestando): pasado este tiempo se da por
# «terminada», pero los resultados tardíos siguen entrando.
SEARCH_WINDOW = 30.0


def size_filters() -> list[tuple[str, int]]:
    """Filtros de tamaño mínimo: (texto mostrado, bytes)."""
    return [(_("Cualquier tamaño"), 0), ("≥ 1 MB", MB), ("≥ 10 MB", 10 * MB), ("≥ 100 MB", 100 * MB),
            ("≥ 1 GB", 1024 * MB)]


class SearchView(Gtk.Box):
    """Resultados de una búsqueda como árbol Usuario → Carpeta → Archivos (como SoulseekQt)."""

    def __init__(self, tab: SearchTab, model: SearchModel):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.tab, self.model = tab, model
        self.root = SearchNode("", level=-1)
        self._pending = []
        filters = Gtk.Box(spacing=6, margin_start=4, margin_end=4, margin_top=4)
        self._sizes = size_filters()
        self._kinds = kind_filters()
        self.size_dd = Gtk.DropDown.new_from_strings([text for text, _bytes in self._sizes])
        self.kind_dd = Gtk.DropDown.new_from_strings(list(self._kinds.values()))
        self.size_dd.connect("notify::selected", lambda *_: self._filters_changed())
        self.kind_dd.connect("notify::selected", lambda *_: self._filters_changed())
        filters.append(self.size_dd)
        filters.append(self.kind_dd)
        self.progress = Gtk.ProgressBar(hexpand=True, valign=Gtk.Align.CENTER, show_text=True, text=_("Buscando…"))
        filters.append(self.progress)
        self.count = Gtk.Label(xalign=1, css_classes=["dim-label"])
        filters.append(self.count)
        self.append(filters)
        self.page: Adw.TabPage | None = None  # la pestaña que muestra el indicador de «cargando»
        self._t0 = time.monotonic()
        self._timer = GLib.timeout_add(150, self._tick)

        # persistent + autoexpand: todo nace desplegado y los resultados nuevos se insertan sin tocar lo que ya hay
        self.table = Table(tree=True, children_fn=search_rows, persistent=True, autoexpand=True)
        columns = [(_("Usuario / carpeta / archivo"), 520, 0.0), (_("Tamaño"), 100, 1.0),
                   (_("Duración"), 80, 1.0), (_("Bitrate"), 80, 1.0), (_("Huecos"), 70, 1.0),
                   (_("Cola"), 60, 1.0)]
        for i, (h, w, x) in enumerate(columns):
            self.table.text_col(h, i, width=w, expand=(i == 0), xalign=x)
        self.table.on_activate(lambda r: tab.download([r]), toggle_dirs=True)
        self.table.set_menu(self._menu)
        self.append(self.table.widget)

    _pending: list
    _drain_id = 0

    def _tick(self) -> bool:
        """Avanza la barra de progreso; al terminar la ventana de búsqueda la deja en «Búsqueda terminada»."""
        if self.page is None:  # todavía no está en una pestaña
            return GLib.SOURCE_CONTINUE
        if self.get_root() is None:  # la pestaña se cerró
            self._timer = 0
            return GLib.SOURCE_REMOVE
        elapsed = time.monotonic() - self._t0
        self.page.set_loading(elapsed < SEARCH_WINDOW)
        if elapsed < SEARCH_WINDOW:
            self.progress.set_fraction(elapsed / SEARCH_WINDOW)
            self.progress.set_text(_("Buscando… {s} s", s=int(SEARCH_WINDOW - elapsed) + 1))
            return GLib.SOURCE_CONTINUE
        self.progress.set_fraction(1.0)
        self.progress.set_text(_("Búsqueda terminada"))
        self._timer = 0
        return GLib.SOURCE_REMOVE

    def _filters_changed(self) -> None:
        self.model.min_size = self._sizes[self.size_dd.get_selected()][1]
        self.model.kind = list(self._kinds)[self.kind_dd.get_selected()]
        self.rebuild()

    def add(self, r: SearchResults) -> None:
        """Encola los resultados; se insertan en ciclos cortos para que la ventana siga respondiendo."""
        self._pending.append(r)
        if not self._drain_id:
            self._drain_id = GLib.timeout_add(30, self._drain)

    def _drain(self) -> bool:
        deadline = time.monotonic() + 0.03
        while self._pending and time.monotonic() < deadline:
            self._insert(self._pending.pop(0))
        if self._pending:
            return GLib.SOURCE_CONTINUE
        self._drain_id = 0
        self._count()
        return GLib.SOURCE_REMOVE

    def _insert(self, r: SearchResults) -> None:
        """Llegan resultados mientras buscas: se insertan en el árbol sin reconstruirlo, de modo que puedes plegar,
        desplegar, seleccionar o descargar en cualquier momento."""
        touched: dict[int, SearchNode] = {}
        for row in self.model.add(r):
            if not self.model.passes(row):
                continue
            created, ancestors = add_to_tree(self.root, row)
            if created is not None:
                parent, node = created
                self.table.insert_tree_node(None if parent is self.root else parent, node, search_cells(node),
                                            search_key)
            for a in ancestors:
                touched[id(a)] = a
        for a in touched.values():
            self.table.update_tree_node(a, search_cells(a))

    def dispose_results(self) -> None:
        """Al cerrar la pestaña: suelta los resultados. La vista y sus controles se referencian entre sí a través de
        GTK y Python no los recolecta; sin esto, cada búsqueda cerrada retendría todas sus filas."""
        for source in (self._timer, self._drain_id):
            if source:
                GLib.source_remove(source)
        self._timer = self._drain_id = 0
        self._pending.clear()
        self.model.rows.clear()
        self.root = SearchNode("", level=-1)
        self.page = None
        self.table.clear()

    def rebuild(self) -> None:
        """Reconstruye desde cero (al cambiar los filtros); los nodos nacen desplegados."""
        self.root = SearchNode("", level=-1)
        for row in self.model.visible():
            add_to_tree(self.root, row)
        self.table.set_tree(search_rows(self.root))
        self._count()

    def _count(self) -> None:
        vis = self.model.visible()
        users = len({r.user.casefold() for r in vis})
        self.count.set_text(_("{shown} de {total} archivos · {users} usuarios",
                                shown=len(vis), total=len(self.model.rows), users=users))

    def _menu(self) -> list[tuple[str, Callable[[], None]]]:
        rows = self.table.selected()
        if not rows:
            return []
        user = rows[0].node.user
        return [(_("Descargar"), lambda: self.tab.download(rows)),
                (_("Explorar a {user}", user=user), lambda: self.tab.browse_user(user)),
                (_("Mensaje privado a {user}", user=user), lambda: self.tab.open_pm(user)),
                (_("Ignorar a {user}", user=user), lambda: self.tab.ignore(user))]


class SearchTab(Gtk.Box):
    def __init__(self, window: Gtk.Window, ctx: GuiContext, browse_user: Callable[[str], None],
                 open_pm: Callable[[str], None]):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                         margin_start=8, margin_end=8)
        self.window, self.ctx, self.browse_user, self.open_pm = window, ctx, browse_user, open_pm
        self.views: dict[str, SearchView] = {}
        self.entry = Gtk.SearchEntry(placeholder_text=_("Buscar archivos en Soulseek…"), hexpand=True)
        self.entry.connect("activate", lambda _e: self.search())
        go = Gtk.Button(label=_("Buscar"), css_classes=["suggested-action"])
        go.connect("clicked", lambda _b: self.search())
        bar = Gtk.Box(spacing=6)
        bar.append(self.entry)
        bar.append(go)
        self.append(bar)

        self.tabs = Adw.TabView()
        self.tabs.connect("page-detached", self._on_page_detached)
        self.append(Adw.TabBar(view=self.tabs, autohide=False))
        self.append(self.tabs)
        self.tabs.set_vexpand(True)
        self.hint = Gtk.Label(label=_("Escribe algo y pulsa Intro. Cada búsqueda abre su propia pestaña."),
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
            view.page = page
            page.set_loading(True)
            page.set_title(view.model.title)
            self.tabs.set_selected_page(page)
            self.hint.set_visible(False)
            view.rebuild()

        self.ctx.run(self.ctx.app.search(q), started)

    def _on_page_detached(self, _tabs: Adw.TabView, page: Adw.TabPage, _pos: int) -> None:
        view = page.get_child()
        for tok in [t for t, v in self.views.items() if v is view]:
            del self.views[tok]
            self.ctx.run(self.ctx.app.forget_search(tok))
        view.dispose_results()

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
                         lambda ids, u=user: self.ctx.toast(
                             tn("{n} archivo de {user} en cola.", "{n} archivos de {user} en cola.",
                                len(ids), user=u)))

    def ignore(self, user: str) -> None:
        confirm(self.window, _("¿Ignorar a {user}?", user=user),
                _("No verás sus resultados ni podrás descargar de él. Puedes quitarlo en Ajustes."), _("Ignorar"),
                lambda: self.ctx.run(self.ctx.app.set_ignored(user),
                                     lambda _r: self.ctx.toast(_("{user} ignorado.", user=user))),
                destructive=True)
