"""Pestaña «Deseos»: búsquedas que se repiten solas y avisan cuando aparece algo nuevo (Fase 9)."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from ..events import WishHit  # noqa: E402
from .context import GuiContext  # noqa: E402
from .models import WishHitRow, WishHitsModel  # noqa: E402
from .widgets import Row, Table  # noqa: E402


class WishlistTab(Gtk.Box):
    def __init__(self, ctx: GuiContext, notify):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                         margin_start=8, margin_end=8)
        self.ctx, self.notify = ctx, notify
        self.hits = WishHitsModel()

        self.entry = Gtk.Entry(placeholder_text="Algo que quieras encontrar (p. ej. «daft punk discovery»)…",
                               hexpand=True)
        self.entry.connect("activate", lambda _e: self._add())
        add = Gtk.Button(label="Añadir deseo", css_classes=["suggested-action"])
        add.connect("clicked", lambda _b: self._add())
        now = Gtk.Button(label="Buscar ahora")
        now.connect("clicked", lambda _b: self._run_now())
        bar = Gtk.Box(spacing=6)
        for w in (self.entry, add, now):
            bar.append(w)
        self.append(bar)
        self.append(Gtk.Label(label="Se buscan automáticamente cada cierto tiempo (Ajustes → Transferencias) y te "
                              "avisamos de lo que sea nuevo.", xalign=0, css_classes=["dim-label"]))

        self.wishes = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self.append(self.wishes)

        self.append(Gtk.Label(label="Encontrado", xalign=0, css_classes=["heading"], margin_top=6))
        self.table = Table()
        for i, (h, w, x) in enumerate([("Deseo", 140, 0.0), ("Usuario", 110, 0.0), ("Carpeta", 220, 0.0),
                                       ("Archivo", 300, 0.0), ("Tamaño", 90, 1.0)]):
            self.table.text_col(h, i, width=w, expand=(h == "Archivo"), xalign=x)
        self.table.on_activate(lambda r: self._download([r]))
        self.table.set_menu(lambda: [("Descargar", lambda: self._download(self.table.selected()))]
                            if self.table.selected() else [])
        self.append(self.table.widget)
        ctx.on(WishHit, self._on_hit)
        self.refresh()

    def refresh(self) -> None:
        self.ctx.run(self.ctx.app.list_wishes(), self._show)

    def _show(self, rows) -> None:
        child = self.wishes.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.wishes.remove(child)
            child = nxt
        for w in rows:
            line = Gtk.Box(spacing=8, margin_top=6, margin_bottom=6, margin_start=10, margin_end=10)
            sw = Gtk.Switch(active=bool(w["enabled"]), valign=Gtk.Align.CENTER)
            sw.connect("notify::active", lambda s, _p, wid=w["id"]: self.ctx.run(
                self.ctx.app.set_wish_enabled(wid, s.get_active())))
            line.append(sw)
            line.append(Gtk.Label(label=w["query"], xalign=0, hexpand=True))
            rm = Gtk.Button(icon_name="user-trash-symbolic", css_classes=["flat"])
            rm.set_tooltip_text("Quitar")
            rm.connect("clicked", lambda _b, wid=w["id"]: self.ctx.run(
                self.ctx.app.remove_wish(wid), lambda _r: self.refresh()))
            line.append(rm)
            self.wishes.append(line)

    def _add(self) -> None:
        q = self.entry.get_text().strip()
        if not q:
            return
        self.entry.set_text("")
        self.ctx.run(self.ctx.app.add_wish(q), lambda _id: self.refresh())

    def _run_now(self) -> None:
        self.ctx.run(self.ctx.app.run_wishes(), lambda n: self.ctx.toast(
            f"Buscando {n} deseo(s)…" if n else "No hay deseos activos o no estás conectado a Soulseek."))

    def _on_hit(self, hit: WishHit) -> None:
        for row in self.hits.add(hit):
            self.table.append(row)
        self.notify(f"Deseo «{hit.query}»: {len(hit.items)} archivo(s) nuevo(s) de {hit.user}")

    def _download(self, rows: list[WishHitRow]) -> None:
        for r in rows:
            self.ctx.run(self.ctx.app.download(r.user, r.item),
                         lambda _id, n=r.name: self.ctx.toast(f"En cola: {n}"))


__all__ = ["WishlistTab", "Row"]
