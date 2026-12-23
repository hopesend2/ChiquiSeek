"""`App`: crea y conecta todos los servicios del cliente (PLAN.md 7.10). Sin ningún toolkit gráfico.

La GUI (y los tests) solo hablan con esta clase y con el `EventBus`: login de Telegram, índice de archivos,
sesión de Soulseek, lista de deseos y guardado de la configuración.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from pathlib import Path
from typing import Any

from ..common.i18n import _
from ..common.tasks import spawn
from . import credentials
from .config import Config, Paths, save_config
from .db import Database
from .events import EventBus, SearchResults, SharesChanged, TelegramStatus, WishHit
from .shares.export import export_items
from .shares.indexer import Indexer
from .shares.live_sync import LiveSync
from .shares.local_indexer import LocalIndexer
from .shares.tree import ShareTree
from .slsk.net import LoginRejected, SlskNet
from .telegram.source import (
    FloodWait,
    NeedPassword,
    SessionInvalid,
    TelegramSource,
    TelegramUnavailable,
)
from .transfers.cache import FileCache
from .transfers.streamer import Streamer
from .transfers.uploads import UploadManager

log = logging.getLogger(__name__)

GB = 1024**3


class IgnoredUser(Exception):
    """Se intentó descargar de un usuario que tienes ignorado."""


class App:
    def __init__(self, paths: Paths, cfg: Config, source_factory, bus: EventBus | None = None, *,
                 tg_retry: tuple[float, float] = (5.0, 120.0)):
        self.paths, self.cfg, self.bus = paths, cfg, bus or EventBus()
        self._source_factory = source_factory
        self._tg_retry = tg_retry
        self._retry_task: asyncio.Task | None = None
        self._wish_toks: dict[str, int] = {}  # tok de búsqueda -> id del deseo
        self._wish_task: asyncio.Task | None = None
        self.db: Database | None = None
        self.source: TelegramSource | None = None
        self.tree: ShareTree | None = None
        self.cache: FileCache | None = None
        self.streamer: Streamer | None = None
        self.uploads: UploadManager | None = None
        self.indexer: Indexer | None = None
        self.live: LiveSync | None = None
        self.local: LocalIndexer | None = None
        self.slsk: SlskNet | None = None
        self.slsk_wish_gap = 10.0  # s mínimos entre dos búsquedas de deseos en Soulseek
        self._slsk_last_search = 0.0
        self.tg_state = "no_api"
        self._live_started = False
        self._tasks: set[asyncio.Task] = set()

    # ───────────── ciclo de vida ─────────────
    async def start(self) -> None:
        self.paths.ensure()
        self.db = await Database.open(self.paths.db)
        self.tree = ShareTree(self.db, self.bus)
        self.bus.subscribe(SearchResults, self._on_wish_results)
        self.local = LocalIndexer(self.db, self.bus)
        self.cache = FileCache(self.paths.cache, self.cfg.cache_max_gb * GB)
        self.cache.cleanup()
        self.uploads = UploadManager(
            self.db, _NoStreamer(self.cache), self.bus, daily_limit_bytes=self.cfg.tg_daily_limit_gb * GB)
        await self.uploads.load_usage()
        await self.connect_telegram()

    def _spawn(self, coro) -> None:
        spawn(coro, owner=self._tasks)

    async def stop(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.disconnect_slsk()
        if self.source:
            try:
                await self.source.disconnect()
            except Exception:
                log.exception("al desconectar Telegram")
        if self.uploads:
            await self.uploads.save_usage()
        if self.db:
            await self.db.close()

    # ───────────── Telegram ─────────────
    def _set_tg(self, state: str, reason: str | None = None) -> None:
        self.tg_state = state
        self.bus.emit(TelegramStatus(state, reason))

    def set_api(self, api_id: int, api_hash: str) -> None:
        self.cfg.api_id, self.cfg.api_hash = api_id, api_hash
        self.cfg.api_builtin = False
        save_config(self.paths, self.cfg)

    async def connect_telegram(self) -> str:
        """Conecta con Telegram si hay api_id/hash; devuelve tg_state."""
        if not self.cfg.api_id or not self.cfg.api_hash:
            self._set_tg("no_api")
            return self.tg_state
        if self.source is None:
            self.source = self._source_factory(self.paths, self.cfg)
            self.streamer = Streamer(self.source, self.cache, self.db, self.bus)
            self.uploads.streamer = self.streamer
            self.streamer.on_telegram_bytes = self.uploads.count_bytes
            self.indexer = Indexer(self.db, self.source, self.bus)
            self.live = LiveSync(self.db, self.source, self.bus)
        try:
            await self.source.connect()
            if await self.source.is_authorized():
                await self._tg_ready()
            else:
                self._set_tg("need_login")
        except SessionInvalid as e:
            log.warning("sesión de Telegram no válida (%s): hay que volver a iniciar sesión", e)
            self._set_tg("need_login", _("sesión caducada o revocada"))
        except FloodWait as e:
            self._set_tg("offline", _("Telegram pide esperar {s} s", s=e.seconds))
            self._schedule_tg_retry(first_delay=e.seconds + 1)
        except TelegramUnavailable as e:
            self._set_tg("offline", str(e))
            self._schedule_tg_retry()
        except Exception as e:
            log.exception("error inesperado al conectar con Telegram")
            self._set_tg("offline", f"{type(e).__name__}: {e}")
            self._schedule_tg_retry()
        return self.tg_state

    def _schedule_tg_retry(self, first_delay: float | None = None) -> None:
        """Sin conexión con Telegram: reintenta con espera creciente hasta conectar.
        `first_delay` fija la primera espera (p. ej. la que pide un FloodWait)."""
        if self._retry_task is not None and not self._retry_task.done():
            return

        async def loop() -> None:
            delay, top = self._tg_retry
            wait = delay if first_delay is None else first_delay
            while self.tg_state == "offline":
                await asyncio.sleep(wait)
                delay = min(delay * 2, top)
                wait = delay
                try:
                    await self.connect_telegram()
                except Exception:
                    log.exception("fallo en el reintento de conexión con Telegram")

        self._retry_task = spawn(loop(), name="reintento de Telegram", owner=self._tasks)

    async def send_code(self, phone: str) -> None:
        await self.source.send_code(phone)

    async def sign_in(self, phone: str, code: str) -> str:
        """Devuelve 'connected' o 'need_password'. Lanza BadCode."""
        try:
            await self.source.sign_in(phone, code)
        except NeedPassword:
            return "need_password"
        await self._tg_ready()
        return "connected"

    async def qr_login(self) -> AsyncIterator[str]:
        """Login por QR: emite las URLs a mostrar (se renuevan solas) y termina con la sesión iniciada.
        Lanza NeedPassword si hay 2FA (seguir con `sign_in_password`)."""
        async with aclosing(self.source.qr_login()) as urls:
            async for url in urls:
                yield url
        await self._tg_ready()

    async def sign_in_password(self, password: str) -> None:
        await self.source.sign_in_password(password)  # BadPassword si no es
        await self._tg_ready()

    async def _tg_ready(self) -> None:
        if not self._live_started:
            self.live.start()
            self._live_started = True
        self._set_tg("connected")
        try:
            await self.indexer.refresh_chats()
        except SessionInvalid as e:
            log.warning("sesión de Telegram no válida (%s): hay que volver a iniciar sesión", e)
            self._set_tg("need_login", _("sesión caducada o revocada"))
            return
        except FloodWait as e:
            self._set_tg("offline", _("Telegram pide esperar {s} s", s=e.seconds))
            self._schedule_tg_retry(first_delay=e.seconds + 1)
            return
        except TelegramUnavailable as e:
            self._set_tg("offline", str(e))
            self._schedule_tg_retry()
            return
        self.bus.emit(SharesChanged())
        self.reindex()  # archivos nuevos desde la última vez (incremental) y chats migrados

    async def list_chats(self) -> list[Any]:
        """Chats del usuario (refresca desde Telegram si hay sesión; si no, los últimos conocidos)."""
        if self.tg_state == "connected":
            await self.indexer.refresh_chats()
        return await self.db.list_chats()

    # ───────────── compartidos e indexado ─────────────
    async def set_chat_shared(self, chat_id: int, shared: bool, alias: str | None = None,
                              types: list[str] | None = None) -> None:
        await self.db.set_shared(chat_id, shared, alias=alias, types=types)
        self.bus.emit(SharesChanged(chat_id))

    async def apply_selection(self, selection: dict[int, tuple[bool, str | None, list[str] | None]]) -> None:
        """«Guardar e indexar»: aplica todos los cambios del selector y lanza el indexado en segundo plano."""
        for chat_id, (shared, alias, types) in selection.items():
            await self.set_chat_shared(chat_id, shared, alias, types)
        self.reindex()

    async def add_local_folder(self, path: str | Path, alias: str | None = None) -> int:
        """Comparte una carpeta del disco (como en Soulseek). Devuelve su id de «chat»."""
        chat_id = await self.local.add_folder(path, alias)
        await self.set_chat_shared(chat_id, True, alias=alias)
        self.reindex()
        return chat_id

    async def remove_local_folder(self, chat_id: int) -> None:
        await self.db.remove_folder(chat_id)
        self.bus.emit(SharesChanged(chat_id))

    def reindex(self) -> None:
        """Indexa (de forma incremental) los chats de Telegram y las carpetas locales compartidas."""
        self._spawn(self.local.index_all())
        if self.indexer is None or self.tg_state != "connected":
            return

        async def run() -> None:
            try:
                await self.indexer.index_all()
            except TelegramUnavailable as e:
                self._set_tg("offline", str(e))
                self._schedule_tg_retry()

        self._spawn(run())

    async def export(self, path: Path | str, fmt: str | None = None) -> int:
        items = await self.tree.items()
        await export_items(items, path, fmt)
        return len(items)

    # ───────────── red Soulseek ─────────────
    async def connect_slsk(self, username: str, password: str) -> None:
        """Entra en Soulseek (un nombre libre crea la cuenta). Lanza `LoginRejected` de `slsk.net`.
        Con `password` vacía se usa la recordada. Al entrar se recuerda (cifrada, ver `credentials`) si
        `slsk_remember` está activado."""
        saved = None if password else credentials.load_password(self.paths, username)
        password = password or saved or ""
        await self.disconnect_slsk()
        net = SlskNet(self.paths, self.cfg, self.db, self.tree, self.bus, _LiveStreamer(self), self.uploads)
        try:
            await net.start(username, password)
        except LoginRejected as e:
            if saved is not None and e.reason == "INVALIDPASS":  # ya no vale: no reintentarla al arrancar
                credentials.forget_password(self.paths)
            raise
        self.slsk = net
        self.cfg.slsk_enabled, self.cfg.slsk_username = True, username
        if saved is None and self.cfg.slsk_remember:
            credentials.save_password(self.paths, username, password)
        save_config(self.paths, self.cfg)
        self.start_wishes()

    def has_saved_password(self, username: str) -> bool:
        return credentials.load_password(self.paths, username) is not None

    def can_auto_login(self) -> bool:
        """¿Se puede entrar en Soulseek sin preguntar nada?"""
        cfg = self.cfg
        return cfg.slsk_enabled and cfg.slsk_remember and self.has_saved_password(cfg.slsk_username)

    async def disconnect_slsk(self) -> None:
        if self.slsk is not None:
            net, self.slsk = self.slsk, None
            await net.stop()

    # ───────────── lista de deseos ─────────────
    async def add_wish(self, query: str) -> int:
        return await self.db.add_wish(query)

    async def remove_wish(self, wish_id: int) -> None:
        await self.db.remove_wish(wish_id)

    async def list_wishes(self) -> list[Any]:
        return await self.db.list_wishes()

    async def set_wish_enabled(self, wish_id: int, enabled: bool) -> None:
        await self.db.set_wish_enabled(wish_id, enabled)

    async def run_wishes(self, gap: float = 2.5) -> int:
        """Lanza ahora las búsquedas de los deseos activos en Soulseek."""
        if self.slsk is None:
            return 0
        n = 0
        for w in await self.db.list_wishes(enabled_only=True):
            done = False
            if self.slsk is None:
                break
            wait = self._slsk_last_search + self.slsk_wish_gap - time.monotonic()
            if wait > 0:  # Soulseek expulsa a quien busca demasiado deprisa
                await asyncio.sleep(wait)
            try:
                self._wish_toks[await self.slsk.search(w["query"])] = w["id"]
                self._slsk_last_search = time.monotonic()
                done = True
            except Exception:
                log.exception("búsqueda de un deseo en Soulseek")
            if done:
                await self.db.touch_wish(w["id"])
                n += 1
                await asyncio.sleep(gap)
        return n

    def start_wishes(self, first_delay: float = 30.0) -> None:
        """Bucle periódico (cada `wish_interval_min` minutos, mínimo 5)."""
        if self._wish_task is not None and not self._wish_task.done():
            return

        async def loop() -> None:
            await asyncio.sleep(first_delay)
            while True:
                try:
                    await self.run_wishes()
                except Exception:
                    log.exception("al ejecutar la lista de deseos")
                await asyncio.sleep(max(5, self.cfg.wish_interval_min) * 60)

        self._wish_task = spawn(loop(), name="lista de deseos", owner=self._tasks)

    def _on_wish_results(self, r: SearchResults) -> None:
        wish_id = self._wish_toks.get(r.tok)
        if wish_id is None:
            return

        async def handle() -> None:
            def seen_key(i: dict) -> str:  # en Soulseek no hay `key`: se identifica por usuario + ruta
                return f"{r.net}:{r.user}:{i['id']}"

            new = set(await self.db.wish_mark_seen(wish_id, [seen_key(i) for i in r.items]))
            items = [i for i in r.items if seen_key(i) in new]
            if items:
                row = next((w for w in await self.db.list_wishes() if w["id"] == wish_id), None)
                if row is not None:
                    self.bus.emit(WishHit(wish_id, row["query"], r.user, items))

        self._spawn(handle())

    def _need_slsk(self) -> SlskNet:
        if self.slsk is None:
            raise ConnectionError("sin conexión con Soulseek")
        return self.slsk

    async def search(self, q: str) -> list[str]:
        """Busca en Soulseek; devuelve el `tok` de la búsqueda (en lista, como las respuestas de la UI)."""
        return [await self._need_slsk().search(q)]

    async def forget_search(self, tok: str) -> None:
        """La búsqueda ya no interesa (se cerró su pestaña): se ignoran los resultados que sigan llegando."""
        if self.slsk is not None:
            self.slsk.forget_search(tok)

    async def browse(self, user: str) -> str:
        return await self._need_slsk().browse(user)

    async def send_pm(self, user: str, text: str) -> None:
        await self._need_slsk().send_pm(user, text)

    async def pm_history(self) -> list[tuple[str, bool, str, str]]:
        """Mensajes privados guardados: (usuario, mío, fecha ISO, texto), del más antiguo al más nuevo."""
        return [(r["user"], bool(r["mine"]), r["ts"], r["text"]) for r in await self.db.load_pms()]

    async def forget_pms(self, user: str) -> None:
        await self.db.delete_pms(user)

    async def join_room(self, room: str) -> None:
        await self._need_slsk().join_room(room)

    async def leave_room(self, room: str) -> None:
        await self._need_slsk().leave_room(room)

    async def say(self, room: str, text: str) -> None:
        await self._need_slsk().say(room, text)

    async def list_rooms(self) -> None:
        await self._need_slsk().list_rooms()

    async def download(self, user: str, item: dict) -> int:
        if user.lower() in await self.db.list_ignored():
            raise IgnoredUser(user)
        return await self._need_slsk().download(user, item)

    async def download_many(self, user: str, items: list[dict]) -> list[int]:
        return [await self.download(user, it) for it in items]

    async def pause(self, did: int) -> None:
        await self._need_slsk().pause(did)

    async def resume(self, did: int) -> None:
        await self._need_slsk().resume(did)

    async def cancel(self, did: int) -> None:
        await self._need_slsk().cancel(did)

    async def remove_transfer(self, did: int, direction: str = "down") -> bool:
        """Quita una transferencia terminada, fallida o cancelada de la lista. False si sigue viva.

        `direction` no se usa: los ids de Soulseek son únicos entre subidas y bajadas."""
        if self.slsk is not None:
            return await self.slsk.remove(did)
        return True

    async def set_ignored(self, user: str, ignored: bool = True) -> None:
        await self.db.set_ignored(user, ignored)
        if self.slsk is not None:
            await self.slsk.refresh_ignored()

    # ───────────── ajustes ─────────────
    async def apply_settings(self, new: Config) -> bool:
        """Guarda la configuración y aplica en caliente lo que se puede. Devuelve True si hace falta reiniciar
        (UPnP, puerto, activación de Soulseek o idioma)."""
        old = self.cfg
        restart = (new.upnp != old.upnp or new.slsk_port != old.slsk_port
                   or new.slsk_enabled != old.slsk_enabled or new.language != old.language)
        self.cfg = new
        save_config(self.paths, new)
        if not new.slsk_remember:
            credentials.forget_password(self.paths)
        if self.uploads:
            self.uploads.daily_limit = new.tg_daily_limit_gb * GB
        if self.cache is not None and new.cache_max_gb != old.cache_max_gb:
            self.cache.max_bytes = new.cache_max_gb * GB
            try:
                await self.cache.evict_async()
            except OSError:
                log.exception("no se pudo aplicar el nuevo límite de la caché")
        if self.slsk is not None:
            self.slsk.apply_cfg(new)
        return restart

    async def status(self) -> dict[str, Any]:
        t = await self.tree.totals()
        return {"slsk": bool(self.slsk and self.slsk.connected), "telegram": self.tg_state, "files": t.files}


class _NoStreamer:
    """Relleno hasta que haya sesión de Telegram: las peticiones de archivo fallan como FileGone."""

    on_telegram_bytes = None

    def __init__(self, cache: FileCache):
        self.cache = cache

    async def read(self, row, offset: int = 0):
        from .telegram.source import FileGone

        raise FileGone(row["key"])
        yield b""  # pragma: no cover


class _LiveStreamer:
    """El `Streamer` real se crea al conectar con Telegram (después que `SlskNet`): se resuelve al usarlo."""

    def __init__(self, app: App):
        self._app = app

    @property
    def cache(self):
        return self._app.uploads.streamer.cache

    def read(self, row, offset: int = 0):
        return self._app.uploads.streamer.read(row, offset)
