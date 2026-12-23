"""Piezas GTK4 reutilizables: tabla/árbol virtualizados (Gtk.ColumnView), menú contextual y diálogos.

Es el único módulo, junto con las vistas, que importa GTK. Requiere GTK ≥ 4.10 y libadwaita ≥ 1.4.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from ...common.i18n import _  # noqa: E402


class Row(GObject.Object):
    """Envoltorio GObject de un dato Python (necesario para meterlo en un Gio.ListStore)."""

    def __init__(self, data: Any):
        super().__init__()
        self.data = data
        self._live: dict[int, tuple[Callable, Any, Gtk.ListItem]] = {}  # celdas visibles ahora: id(item) → (bind, f, li)


class TreeRow(Row):
    """Fila de árbol: `data` es un `(TreeNode, [celdas])`."""

    def __init__(self, data: Any):
        super().__init__(data)
        self.labels: dict[int, Gtk.Label] = {}  # columna → etiqueta que la muestra ahora mismo

    def cells(self) -> list[str]:
        return self.data[1]

    def set_cells(self, cells: list[str]) -> None:
        """Cambia el texto sin sustituir la fila (así no se pliega ni pierde la selección)."""
        self.data = (self.data[0], cells)
        for idx, label in self.labels.items():
            label.set_text(cells[idx])

    @property
    def node(self):
        return self.data[0]


def _unwrap(obj: Any) -> Any:
    """ListItem.get_item() → dato Python (si es un árbol, el TreeListRow se abre antes)."""
    if isinstance(obj, Gtk.TreeListRow):
        obj = obj.get_item()
    return obj.data if isinstance(obj, Row) and not isinstance(obj, TreeRow) else obj


class Table:
    """Tabla (o árbol) con filas virtualizadas, selección múltiple y menú contextual.

    Las filas son objetos con un método `cells() -> list[str]` (tabla) o `TreeRow` (árbol).
    """

    def __init__(self, tree: bool = False, multi: bool = True, children_fn: Callable | None = None,
                 persistent: bool = False, autoexpand: bool = False):
        """`persistent`: cada carpeta conserva su lista de hijos, de modo que se pueden insertar filas nuevas sin
        reconstruir el árbol (ni plegar lo que el usuario tenga abierto). `autoexpand`: todo nace desplegado."""
        self.tree = tree
        self._children_fn = children_fn
        self._persistent = persistent
        self._stores: dict[int, Gio.ListStore] = {}
        self._rows: dict[int, TreeRow] = {}
        self.store = Gio.ListStore.new(Row)
        if tree:
            self.model = Gtk.TreeListModel.new(self.store, False, autoexpand, self._children)
            base = self.model
        else:
            self.model = None
            base = self.store
        self.selection = Gtk.MultiSelection.new(base) if multi else Gtk.SingleSelection.new(base)
        self.view = Gtk.ColumnView(model=self.selection)
        self.view.set_show_column_separators(False)
        self.view.set_show_row_separators(False)
        self.view.add_css_class("data-table")
        self.widget = Gtk.ScrolledWindow(child=self.view, hexpand=True, vexpand=True)
        self._menu_for: Callable[[], list[tuple[str, Callable[[], None]]]] | None = None
        self._popover: Gtk.Popover | None = None
        self._li_of: dict[Gtk.Widget, Gtk.ListItem] = {}
        self._first = True

    # ───── columnas ─────
    def text_col(self, title: str, idx: int, width: int = -1, expand: bool = False, xalign: float = 0.0) -> None:
        expander_here = self.tree and self._first
        self._first = False

        def setup(_f, li: Gtk.ListItem) -> None:
            label = Gtk.Label(xalign=xalign, ellipsize=Pango.EllipsizeMode.END)
            if expander_here:
                ex = Gtk.TreeExpander()
                ex.set_child(label)
                li.set_child(ex)
            else:
                li.set_child(label)

        def bind(_f, li: Gtk.ListItem) -> None:
            item = li.get_item()
            if expander_here:
                ex = li.get_child()
                ex.set_list_row(item)
                label = ex.get_child()
                item = item.get_item()
            else:
                label = li.get_child()
                if isinstance(item, Gtk.TreeListRow):
                    item = item.get_item()
            cells = item.cells() if isinstance(item, TreeRow) else item.data.cells()
            label.set_text(cells[idx])
            if isinstance(item, TreeRow):
                item.labels[idx] = label

        def unbind(_f, li: Gtk.ListItem) -> None:
            item = li.get_item()
            if isinstance(item, Gtk.TreeListRow):
                item = item.get_item()
            if isinstance(item, TreeRow):
                item.labels.pop(idx, None)
            if expander_here:  # si no, el desplegable retiene la fila y, con ella, su árbol entero
                li.get_child().set_list_row(None)

        self._add(title, setup, bind, width, expand, unbind)

    def widget_col(self, title: str, setup: Callable[[], Gtk.Widget], bind: Callable[[Gtk.Widget, Any], None],
                   width: int = -1, expand: bool = False) -> None:
        """Columna con un widget propio; `bind(widget, dato)` lo rellena."""
        self._add(title, lambda _f, li: li.set_child(setup()),
                  lambda _f, li: bind(li.get_child(), _unwrap(li.get_item())), width, expand)

    def _add(self, title: str, setup, bind, width: int, expand: bool, unbind=None) -> None:
        def _row(li: Gtk.ListItem) -> Row | None:
            item = li.get_item()
            if isinstance(item, Gtk.TreeListRow):
                item = item.get_item()
            return item if isinstance(item, Row) and not isinstance(item, TreeRow) else None

        def bind_live(f, li: Gtk.ListItem) -> None:
            bind(f, li)
            self._li_of[li.get_child()] = li  # para saber qué fila hay bajo el ratón (ver `_row_at`)
            if (r := _row(li)) is not None:  # para poder repintar la celda en sitio (ver `refresh`)
                r._live[id(li)] = (bind, f, li)

        def unbind_live(f, li: Gtk.ListItem) -> None:
            self._li_of.pop(li.get_child(), None)
            if (r := _row(li)) is not None:
                r._live.pop(id(li), None)
            if unbind is not None:
                unbind(f, li)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", setup)
        factory.connect("bind", bind_live)
        factory.connect("unbind", unbind_live)
        col = Gtk.ColumnViewColumn(title=title, factory=factory, resizable=True, expand=expand)
        if width > 0:
            col.set_fixed_width(width)
        self.view.append_column(col)

    # ───── datos ─────
    def set_rows(self, rows: Iterable[Any]) -> None:
        self.store.splice(0, self.store.get_n_items(), [r if isinstance(r, Row) else Row(r) for r in rows])

    def append(self, row: Any) -> Row:
        obj = row if isinstance(row, Row) else Row(row)
        self.store.append(obj)
        return obj

    def refresh(self, obj: Row) -> None:
        """Repinta las celdas visibles de la fila. `items_changed(pos, 1, 1)` no vuelve a enlazar la fila en
        Gtk.ColumnView, y quitar/reinsertar la fila perdería la selección en cada actualización."""
        for bind, f, li in list(obj._live.values()):
            bind(f, li)

    def set_tree(self, children: list[tuple[Any, list[str]]]) -> None:
        self._stores.clear()
        self._rows.clear()
        rows = [TreeRow(c) for c in children]
        for r in rows:
            self._rows[id(r.node)] = r
        self.store.splice(0, self.store.get_n_items(), rows)

    def clear(self) -> None:
        """Suelta todas las filas (al cerrar la vista)."""
        self.store.remove_all()
        self._stores.clear()
        self._rows.clear()
        self._li_of.clear()

    def insert_tree_node(self, parent: Any | None, node: Any, cells: list[str], key: Callable[[Any], Any]) -> None:
        """Inserta `node` (ya colgado de `parent` en el modelo de datos) en su sitio ordenado. Solo con `persistent`.
        Si el padre aún no se ha construido en la vista, no hace falta: saldrá de `node` al desplegarlo."""
        store = self.store if parent is None else self._stores.get(id(parent))
        if store is None:
            return
        row = TreeRow((node, cells))
        self._rows[id(node)] = row
        k, lo, hi = key(node), 0, store.get_n_items()
        while lo < hi:
            mid = (lo + hi) // 2
            if key(store.get_item(mid).node) < k:
                lo = mid + 1
            else:
                hi = mid
        store.insert(lo, row)

    def update_tree_node(self, node: Any, cells: list[str]) -> None:
        row = self._rows.get(id(node))
        if row is not None:
            row.set_cells(cells)

    def _children(self, item: Row) -> Gio.ListStore | None:
        from .models import tree_rows

        if not isinstance(item, TreeRow) or not item.node.is_dir:
            return None
        if self._persistent and id(item.node) in self._stores:
            return self._stores[id(item.node)]
        store = Gio.ListStore.new(Row)
        for c in (self._children_fn or tree_rows)(item.node):
            row = TreeRow(c)
            self._rows[id(row.node)] = row
            store.append(row)
        if self._persistent:
            self._stores[id(item.node)] = store
        return store

    def selected(self) -> list[Any]:
        """Datos de las filas seleccionadas (en un árbol, los `TreeRow`)."""
        bits = self.selection.get_selection()
        out = []
        for i in range(bits.get_size()):
            pos = bits.get_nth(i)
            item = self.selection.get_item(pos)
            out.append(item.get_item() if isinstance(item, Gtk.TreeListRow) else item)
        return [_data(o) for o in out]

    def on_activate(self, cb: Callable[[Any], None], toggle_dirs: bool = False) -> None:
        """`toggle_dirs`: la activación (doble clic / Intro) de una carpeta la despliega o pliega en vez de llamar a `cb`."""
        def activated(_view, pos: int) -> None:
            item = self.selection.get_item(pos)
            if toggle_dirs and isinstance(item, Gtk.TreeListRow) and item.is_expandable():
                item.set_expanded(not item.get_expanded())
                return
            if isinstance(item, Gtk.TreeListRow):
                item = item.get_item()
            cb(_data(item))

        self.view.connect("activate", activated)

    # ───── menú contextual (clic derecho) ─────
    def set_menu(self, entries: Callable[[], list[tuple[str, Callable[[], None]]]]) -> None:
        self._menu_for = entries
        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)  # antes de que la fila se quede el clic
        click.connect("pressed", self._popup)
        self.view.add_controller(click)

    def _row_at(self, x: float, y: float) -> int | None:
        """Posición (en el modelo de selección) de la fila bajo (x, y), o None si no hay ninguna."""
        w = self.view.pick(x, y, Gtk.PickFlags.DEFAULT)
        while w is not None and w is not self.view:
            li = self._li_of.get(w)
            if li is not None and li.get_child() is w:
                pos = li.get_position()
                return pos if pos < self.selection.get_n_items() else None
            w = w.get_parent()
        return None

    def _popup(self, gesture: Gtk.GestureClick, _n: int, x: float, y: float) -> None:
        if self._menu_for is None:
            return
        # el menú actúa sobre la selección: el clic derecho en una fila no seleccionada la selecciona (sola),
        # como en cualquier explorador; sobre una fila ya seleccionada se respeta la selección múltiple
        pos = self._row_at(x, y)
        if pos is not None and not self.selection.is_selected(pos):
            self.selection.select_item(pos, True)
        entries = self._menu_for()
        if not entries:
            return
        if self._popover is None:
            self._popover = Gtk.Popover(has_arrow=False)
            self._popover.set_parent(self.view)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for label, fn in entries:
            btn = Gtk.Button(label=label, halign=Gtk.Align.FILL)
            btn.add_css_class("flat")
            btn.connect("clicked", lambda _b, f=fn: (self._popover.popdown(), f()))
            box.append(btn)
        self._popover.set_child(box)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self._popover.set_pointing_to(rect)
        self._popover.popup()


def popup_menu(parent: Gtk.Widget, entries: list[tuple[str, Callable[[], None]]],
               x: float | None = None, y: float | None = None) -> None:
    """Menú emergente con botones planos junto a `parent` (en (x, y) o, sin ellas, en todo el widget)."""
    pop = Gtk.Popover(has_arrow=False)
    pop.set_parent(parent)
    pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    for label, fn in entries:
        btn = Gtk.Button(label=label, halign=Gtk.Align.FILL, css_classes=["flat"])
        btn.connect("clicked", lambda _b, f=fn: (pop.popdown(), f()))
        box.append(btn)
    pop.set_child(box)
    if x is not None and y is not None:
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
    pop.popup()


def user_menu(user: str, browse: Callable[[str], None],
              pm: Callable[[str], None]) -> list[tuple[str, Callable[[], None]]]:
    return [(_("Ver archivos de {user}", user=user), lambda: browse(user)),
            (_("Mensaje privado a {user}", user=user), lambda: pm(user))]


def attach_user_menu(widget: Gtk.Widget, user: str, browse: Callable[[str], None],
                     pm: Callable[[str], None]) -> None:
    """Clic sobre el nombre de un usuario: ofrece ver sus archivos o enviarle un mensaje privado.

    El callback no debe capturar `widget`: widget → gesto → lambda → widget es un ciclo que pasa por GTK, el
    recolector de Python no lo ve y el widget no se libera nunca."""
    click = Gtk.GestureClick(button=0)  # cualquier botón
    click.connect("pressed", lambda g, _n, x, y: popup_menu(g.get_widget(), user_menu(user, browse, pm), x, y))
    widget.add_controller(click)
    widget.set_cursor_from_name("pointer")


def _data(item: Any) -> Any:
    return item if isinstance(item, TreeRow) else getattr(item, "data", item)


def confirm(parent: Gtk.Window, heading: str, body: str, ok_label: str, on_ok: Callable[[], None],
            destructive: bool = False) -> None:
    dlg = Adw.MessageDialog(transient_for=parent, heading=heading, body=body)
    dlg.add_response("cancel", _("Cancelar"))
    dlg.add_response("ok", ok_label)
    dlg.set_response_appearance(
        "ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive else Adw.ResponseAppearance.SUGGESTED)
    dlg.connect("response", lambda _d, r: on_ok() if r == "ok" else None)
    dlg.present()


def error_label() -> Gtk.Label:
    lbl = Gtk.Label(xalign=0, wrap=True, visible=False)
    lbl.add_css_class("error")
    return lbl


def show_error(lbl: Gtk.Label, text: str | None) -> None:
    lbl.set_text(text or "")
    lbl.set_visible(bool(text))


def pick_folder(parent: Gtk.Window, title: str, on_pick: Callable[[str], None]) -> None:
    dlg = Gtk.FileDialog(title=title)

    def done(d, res) -> None:
        try:
            f = d.select_folder_finish(res)
        except Exception:  # el usuario canceló
            return
        if f is not None:
            on_pick(f.get_path())

    dlg.select_folder(parent, None, done)


def save_file(parent: Gtk.Window, title: str, name: str, on_pick: Callable[[str], None]) -> None:
    dlg = Gtk.FileDialog(title=title, initial_name=name)

    def done(d, res) -> None:
        try:
            f = d.save_finish(res)
        except Exception:
            return
        if f is not None:
            on_pick(f.get_path())

    dlg.save(parent, None, done)


def slsk_warning() -> str:
    return _("Todo lo que compartas —también los canales y grupos de Telegram que elijas— lo podrá ver y "
             "descargar cualquier usuario de Soulseek. Las transferencias en Soulseek no van cifradas. "
             "Si el nombre está libre, se crea la cuenta automáticamente.")


def ask_slsk_warning(parent: Gtk.Window, ctx, on_ok: Callable[[], None]) -> None:
    """Pide aceptar (una sola vez por equipo) que Soulseek es público y sin cifrar; después llama a `on_ok`."""
    def decided(seen: str) -> None:
        if seen == "1":
            return on_ok()

        def accepted() -> None:
            ctx.run(ctx.app.db.set_meta("slsk_warning_seen", "1"))
            on_ok()

        confirm(parent, _("Compartir en Soulseek"), slsk_warning(), _("Lo entiendo, continuar"), accepted)

    ctx.run(ctx.app.db.get_meta("slsk_warning_seen", "0"), decided)
