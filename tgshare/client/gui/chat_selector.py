"""Selector de chats que se comparten (PLAN.md 6.3)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ...common.i18n import _  # noqa: E402
from .context import GuiContext, error_text  # noqa: E402
from .models import ALL_TYPES, ChatEdit, ChatSelectorModel, private_warning, type_label  # noqa: E402
from .widgets import Table, confirm, pick_folder  # noqa: E402


class ChatSelector(Adw.Window):
    def __init__(self, parent: Gtk.Window, ctx: GuiContext, on_saved: Callable[[], None] = lambda: None):
        super().__init__(transient_for=parent, modal=True, default_width=860, default_height=600,
                         title=_("Elegir chats para compartir"))
        self.ctx, self.on_saved = ctx, on_saved
        self.model: ChatSelectorModel | None = None
        self.table = Table(multi=False)
        self.table.view.set_reorderable(False)
        self._build_columns()

        self.search = Gtk.SearchEntry(placeholder_text=_("Filtrar por nombre…"), hexpand=True)
        self.search.connect("search-changed", self._filter)
        self.status = Gtk.Label(label=_("Cargando tus chats…"), xalign=0, css_classes=["dim-label"])
        add_folder = Gtk.Button(label=_("Añadir carpeta…"))
        add_folder.set_tooltip_text(_("Comparte también una carpeta de tu disco, como en Soulseek"))
        add_folder.connect("clicked", lambda _b: pick_folder(self, _("Carpeta que compartir"), self._add_folder))
        remove_folder = Gtk.Button(label=_("Quitar carpeta"))
        remove_folder.connect("clicked", lambda _b: self._remove_folder())
        save = Gtk.Button(label=_("Guardar e indexar"), css_classes=["suggested-action"])
        save.connect("clicked", lambda _b: self._save())
        cancel = Gtk.Button(label=_("Cancelar"))
        cancel.connect("clicked", lambda _b: self.close())
        bar = Gtk.Box(spacing=8, margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        bar.append(add_folder)
        bar.append(remove_folder)
        bar.append(self.status)
        spacer = Gtk.Box(hexpand=True)
        bar.append(spacer)
        bar.append(cancel)
        bar.append(save)

        header = Adw.HeaderBar()
        header.set_title_widget(Gtk.Label(label=_("Elegir chats para compartir"), css_classes=["heading"]))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.search.set_margin_start(12)
        self.search.set_margin_end(12)
        body.append(self.search)
        body.append(self.table.widget)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(body)
        view.add_bottom_bar(bar)
        self.set_content(view)
        ctx.run(self._load(), self._loaded)

    async def _load(self) -> tuple[list[Any], bool]:
        rows = await self.ctx.app.list_chats()
        return rows, (await self.ctx.app.db.get_meta("private_warning_seen", "0")) == "1"

    def _loaded(self, res: tuple[list[Any], bool]) -> None:
        rows, warned = res
        self.model = ChatSelectorModel(rows, warned)
        self.status.set_text("" if rows else _("No perteneces a ningún grupo o canal (¿has iniciado sesión?)."))
        self._fill()

    def _fill(self) -> None:
        self.table.set_rows(self.model.visible())

    def _filter(self, entry: Gtk.SearchEntry) -> None:
        if self.model:
            self.model.filter = entry.get_text()
            self._fill()

    # ───── columnas ─────
    def _build_columns(self) -> None:
        t = self.table

        def check_setup() -> Gtk.Widget:
            return Gtk.CheckButton()

        def check_bind(w: Gtk.CheckButton, e: ChatEdit) -> None:
            if getattr(w, "_h", None):
                w.disconnect(w._h)
            w.set_active(e.shared)
            w.set_sensitive(e.can_share)
            w.set_tooltip_text(e.tooltip or None)
            w._h = w.connect("toggled", lambda b, e=e: self._toggled(b, e))

        t.widget_col(_("Compartir"), check_setup, check_bind, width=90)

        def title_setup() -> Gtk.Widget:
            return Gtk.Label(xalign=0, ellipsize=3)

        def title_bind(w: Gtk.Label, e: ChatEdit) -> None:
            w.set_text(e.title + ("" if e.available else "  " + _("(no disponible)")))
            w.set_tooltip_text(e.tooltip or None)
            w.set_sensitive(e.can_share or e.shared)

        t.widget_col(_("Título"), title_setup, title_bind, width=280, expand=True)
        t.widget_col(_("Tipo"), title_setup, lambda w, e: w.set_text(e.kind_text), width=100)

        def alias_setup() -> Gtk.Widget:
            return Gtk.Entry(placeholder_text=_("Nombre de carpeta (opcional)"), hexpand=True)

        def alias_bind(w: Gtk.Entry, e: ChatEdit) -> None:
            if getattr(w, "_h", None):
                w.disconnect(w._h)
            w.set_text(e.alias)
            w.set_sensitive(e.can_share)
            w._h = w.connect("changed", lambda ent, e=e: setattr(e, "alias", ent.get_text()))

        t.widget_col(_("Alias"), alias_setup, alias_bind, width=200)

        def types_setup() -> Gtk.Widget:
            return Gtk.MenuButton()

        def types_bind(w: Gtk.MenuButton, e: ChatEdit) -> None:
            w.set_label(e.types_text)
            w.set_sensitive(e.can_share)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=8, margin_bottom=8,
                          margin_start=8, margin_end=8)
            for kind in ALL_TYPES:
                cb = Gtk.CheckButton(label=type_label(kind), active=kind in e.types)

                def toggled(_c, kind=kind, e=e, w=w) -> None:
                    e.toggle_type(kind)
                    w.set_label(e.types_text)

                cb.connect("toggled", toggled)
                box.append(cb)
            w.set_popover(Gtk.Popover(child=box))

        t.widget_col(_("Tipos de archivo"), types_setup, types_bind, width=220)

    # ───── carpetas locales ─────
    def _add_folder(self, path: str) -> None:
        self.ctx.run(self.ctx.app.add_local_folder(path), lambda _id: self._reload(),
                     lambda e: self.ctx.toast(error_text(e)))

    def _remove_folder(self) -> None:
        sel = self.table.selected()
        if not sel or sel[0].kind != "folder":
            return self.ctx.toast(_("Selecciona una carpeta local de la lista."))
        chat = sel[0]
        confirm(self, _("Quitar carpeta"),
                _("«{title}» dejará de compartirse y se borrará su índice "
                  "(los archivos del disco no se tocan).", title=chat.title), _("Quitar"),
                lambda: self.ctx.run(self.ctx.app.remove_local_folder(chat.chat_id), lambda _r: self._reload()),
                destructive=True)

    def _reload(self) -> None:
        self.ctx.run(self._load(), self._loaded)

    # ───── acciones ─────
    def _toggled(self, button: Gtk.CheckButton, e: ChatEdit) -> None:
        want = button.get_active()
        if want and self.model.needs_warning(e):
            def accept() -> None:
                self.model.warned = True
                self.ctx.run(self.ctx.app.db.set_meta("private_warning_seen", "1"))
                self.model.set_shared(e, True)

            def refuse() -> None:
                button.set_active(False)

            dlg = Adw.MessageDialog(transient_for=self, heading=_("¿Compartir este grupo?"), body=private_warning())
            dlg.add_response("cancel", _("Cancelar"))
            dlg.add_response("ok", _("Compartir"))
            dlg.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
            dlg.connect("response", lambda _d, r: accept() if r == "ok" else refuse())
            dlg.present()
            return
        if not self.model.set_shared(e, want):
            button.set_active(False)

    def _save(self) -> None:
        changes = self.model.changes() if self.model else {}
        if not changes:
            return self.close()
        unshared = [c for c in self.model.edits if c.dirty and not c.shared and c.shared0]

        def go() -> None:
            self.ctx.run(self.ctx.app.apply_selection(changes), lambda _r: (self.on_saved(), self.close()))

        if unshared:
            confirm(self, _("Dejar de compartir"),
                    _("Los chats desmarcados dejarán de verse en tus compartidos "
                      "(el índice se conserva por si los vuelves a marcar)."), _("Guardar"), go)
        else:
            go()
