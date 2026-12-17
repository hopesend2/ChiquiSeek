"""`App`: crea y conecta todos los servicios del cliente (PLAN.md 7.10). Sin ningún toolkit gráfico.

La GUI (y los tests) solo hablan con esta clase y con el `EventBus`. Es la misma conexión de piezas que
`tests/nodeutil.py::make_pnode`, más el login de Telegram, UPnP y el guardado de la configuración.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .config import Config, Paths, save_config
from .db import Database
from .events import EventBus, PortStatus, SearchResults, SharesChanged, TelegramStatus, WishHit
from .identity import Identity, fingerprint_b64
from .net.connector import Connector
from .net.hub_client import HubClient, LoginRejected
from .net.peer_auth import PeerAuth
from .net.peer_listener import PeerListener
from .net.upnp import UpnpMapper
from .shares.export import export_items
from .shares.indexer import Indexer
from .shares.live_sync import LiveSync
from .shares.local_indexer import LocalIndexer
from .shares.tree import ShareTree
from .slsk.net import SLSK_ID_BASE, SlskNet
from .telegram.source import NeedPassword, TelegramSource, TelegramUnavailable
from .transfers.cache import FileCache
from .transfers.downloads import DownloadManager, IgnoredUser
from .transfers.streamer import Streamer
from .transfers.uploads import UploadManager

log = logging.getLogger(__name__)

GB = 1024**3
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


class InsecureHubUrl(ValueError):
    """Un hub fuera de la red local debe usar wss:// (la contraseña viaja en el login)."""


def check_hub_url(url: str) -> None:
    if not url.strip():
        raise InsecureHubUrl("No hay ningún hub configurado: pega la dirección de la red (Ajustes → Red).")
    u = urlsplit(url)
    if u.scheme == "wss":
        return
    if u.scheme != "ws" or not u.hostname:
        raise InsecureHubUrl(f"URL de hub no válida: {url!r} (usa wss://servidor)")
    msg = "Un hub remoto debe usar wss:// (cifrado); ws:// solo se admite en la red local."
    if u.hostname == "localhost":
        return
    try:
        ip = ipaddress.ip_address(u.hostname)
    except ValueError:
        raise InsecureHubUrl(msg) from None
    if not (ip.is_loopback or ip.is_private or ip in TAILSCALE_NET):  # Tailscale ya cifra el tráfico
        raise InsecureHubUrl(msg)


