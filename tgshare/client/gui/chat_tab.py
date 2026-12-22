"""Pestaña «Chat»: salas y mensajes privados de Soulseek."""
from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from ...common.i18n import _  # noqa: E402
from ..events import (  # noqa: E402
    PmReceived,
    RoomListEvent,
    RoomMessage,
    RoomPresenceEvent,
    RoomUsersEvent,
    SlskStatus,
)
from .context import GuiContext  # noqa: E402
from .models import ChatModel, ChatMsg, Conversation  # noqa: E402
from .widgets import attach_user_menu  # noqa: E402


class ChatTab(Gtk.Box):
    def __init__(self, window: Gtk.Window, ctx: GuiContext, notify: Callable[[str], None],
                 show: Callable[[], None], browse_user: Callable[[str], None] = lambda _u: None):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.window, self.ctx, self.notify, self.show = window, ctx, notify, show
        self.browse_user = browse_user
        self.model = ChatModel(ctx.app.cfg.slsk_username)

        # barra lateral: conversaciones + entrar en sala + salas públicas
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                       margin_start=8, margin_end=8, width_request=230)
        self.room_entry = Gtk.Entry(placeholder_text=_("Entrar en una sala…"))
        self.room_entry.connect("activate", lambda _e: self._join_typed())
        side.append(self.room_entry)
        self.convs = Gtk.ListBox(css_classes=["navigation-sidebar"], vexpand=True)
        self.convs.connect("row-selected", self._on_selected)
        side.append(Gtk.ScrolledWindow(child=self.convs, vexpand=True, min_content_height=80))
        # salas públicas: lista integrada (sin ventanas emergentes), como en SoulseekQt
        head_pub = Gtk.Box(spacing=6)
        head_pub.append(Gtk.Label(label=_("Salas públicas"), xalign=0, hexpand=True, css_classes=["heading"]))
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", css_classes=["flat"], tooltip_text=_("Actualizar la lista"))
        refresh.connect("clicked", lambda _b: self._refresh_rooms())
        head_pub.append(refresh)
        side.append(head_pub)
        self.room_filter = Gtk.SearchEntry(placeholder_text=_("Filtrar salas…"))
        self.room_filter.connect("search-changed", lambda _e: self._show_rooms())
        side.append(self.room_filter)
        self.rooms_list = Gtk.ListBox(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.NONE,
                                      activate_on_single_click=True)
        self.rooms_list.connect("row-activated", self._on_room_activated)
        side.append(Gtk.ScrolledWindow(child=self.rooms_list, vexpand=True, min_content_height=120))
        self._rooms: list[dict] = []
        self.append(side)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        # centro: mensajes
        center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True, margin_top=8,
                         margin_bottom=8, margin_start=8, margin_end=8)
        self.title = Gtk.Label(label=_("Entra en una sala o abre un mensaje privado"), xalign=0,
                               css_classes=["heading"])
        close = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat"])
        close.set_tooltip_text(_("Cerrar conversación (en un privado, borra su historial)"))
        close.connect("clicked", lambda _b: self._close_current())
        head = Gtk.Box(spacing=6)
        self.title.set_hexpand(True)
        head.append(self.title)
        head.append(close)
        center.append(head)
        self.msgs = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                            margin_start=8, margin_end=8, valign=Gtk.Align.END)
        self.scroll = Gtk.ScrolledWindow(child=self.msgs, vexpand=True, hexpand=True)
        self.scroll.add_css_class("chat-view")
        center.append(self.scroll)
        self.entry = Gtk.Entry(placeholder_text=_("Escribe un mensaje y pulsa Intro…"), sensitive=False)
        self.entry.connect("activate", lambda _e: self._send())
        center.append(self.entry)
        self.append(center)

        # derecha: usuarios de la sala
        self.users = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        users_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=8, margin_bottom=8, margin_end=8,
                            width_request=170)
        users_box.append(Gtk.Label(label=_("En la sala"), xalign=0, css_classes=["heading"]))
        users_box.append(Gtk.ScrolledWindow(child=self.users, vexpand=True))
        self.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.append(users_box)

        ctx.on(RoomMessage, lambda e: self._changed(self.model.on_room_message(e.room, e.user, e.text)))
        ctx.on(RoomUsersEvent, lambda e: self._changed(self.model.on_users(e.room, e.users)))
        ctx.on(RoomPresenceEvent,
               lambda e: self._changed(self.model.on_presence(e.room, e.user, e.joined)))
        ctx.run(ctx.app.pm_history(), self._restore, lambda _e: None)  # el chat vuelve como se dejó
        ctx.on(PmReceived, self._on_pm)
        ctx.on(RoomListEvent, self._on_room_list)
        ctx.on(SlskStatus, self._on_status)

    def _restore(self, rows) -> None:
        self.model.load_history(rows)
        self._rebuild()

    # ───── acciones ─────
    def open_pm(self, user: str) -> None:
        c = self.model.open_pm(user)
        self.model.select(c.key)
        self.show()
        self._rebuild()
        self.entry.grab_focus()

    def join_room(self, room: str) -> None:
        room = room.strip()
        if not room:
            return
        self.ctx.run(self.ctx.app.join_room(room))
        self.model.select(self.model.open_room(room).key)
        self._rebuild()

    def _join_typed(self) -> None:
        self.join_room(self.room_entry.get_text())
        self.room_entry.set_text("")

    def _send(self) -> None:
        text = self.entry.get_text().strip()
        c = self.model.convs.get(self.model.current or "")
        if not text or c is None:
            return
        self.entry.set_text("")
        if c.kind == "room":
            self.ctx.run(self.ctx.app.say(c.name, text))  # el servidor nos devuelve el mensaje a todos, incluido a ti
        else:
            def sent(_r) -> None:
                self._changed(self.model.on_own_pm(c.name, text))

            self.ctx.run(self.ctx.app.send_pm(c.name, text), sent)

    def _close_current(self) -> None:
        key = self.model.current
        c = self.model.convs.get(key or "")
        if c is None:
            return
        if c.kind == "room":
            self.ctx.run(self.ctx.app.leave_room(c.name))
        else:
            self.ctx.run(self.ctx.app.forget_pms(c.name))  # cerrar un privado borra su historial guardado
        self.model.close(key)
        self._rebuild()

    # ───── eventos ─────
    def _on_pm(self, e: PmReceived) -> None:
        c = self.model.on_pm(e.user, e.text)
        if c.key != self.model.current:
            self.notify(_("Mensaje privado de {user}", user=e.user))
        self._changed(c)

    def _on_status(self, e: SlskStatus) -> None:
        self.entry.set_sensitive(e.connected and self.model.current is not None)
        if e.connected:
            self._refresh_rooms()

    def _connected(self) -> bool:
        return self.ctx.app.slsk is not None

    def _on_room_list(self, e: RoomListEvent) -> None:
        self._rooms = list(e.rooms)
        self._show_rooms()

    def _refresh_rooms(self) -> None:
        if self._connected():
            self.ctx.run(self.ctx.app.list_rooms())

    def _show_rooms(self) -> None:
        child = self.rooms_list.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.rooms_list.remove(child)
            child = nxt
        q = self.room_filter.get_text().strip().lower()
        rooms = sorted((r for r in self._rooms if q in r["name"].lower()),
                       key=lambda r: (-int(r.get("users") or 0), r["name"].lower()))
        for r in rooms[:300]:  # las redes grandes tienen miles de salas; el filtro busca entre todas
            row = Gtk.ListBoxRow(tooltip_text=r["name"])
            row.room = r["name"]
            row.set_child(Gtk.Label(label=f"{r['name']}  ({r['users']})", xalign=0, ellipsize=Pango.EllipsizeMode.END,
                                    margin_top=4, margin_bottom=4, margin_start=8))
            self.rooms_list.append(row)

    def _on_room_activated(self, _box, row) -> None:
        name = getattr(row, "room", None)
        if name:
            self.join_room(name)

    # ───── vista ─────
    def _changed(self, c: Conversation) -> None:
        self._rebuild(only_text=c.key in {k for k in self.model.convs} and c.key == self.model.current)

    def _rebuild(self, only_text: bool = False) -> None:
        cur = self.model.convs.get(self.model.current or "")
        if not only_text:
            child = self.convs.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.convs.remove(child)
                child = nxt
            for c in self.model.convs.values():
                label = c.title + (f"  ({c.unread})" if c.unread else "")
                row = Gtk.ListBoxRow(child=Gtk.Label(label=label, xalign=0, margin_top=6, margin_bottom=6,
                                                     margin_start=8))
                row.key = c.key
                self.convs.append(row)
                if c.key == self.model.current:
                    self.convs.select_row(row)
        self.title.set_text(cur.title if cur else _("Entra en una sala o abre un mensaje privado"))
        self._render(cur)
        self.entry.set_sensitive(cur is not None and self._connected())
        child = self.users.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.users.remove(child)
            child = nxt
        for u in (cur.users if cur and cur.kind == "room" else []):
            lbl = Gtk.Label(label=u, xalign=0, margin_start=6, margin_top=2, margin_bottom=2)
            if u != self.model.me:
                attach_user_menu(lbl, u, self.browse_user, self.open_pm)
            self.users.append(lbl)

    def _render(self, cur: Conversation | None) -> None:
        child = self.msgs.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.msgs.remove(child)
            child = nxt
        for m in (cur.msgs if cur else [])[-200:]:
            self.msgs.append(self._bubble(m))
        adj = self.scroll.get_vadjustment()
        GLib.idle_add(lambda: (adj.set_value(adj.get_upper()), False)[1])

    def _bubble(self, m: ChatMsg) -> Gtk.Widget:
        if m.kind == "system":
            return Gtk.Label(label=m.text, halign=Gtk.Align.CENTER, wrap=True, css_classes=["chat-system"])
        mine = m.kind == "me"
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, halign=Gtk.Align.END if mine else Gtk.Align.START)
        box.add_css_class("bubble")
        box.add_css_class("bubble-me" if mine else "bubble-other")
        head = Gtk.Box(spacing=8)
        head.append(Gtk.Box(css_classes=["avatar"], width_request=22, height_request=22, hexpand=False,
                            halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER))
        head.get_first_child().append(Gtk.Label(label=(m.user[:1] or "?").upper(), halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, hexpand=True))
        name = Gtk.Label(label=m.user, css_classes=["heading"])
        if not mine:
            attach_user_menu(name, m.user, self.browse_user, self.open_pm)
        head.append(name)
        head.append(Gtk.Label(label=m.stamp, css_classes=["caption"]))
        box.append(head)
        box.append(Gtk.Label(label=m.text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True,
                             max_width_chars=60))
        return box

    def _on_selected(self, _box, row) -> None:
        key = getattr(row, "key", None)
        if key and key != self.model.current:
            self.model.select(key)
            self._rebuild()
