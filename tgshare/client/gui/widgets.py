"""Piezas GTK4 reutilizables: tabla/árbol virtualizados (Gtk.ColumnView), menú contextual y diálogos.

Es el único módulo, junto con las vistas, que importa GTK. Requiere GTK ≥ 4.10 y libadwaita ≥ 1.4.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GObject, Gtk, Pango  # noqa: E402


class Row(GObject.Object):
    """Envoltorio GObject de un dato Python (necesario para meterlo en un Gio.ListStore)."""

    def __init__(self, data: Any):
        super().__init__()
        self.data = data


class TreeRow(Row):
    """Fila de árbol: `data` es un `(TreeNode, [celdas])`."""

    def cells(self) -> list[str]:
        return self.data[1]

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

    def __init__(self, tree: bool = False, multi: bool = True, children_fn: Callable | None = None):
        self.tree = tree
        self._children_fn = children_fn
        self.store = Gio.ListStore.new(Row)
        if tree:
            self.model = Gtk.TreeListModel.new(self.store, False, False, self._children)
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

        self._add(title, setup, bind, width, expand)

    def widget_col(self, title: str, setup: Callable[[], Gtk.Widget], bind: Callable[[Gtk.Widget, Any], None],
                   width: int = -1, expand: bool = False) -> None:
        """Columna con un widget propio; `bind(widget, dato)` lo rellena."""
        self._add(title, lambda _f, li: li.set_child(setup()),
                  lambda _f, li: bind(li.get_child(), _unwrap(li.get_item())), width, expand)

    def _add(self, title: str, setup, bind, width: int, expand: bool) -> None:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", setup)
        factory.connect("bind", bind)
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
        found, pos = self.store.find(obj)
        if found:
            self.store.items_changed(pos, 1, 1)

    def set_tree(self, children: list[tuple[Any, list[str]]]) -> None:
        self.store.splice(0, self.store.get_n_items(), [TreeRow(c) for c in children])

    def _children(self, item: Row) -> Gio.ListStore | None:
        from .models import tree_rows

        if not isinstance(item, TreeRow) or not item.node.is_dir:
            return None
        store = Gio.ListStore.new(Row)
        for c in (self._children_fn or tree_rows)(item.node):
            store.append(TreeRow(c))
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

    def tree_state(self) -> set[tuple[str, ...]]:
        """Rutas (nombres desde la raíz) de las filas desplegadas; sirve para reconstruir sin plegarlo todo."""
        keys: set[tuple[str, ...]] = set()
        for i in range(self.model.get_n_items()):
            row = self.model.get_row(i)
            if row is not None and row.is_expandable() and row.get_expanded():
                keys.add(_row_key(row))
        return keys

    def restore_tree_state(self, keys: set[tuple[str, ...]]) -> None:
        """Vuelve a desplegar las filas de `keys` (los hijos se insertan tras su padre, así que basta una pasada)."""
        if not keys:
            return
        i = 0
        while i < self.model.get_n_items():
            row = self.model.get_row(i)
            if row is not None and row.is_expandable() and _row_key(row) in keys:
                row.set_expanded(True)
            i += 1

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
        click.connect("pressed", self._popup)
        self.view.add_controller(click)

    def _popup(self, gesture: Gtk.GestureClick, _n: int, x: float, y: float) -> None:
        if self._menu_for is None:
            return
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


def _row_key(row: Gtk.TreeListRow) -> tuple[str, ...]:
    parts: list[str] = []
    r = row
    while r is not None:
        parts.append(r.get_item().node.name)
        r = r.get_parent()
    return tuple(reversed(parts))


def _data(item: Any) -> Any:
    return item if isinstance(item, TreeRow) else getattr(item, "data", item)


def confirm(parent: Gtk.Window, heading: str, body: str, ok_label: str, on_ok: Callable[[], None],
            destructive: bool = False) -> None:
    dlg = Adw.MessageDialog(transient_for=parent, heading=heading, body=body)
    dlg.add_response("cancel", "Cancelar")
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


SLSK_WARNING = ("Todo lo que compartas —también los canales y grupos de Telegram que elijas— lo podrá ver y "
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

        confirm(parent, "Compartir en Soulseek", SLSK_WARNING, "Lo entiendo, continuar", accepted)

    ctx.run(ctx.app.db.get_meta("slsk_warning_seen", "0"), decided)