class App:
    def __init__(self, paths: Paths, cfg: Config, source_factory, bus: EventBus | None = None, *,
                 hub_backoff: tuple[float, float] = (1.0, 60.0), upnp_factory=UpnpMapper,
                 tg_retry: tuple[float, float] = (5.0, 120.0)):
        self.paths, self.cfg, self.bus = paths, cfg, bus or EventBus()
        self._source_factory = source_factory
        self._hub_backoff = hub_backoff
        self._tg_retry = tg_retry
        self._retry_task: asyncio.Task | None = None
        self._wish_toks: dict[str, int] = {}  # tok de búsqueda -> id del deseo
        self._wish_task: asyncio.Task | None = None
        self._upnp_factory = upnp_factory
        self.db: Database | None = None
        self.source: TelegramSource | None = None
        self.tree: ShareTree | None = None
        self.cache: FileCache | None = None
        self.streamer: Streamer | None = None
        self.uploads: UploadManager | None = None
        self.listener: PeerListener | None = None
        self.upnp: UpnpMapper | None = None
        self.indexer: Indexer | None = None
        self.live: LiveSync | None = None
        self.local: LocalIndexer | None = None
        self.hub: HubClient | None = None
        self.connector: Connector | None = None
        self.downloads: DownloadManager | None = None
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
            self.db, _NoStreamer(self.cache), self.bus, max_uploads=self.cfg.max_uploads,
            daily_limit_bytes=self.cfg.tg_daily_limit_gb * GB, speed_kbps=self.cfg.upload_speed_kbps)
        await self.uploads.load_usage()
        self.identity = Identity.load_or_create(self.paths.identity)
        self.peer_auth = PeerAuth(self.identity, self.db, self.bus)
        self.listener = PeerListener(self.uploads.serve, auth=self.peer_auth)
        await self.listener.start("0.0.0.0", self.cfg.peer_port)
        self.upnp = self._upnp_factory(
            self.listener.port, enabled=self.cfg.upnp,
            on_status=lambda st: self.bus.emit(PortStatus(st, self.listener.port)))
        self._spawn(self.upnp.open())
        await self.connect_telegram()

    def _spawn(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def stop(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self.downloads:
            await self.downloads.stop()
        await self.disconnect_slsk()
        if self.connector:
            await self.connector.close()
        if self.hub:
            await self.hub.stop()
        if self.upnp:
            await self.upnp.close()
        if self.listener:
            await self.listener.stop()
        if self.source:
            try:
                await self.source.disconnect()
            except Exception:
                log.exception("al desconectar Telegram")
        if self.uploads:
            await self.uploads._save_usage()
        if self.db:
            await self.db.close()

    # ───────────── Telegram ─────────────
    def _set_tg(self, state: str, reason: str | None = None) -> None:
        self.tg_state = state
        self.bus.emit(TelegramStatus(state, reason))

    def set_api(self, api_id: int, api_hash: str) -> None:
        self.cfg.api_id, self.cfg.api_hash = api_id, api_hash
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
            self.streamer.on_telegram_bytes = self.uploads._count_bytes
            self.indexer = Indexer(self.db, self.source, self.bus)
            self.live = LiveSync(self.db, self.source, self.bus)
        try:
            await self.source.connect()
            if await self.source.is_authorized():
                await self._tg_ready()
            else:
                self._set_tg("need_login")
        except TelegramUnavailable as e:
            self._set_tg("offline", str(e))
            self._schedule_tg_retry()
        return self.tg_state

    def _schedule_tg_retry(self) -> None:
        """Sin conexión con Telegram: reintenta con espera creciente hasta conectar."""
        if self._retry_task is not None and not self._retry_task.done():
            return

        async def loop() -> None:
            delay, top = self._tg_retry
            while self.tg_state == "offline":
                await asyncio.sleep(delay)
                delay = min(delay * 2, top)
                await self.connect_telegram()

        self._retry_task = asyncio.ensure_future(loop())
        self._tasks.add(self._retry_task)
        self._retry_task.add_done_callback(self._tasks.discard)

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

    # ───────────── red tgshare ─────────────
    async def connect_hub(self, username: str, password: str, register: bool = False,
                          timeout: float = 10.0) -> None:  # noqa: ASYNC109
        """Entra (o se registra) en el hub. Lanza LoginRejected(reason) o TimeoutError."""
        check_hub_url(self.cfg.hub_url)
        await self.disconnect_hub()
        hub = HubClient(self.cfg.hub_url, username, password, self.db, self.tree, self.bus,
                        peer_port=self.listener.port, register=register, slots=self.uploads.slots_free,
                        queue=self.uploads.queue_len, backoff=self._hub_backoff)
        connector = Connector(hub, self.listener, auth=self.peer_auth)
        hub.start()
        try:
            await hub.wait_connected(timeout)
        except (LoginRejected, TimeoutError):
            await connector.close()
            await hub.stop()
            raise
        self.hub, self.connector = hub, connector
        self.peer_auth.me = hub.user or username
        self.downloads = DownloadManager(
            self.db, connector.connect, self.paths.download_dir(self.cfg), self.bus,
            max_downloads=self.cfg.max_downloads, speed_kbps=self.cfg.download_speed_kbps)
        await self.downloads.start()
        self.cfg.username = hub.user or username
        save_config(self.paths, self.cfg)
        self.start_wishes()

    # ───────────── red Soulseek ─────────────
    async def connect_slsk(self, username: str, password: str) -> None:
        """Entra en Soulseek (un nombre libre crea la cuenta). Lanza `LoginRejected` de `slsk.net`.
        La contraseña no se guarda; sí el nombre y que está activada."""
        await self.disconnect_slsk()
        net = SlskNet(self.paths, self.cfg, self.db, self.tree, self.bus, _LiveStreamer(self), self.uploads)
        await net.start(username, password)
        self.slsk = net
        self.cfg.slsk_enabled, self.cfg.slsk_username = True, username
        save_config(self.paths, self.cfg)
        self.start_wishes()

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
        """Lanza ahora las búsquedas de los deseos activos (el hub limita a 1 búsqueda cada 2 s)."""
        hub_ok = self.hub is not None and self.hub.connected.is_set()
        if not hub_ok and self.slsk is None:
            return 0
        n = 0
        for w in await self.db.list_wishes(enabled_only=True):
            done = False
            if hub_ok:
                try:
                    self._wish_toks[await self.hub.search(w["query"])] = w["id"]
                    done = True
                except ConnectionError:
                    hub_ok = False
            if self.slsk is not None:
                wait = self._slsk_last_search + self.slsk_wish_gap - time.monotonic()
                if wait > 0:  # Soulseek expulsa a quien busca demasiado deprisa
                    await asyncio.sleep(wait)
                try:
                    self._wish_toks[await self.slsk.search(w["query"])] = w["id"]
                    self._slsk_last_search = time.monotonic()
                    done = True
                except Exception:
                    log.exception("búsqueda de un deseo en Soulseek")
            if not hub_ok and self.slsk is None:
                break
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

        self._wish_task = asyncio.ensure_future(loop())
        self._tasks.add(self._wish_task)
        self._wish_task.add_done_callback(self._tasks.discard)

    def _on_wish_results(self, r: SearchResults) -> None:
        wish_id = self._wish_toks.get(r.tok)
        if wish_id is None:
            return

        async def handle() -> None:
            def seen_key(i: dict) -> str:  # en Soulseek no hay `key`: se identifica por usuario + ruta
                return i["key"] if r.net == "tgshare" else f"{r.net}:{r.user}:{i['id']}"

            new = set(await self.db.wish_mark_seen(wish_id, [seen_key(i) for i in r.items]))
            items = [i for i in r.items if seen_key(i) in new]
            if items:
                row = next((w for w in await self.db.list_wishes() if w["id"] == wish_id), None)
                if row is not None:
                    self.bus.emit(WishHit(wish_id, row["query"], r.user, items))

        self._spawn(handle())

    async def disconnect_hub(self) -> None:
        if self.downloads:
            await self.downloads.stop()
            self.downloads = None
        if self.connector:
            await self.connector.close()
            self.connector = None
        if self.hub:
            await self.hub.stop()
            self.hub = None

    def _need_hub(self) -> HubClient:
        if self.hub is None:
            raise ConnectionError("sin conexión con el hub")
        return self.hub

    def _need_slsk(self) -> SlskNet:
        if self.slsk is None:
            raise ConnectionError("sin conexión con Soulseek")
        return self.slsk

    def _net(self, net: str):
        return self._need_slsk() if net == "slsk" else self._need_hub()

    async def search(self, q: str) -> list[str]:
        """Busca en todas las redes conectadas; devuelve un `tok` por red. Falla solo si ninguna responde."""
        toks: list[str] = []
        err: Exception | None = None
        for net in (self.hub, self.slsk):
            if net is None:
                continue
            try:
                toks.append(await net.search(q))
            except (ConnectionError, TimeoutError, OSError) as e:
                err = e
        if not toks:
            raise err or ConnectionError("sin conexión con ninguna red")
        return toks

    async def browse(self, user: str, net: str = "tgshare") -> str:
        return await self._net(net).browse(user)

    async def send_pm(self, user: str, text: str, net: str = "tgshare") -> None:
        await self._net(net).send_pm(user, text)

    async def join_room(self, room: str, net: str = "tgshare") -> None:
        n = self._net(net)
        await (n.join_room(room) if net == "slsk" else n.join(room))

    async def leave_room(self, room: str, net: str = "tgshare") -> None:
        n = self._net(net)
        await (n.leave_room(room) if net == "slsk" else n.leave(room))

    async def say(self, room: str, text: str, net: str = "tgshare") -> None:
        await self._net(net).say(room, text)

    async def list_rooms(self, net: str = "tgshare") -> None:
        await self._net(net).list_rooms()

    async def download(self, user: str, item: dict, alts: list[tuple[str, dict]] | None = None) -> int:
        """`alts` = (usuario, item) de otros resultados con la misma `key`: fuentes alternativas."""
        if item.get("net") == "slsk":
            if user.lower() in await self.db.list_ignored():
                raise IgnoredUser(user)
            return await self._need_slsk().download(user, item)
        if self.downloads is None:
            raise ConnectionError("sin conexión con el hub")
        same = [(u, it["id"]) for u, it in alts or []
                if it.get("key") and it.get("key") == item.get("key") and it.get("size") == item.get("size")
                and it.get("net", "tgshare") == "tgshare"]
        return await self.downloads.enqueue(user, item, same)

    async def download_many(self, user: str, items: list[dict]) -> list[int]:
        return [await self.download(user, it) for it in items]

    async def pause(self, did: int) -> None:
        await (self._need_slsk().pause(did) if did >= SLSK_ID_BASE else self.downloads.pause(did))

    async def resume(self, did: int) -> None:
        await (self._need_slsk().resume(did) if did >= SLSK_ID_BASE else self.downloads.resume(did))

    async def cancel(self, did: int) -> None:
        await (self._need_slsk().cancel(did) if did >= SLSK_ID_BASE else self.downloads.cancel(did))

    async def set_ignored(self, user: str, ignored: bool = True) -> None:
        await self.db.set_ignored(user, ignored)
        if self.slsk is not None:
            await self.slsk.refresh_ignored()

    # ───────────── ajustes ─────────────
    async def apply_settings(self, new: Config) -> bool:
        """Guarda la configuración y aplica en caliente lo que se puede. Devuelve True si hace falta reiniciar
        (puerto, hub o carpeta de caché)."""
        old = self.cfg
        restart = (new.peer_port != old.peer_port or new.hub_url != old.hub_url or new.upnp != old.upnp
                   or new.cache_max_gb != old.cache_max_gb
                   or new.slsk_port != old.slsk_port or new.slsk_enabled != old.slsk_enabled)
        self.cfg = new
        save_config(self.paths, new)
        if self.uploads:
            self.uploads.max_uploads = new.max_uploads
            self.uploads.daily_limit = new.tg_daily_limit_gb * GB
            self.uploads.limiter.rate = new.upload_speed_kbps * 1024
        if self.downloads:
            self.downloads.limiter.rate = new.download_speed_kbps * 1024
            self.downloads.dir = self.paths.download_dir(new)
        if self.slsk is not None:
            self.slsk.apply_cfg(new)
        return restart

    # ───────────── identidad ─────────────
    def my_fingerprint(self) -> str:
        return self.identity.fingerprint

    async def known_fingerprints(self) -> list[tuple[str, str]]:
        return [(u, fingerprint_b64(pub)) for u, pub in await self.db.list_peer_keys()]

    async def forget_peer_key(self, user: str) -> None:
        """Olvida la clave de `user` (p. ej. porque reinstaló): la próxima vez se fija de nuevo."""
        await self.db.forget_peer_key(user)

    async def status(self) -> dict[str, Any]:
        t = await self.tree.totals()
        return {"hub": bool(self.hub and self.hub.connected.is_set()),
                "slsk": bool(self.slsk and self.slsk.connected), "telegram": self.tg_state,
                "port": self.listener.port if self.listener else 0,
                "upnp": self.upnp.status if self.upnp else "disabled", "files": t.files}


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
