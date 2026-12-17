"""Asistente de primer arranque: api_id/hash → QR (o teléfono → código) → 2FA → cuenta de ChiquiSeek (PLAN.md 6.2)."""
from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from ..qr import qr_png  # noqa: E402
from ..telegram.source import NeedPassword  # noqa: E402
from .context import GuiContext, error_text  # noqa: E402
from .widgets import ask_slsk_warning, error_label, show_error  # noqa: E402

STEPS = ("api", "qr", "phone", "code", "password", "account")


class Wizard(Adw.Window):
    """`start` = primer paso a mostrar según el estado. `on_done` se llama cuando hay hub conectado."""

    def __init__(self, parent: Gtk.Window | None, ctx: GuiContext, start: str, on_done: Callable[[], None]):
        super().__init__(transient_for=parent, modal=True, default_width=460, default_height=560,
                         title="Bienvenido a ChiquiSeek")
        self.ctx, self.on_done = ctx, on_done
        self.phone = ""
        self._qr_fut = None
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT)
        self.errors: dict[str, Gtk.Label] = {}
        self.buttons: dict[str, Gtk.Button] = {}
        self._build_api()
        self._build_qr()
        self._build_phone()
        self._build_code()
        self._build_password()
        self._build_account()
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        view.set_content(self.stack)
        self.set_content(view)
        self.connect("close-request", lambda _w: self._stop_qr() or False)
        self.go(start)

    # ───── piezas comunes ─────
    def _page(self, name: str, title: str, text: str, rows: list[Gtk.Widget], button: str,
              handler: Callable[[], None], skip: str | None = None) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=18, margin_bottom=24,
                      margin_start=24, margin_end=24)
        step = STEPS.index(name) + 1 if name in STEPS else 1
        box.append(Gtk.Label(label=f"Paso {step} de {len(STEPS)}", xalign=0, css_classes=["caption", "dim-label"]))
        box.append(Gtk.Label(label=title, xalign=0, css_classes=["title-2"]))
        box.append(Gtk.Label(label=text, xalign=0, wrap=True, css_classes=["dim-label"]))
        group = Adw.PreferencesGroup()
        for r in rows:
            group.add(r)
        box.append(group)
        err = error_label()
        self.errors[name] = err
        box.append(err)
        btn = Gtk.Button(label=button, css_classes=["suggested-action", "pill"], halign=Gtk.Align.CENTER)
        btn.connect("clicked", lambda _b: handler())
        self.buttons[name] = btn
        box.append(btn)
        if skip:
            s = Gtk.Button(label=skip, css_classes=["flat"], halign=Gtk.Align.CENTER)
            s.connect("clicked", lambda _b: self.close())
            box.append(s)
        self.stack.add_named(box, name)
        return box

    def go(self, step: str) -> None:
        if step != "qr":
            self._stop_qr()
        self.stack.set_visible_child_name(step)
        if step == "qr":
            self._start_qr()

    def _busy(self, step: str, busy: bool) -> None:
        self.buttons[step].set_sensitive(not busy)

    def _call(self, step: str, coro, ok: Callable[[object], None]) -> None:
        show_error(self.errors[step], None)
        self._busy(step, True)

        def fail(exc: BaseException) -> None:
            self._busy(step, False)
            show_error(self.errors[step], error_text(exc))

        def good(res: object) -> None:
            self._busy(step, False)
            ok(res)

        self.ctx.run(coro, good, fail)

    # ───── 1. api_id / api_hash ─────
    def _build_api(self) -> None:
        self.api_id = Adw.EntryRow(title="api_id")
        self.api_hash = Adw.PasswordEntryRow(title="api_hash")
        self.api_id.set_text(str(self.ctx.app.cfg.api_id or ""))
        self._page("api", "Tu acceso a Telegram",
                   "ChiquiSeek usa tu propia cuenta de Telegram. Crea un api_id y un api_hash en "
                   "my.telegram.org → «API development tools». Se recomienda una cuenta secundaria: el "
                   "archivo de sesión da acceso completo a la cuenta.",
                   [self.api_id, self.api_hash], "Continuar", self._api_next)

    def _api_next(self) -> None:
        try:
            api_id = int(self.api_id.get_text().strip())
        except ValueError:
            return show_error(self.errors["api"], "El api_id debe ser un número.")
        api_hash = self.api_hash.get_text().strip()
        if not api_hash:
            return show_error(self.errors["api"], "Falta el api_hash.")
        app = self.ctx.app

        async def run() -> str:
            app.set_api(api_id, api_hash)
            return await app.connect_telegram()

        self._call("api", run(), lambda st: self.go("qr" if st == "need_login" else "account"))

    # ───── 2. código QR (como en Telegram Desktop) ─────
    def _build_qr(self) -> None:
        box = self._page("qr", "Inicia sesión en Telegram",
                         "En el móvil abre Telegram → Ajustes → Dispositivos → Vincular dispositivo de escritorio "
                         "y escanea este código. Se renueva solo.",
                         [], "Generar un código nuevo", self._start_qr)
        self.qr_pic = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True, halign=Gtk.Align.CENTER,
                                  width_request=260, height_request=260)
        text = box.get_first_child().get_next_sibling().get_next_sibling()
        box.insert_child_after(self.qr_pic, text)
        phone = Gtk.Button(label="Prefiero usar mi teléfono", css_classes=["flat"], halign=Gtk.Align.CENTER)
        phone.connect("clicked", lambda _b: self.go("phone"))
        box.append(phone)

    def _show_qr(self, url: str) -> None:
        self.qr_pic.set_paintable(Gdk.Texture.new_from_bytes(GLib.Bytes.new(qr_png(url))))

    def _start_qr(self) -> None:
        self._stop_qr()
        show_error(self.errors["qr"], None)
        app, post = self.ctx.app, self.ctx.bridge.post

        async def run() -> str:
            try:
                async for url in app.qr_login():
                    post(lambda u=url: self._show_qr(u))
            except NeedPassword:
                return "need_password"
            return "connected"

        def fail(exc: BaseException) -> None:
            show_error(self.errors["qr"], error_text(exc))

        self._qr_fut = self.ctx.bridge.submit(
            run(), lambda st: self.go("password" if st == "need_password" else "account"), fail)

    def _stop_qr(self) -> None:
        if self._qr_fut is not None:
            self._qr_fut.cancel()
            self._qr_fut = None

    # ───── 2b. teléfono (alternativa) ─────
    def _build_phone(self) -> None:
        self.phone_row = Adw.EntryRow(title="Teléfono con prefijo (+34…)")
        self._page("phone", "Inicia sesión en Telegram", "Telegram te enviará un código a tu aplicación.",
                   [self.phone_row], "Enviar código", self._phone_next)
        back = Gtk.Button(label="Volver al código QR", css_classes=["flat"], halign=Gtk.Align.CENTER)
        back.connect("clicked", lambda _b: self.go("qr"))
        self.stack.get_child_by_name("phone").append(back)

    def _phone_next(self) -> None:
        self.phone = self.phone_row.get_text().strip()
        if not self.phone:
            return show_error(self.errors["phone"], "Escribe tu teléfono.")
        self._call("phone", self.ctx.app.send_code(self.phone), lambda _r: self.go("code"))

    # ───── 3. código ─────
    def _build_code(self) -> None:
        self.code_row = Adw.EntryRow(title="Código recibido")
        self._page("code", "Código de verificación", "Escribe el código que te ha llegado a Telegram.",
                   [self.code_row], "Entrar", self._code_next)

    def _code_next(self) -> None:
        code = self.code_row.get_text().strip()
        self._call("code", self.ctx.app.sign_in(self.phone, code),
                   lambda st: self.go("password" if st == "need_password" else "account"))

    # ───── 4. 2FA ─────
    def _build_password(self) -> None:
        self.pw_row = Adw.PasswordEntryRow(title="Contraseña de verificación en dos pasos")
        self._page("password", "Verificación en dos pasos", "Tu cuenta tiene una contraseña adicional.",
                   [self.pw_row], "Entrar", self._password_next)

    def _password_next(self) -> None:
        self._call("password", self.ctx.app.sign_in_password(self.pw_row.get_text()),
                   lambda _r: self.go("account"))

    # ───── 5. cuenta tgshare ─────
    def _build_account(self) -> None:
        cfg = self.ctx.app.cfg
        self.hub_row = Adw.EntryRow(title="Dirección del hub (wss://…)")
        self.hub_row.set_text(cfg.hub_url)
        # Como en SoulseekQt: con un hub por defecto el servidor queda oculto en «Avanzado».
        self.advanced = Adw.ExpanderRow(title="Avanzado", subtitle="Elegir otra red (servidor hub)")
        self.advanced.add_row(self.hub_row)
        self.advanced.set_expanded(not cfg.hub_url)
        self.user_row = Adw.EntryRow(title="Nombre de usuario")
        self.user_row.set_text(cfg.username)
        self.user_pw = Adw.PasswordEntryRow(title="Contraseña (6–128 caracteres)")
        self.register_row = Adw.SwitchRow(title="Crear cuenta nueva", subtitle="Primera vez en esta red")
        self.register_row.set_active(not cfg.username)
        self.hub_switch = Adw.SwitchRow(title="Red ChiquiSeek (hub)", subtitle="La red privada de esta aplicación")
        self.hub_switch.set_active(bool(cfg.hub_url))  # sin hub configurado, solo Soulseek por defecto
        self.slsk_switch = Adw.SwitchRow(title="Red Soulseek", subtitle="La red pública de Soulseek, sin servidor "
                                         "propio")
        self.slsk_switch.set_active(cfg.slsk_enabled or not cfg.hub_url)
        self.slsk_user_row = Adw.EntryRow(title="Usuario de Soulseek")
        self.slsk_user_row.set_text(cfg.slsk_username)
        self.slsk_pw_row = Adw.PasswordEntryRow(title="Contraseña de Soulseek (se crea la cuenta si el nombre está libre)")
        self._hub_rows = [self.user_row, self.user_pw, self.register_row, self.advanced]
        self._slsk_rows = [self.slsk_user_row, self.slsk_pw_row]
        self.hub_switch.connect("notify::active", lambda *_: self._sync_net_rows())
        self.slsk_switch.connect("notify::active", lambda *_: self._sync_net_rows())
        self._page("account", "Tus redes",
                   "Elige a qué redes entrar. Tu identidad en cada una es independiente y las contraseñas no se "
                   "guardan en el disco.",
                   [self.hub_switch, *self._hub_rows, self.slsk_switch, *self._slsk_rows], "Entrar",
                   self._account_next)
        self._sync_net_rows()

    def _sync_net_rows(self) -> None:
        for r in self._hub_rows:
            r.set_sensitive(self.hub_switch.get_active())
        for r in self._slsk_rows:
            r.set_sensitive(self.slsk_switch.get_active())

    def _account_next(self) -> None:
        app = self.ctx.app
        use_hub, use_slsk = self.hub_switch.get_active(), self.slsk_switch.get_active()
        err = self.errors["account"]
        if not (use_hub or use_slsk):
            return show_error(err, "Activa al menos una red.")
        name, pw = self.user_row.get_text().strip(), self.user_pw.get_text()
        if use_hub and (not name or not pw):
            return show_error(err, "Escribe tu usuario y contraseña de ChiquiSeek.")
        sname, spw = self.slsk_user_row.get_text().strip(), self.slsk_pw_row.get_text()
        if use_slsk and (not sname or not spw):
            return show_error(err, "Escribe tu usuario y contraseña de Soulseek.")
        if use_hub:
            app.cfg.hub_url = self.hub_row.get_text().strip()
        register = self.register_row.get_active()

        async def run() -> None:
            if use_hub:
                await app.connect_hub(name, pw, register)
            if use_slsk:
                await app.connect_slsk(sname, spw)

        def go() -> None:
            self._call("account", run(), self._done)

        if use_slsk:
            ask_slsk_warning(self, self.ctx, go)
        else:
            go()

    def _done(self, _res: object) -> None:
        self.close()
        self.on_done()
