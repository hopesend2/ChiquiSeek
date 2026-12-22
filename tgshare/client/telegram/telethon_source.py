"""Implementación real de TelegramSource con Telethon (PLAN.md 7.2).

`telegram.session` da acceso completo a la cuenta: nunca se registra en logs ni se envía por red.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

from telethon import TelegramClient, errors, events, utils
from telethon.tl import types as T

from ...common.names import safe_filename
from .source import (
    BadCode,
    BadPassword,
    DeletedCallback,
    FileGone,
    FloodWait,
    NeedPassword,
    NewFileCallback,
    SessionInvalid,
    TelegramUnavailable,
    TgChat,
    TgFile,
)

log = logging.getLogger(__name__)

REQ = 512 * 1024  # tamaño de petición MTProto; los offsets deben ir alineados a esto
PREFETCH_CHUNKS = 8      # lectura anticipada: ~4 MB de buffer entre Telegram y el envío
CHUNK_TIMEOUT = 25.0     # sin recibir un trozo durante tanto → se reabre el flujo (conexión colgada)
MAX_REOPENS = 4          # reaperturas seguidas sin progreso antes de rendirse
SHORT_FLOOD = 30         # FloodWait hasta tanto: se espera y se reabre; más largo: se propaga

FILTERS = {
    "document": T.InputMessagesFilterDocument,
    "audio": T.InputMessagesFilterMusic,
    "video": T.InputMessagesFilterVideo,
    "photo": T.InputMessagesFilterPhotos,
}


_SESSION_ERRORS = (errors.AuthKeyUnregisteredError, errors.SessionRevokedError, errors.SessionExpiredError,
                   errors.UserDeactivatedError, errors.AuthKeyDuplicatedError)


@contextlib.contextmanager
def _translate() -> Iterator[None]:
    """Errores de Telethon → los de la interfaz `TelegramSource`, que sí sabe tratar el resto de la app."""
    try:
        yield
    except _SESSION_ERRORS as e:
        raise SessionInvalid(type(e).__name__) from e
    except errors.FloodWaitError as e:
        raise FloodWait(e.seconds) from e
    except errors.RPCError as e:
        raise TelegramUnavailable(f"{type(e).__name__}: {e}") from e
    except (OSError, ConnectionError) as e:  # TimeoutError es un OSError
        raise TelegramUnavailable(str(e)) from e


def chat_kind(entity: Any) -> str:
    if getattr(entity, "broadcast", False):
        return "channel"
    if getattr(entity, "megagroup", False):
        return "supergroup"
    return "group"


def migrated_id(entity: Any) -> int | None:
    """Id marcado del supergrupo al que migró un grupo básico (None si no migró)."""
    mt = getattr(entity, "migrated_to", None)
    if mt is None:
        return None
    return utils.get_peer_id(T.PeerChannel(mt.channel_id))


def to_tgfile(m: Any, chat_id: int | None = None) -> TgFile | None:
    """Convierte un mensaje de Telethon en TgFile, o None si no es un archivo compartible."""
    if m is None or getattr(m, "media", None) is None:
        return None
    if m.voice or m.video_note or m.sticker or m.gif:
        return None
    f = m.file
    if f is None or f.size is None:
        return None
    if m.photo is not None:
        kind, key = "photo", f"tg-p{m.photo.id}"
    elif m.document is not None:
        kind = "audio" if m.audio else "video" if m.video else "document"
        key = f"tg-d{m.document.id}"
    else:  # p. ej. vista previa de enlace
        return None
    name = safe_filename(f.name or f"{kind}_{m.id}{f.ext or ''}")
    return TgFile(
        chat_id=chat_id if chat_id is not None else m.chat_id,
        msg_id=m.id,
        key=key,
        kind=kind,
        name=name,
        size=f.size,
        mime=f.mime_type,
        date=m.date.isoformat(),
        duration=f.duration,
        width=f.width,
        height=f.height,
        performer=f.performer,
        title=f.title,
    )


async def drop_prefix(chunks: AsyncIterator[bytes], skip: int) -> AsyncIterator[bytes]:
    """Descarta los primeros `skip` bytes de un flujo de trozos (lógica de alineado de 7.2)."""
    async for chunk in chunks:
        if skip:
            chunk, skip = chunk[skip:], max(0, skip - len(chunk))
            if not chunk:
                continue
        yield chunk


async def _prefetch(chunks: AsyncIterator[bytes], depth: int, chunk_timeout: float) -> AsyncIterator[bytes]:
    """Lee `chunks` por adelantado (hasta `depth` trozos) para absorber parones cortos de Telegram.

    Lanza TimeoutError si no llega ningún trozo en `chunk_timeout` s. Cancela la lectura al cerrarse.
    """
    queue: asyncio.Queue = asyncio.Queue(maxsize=depth)
    end = object()

    async def produce() -> None:
        try:
            async for c in chunks:
                await queue.put(c)
            await queue.put(end)
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # se reenvía al consumidor
            await queue.put(e)

    task = asyncio.ensure_future(produce())
    try:
        while True:
            item = await asyncio.wait_for(queue.get(), chunk_timeout)
            if item is end:
                return
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class TelethonSource:
    def __init__(self, session_path: Path | str, api_id: int, api_hash: str):
        self.client = TelegramClient(str(session_path), api_id, api_hash, flood_sleep_threshold=60)
        self._new_cbs: list[NewFileCallback] = []
        self._del_cbs: list[DeletedCallback] = []
        self._handlers_added = False
        self._cache_warm = False

    # ---- conexión y login (sin consola: nunca client.start()) ----
    async def connect(self) -> None:
        try:
            await self.client.connect()
        except (OSError, ConnectionError, TimeoutError) as e:
            raise TelegramUnavailable(str(e)) from e
        if not self._handlers_added:  # se registran una sola vez
            self.client.add_event_handler(self._on_message, events.NewMessage())
            self.client.add_event_handler(self._on_deleted, events.MessageDeleted())
            self._handlers_added = True
        with _translate():
            if await self.client.is_user_authorized():
                await self._warm_cache()

    async def is_authorized(self) -> bool:
        with _translate():
            return await self.client.is_user_authorized()

    async def send_code(self, phone: str) -> None:
        try:
            await self.client.send_code_request(phone)
        except (OSError, ConnectionError) as e:
            raise TelegramUnavailable(str(e)) from e

    async def sign_in(self, phone: str, code: str) -> None:
        try:
            await self.client.sign_in(phone=phone, code=code)
        except errors.SessionPasswordNeededError as e:
            raise NeedPassword from e
        except (errors.PhoneCodeInvalidError, errors.PhoneCodeExpiredError, errors.PhoneCodeEmptyError) as e:
            raise BadCode from e
        await self._warm_cache()

    async def qr_login(self) -> AsyncIterator[str]:
        try:
            qr = await self.client.qr_login()
            while True:
                yield qr.url
                try:
                    await qr.wait()  # hasta que lo escaneen o caduque el token
                    break
                except TimeoutError:
                    await qr.recreate()
        except errors.SessionPasswordNeededError as e:
            raise NeedPassword from e
        except (OSError, ConnectionError) as e:
            raise TelegramUnavailable(str(e)) from e
        await self._warm_cache()

    async def sign_in_password(self, password: str) -> None:
        try:
            await self.client.sign_in(password=password)
        except errors.PasswordHashInvalidError as e:
            raise BadPassword from e
        await self._warm_cache()

    async def _warm_cache(self) -> None:
        """Sin esto, get_messages(chat_id) falla con 'Could not find the input entity' en una sesión nueva."""
        if not self._cache_warm:
            await self.client.get_dialogs()
            self._cache_warm = True

    async def disconnect(self) -> None:
        await self.client.disconnect()

    # ---- chats y archivos ----
    async def list_chats(self) -> list[TgChat]:
        out: list[TgChat] = []
        with _translate():
            await self._warm_cache()
            async for d in self.client.iter_dialogs():
                if not (d.is_group or d.is_channel):
                    continue
                e = d.entity
                out.append(
                    TgChat(
                        chat_id=d.id,
                        title=d.name or str(d.id),
                        kind=chat_kind(e),
                        protected=bool(getattr(e, "noforwards", False)),
                        members=getattr(e, "participants_count", None),
                        migrated_to=migrated_id(e),
                    )
                )
        return out

    async def iter_files(self, chat_id: int, kind: str, min_id: int) -> AsyncIterator[TgFile]:
        # reverse=True: del más antiguo al más nuevo, para que last_msg_id avance en orden.
        # Las esperas largas (FloodWaitError) se traducen a FloodWait: las trata el indexador.
        try:
            async for m in self.client.iter_messages(
                chat_id, filter=FILTERS[kind], min_id=min_id, reverse=True
            ):
                f = to_tgfile(m, chat_id)
                if f is not None:
                    yield f
        except errors.FloodWaitError as e:
            raise FloodWait(e.seconds) from e

    async def open_stream(self, chat_id: int, msg_id: int, offset: int) -> AsyncIterator[bytes]:
        """Trozos del archivo desde `offset`, con lectura anticipada y recuperación de parones.

        Si Telegram no entrega nada durante CHUNK_TIMEOUT s (conexión zombi) o la conexión se cae, se
        reabre el flujo desde el byte donde se quedó, hasta MAX_REOPENS veces seguidas sin progreso.
        """
        pos, failures = offset, 0
        while True:
            try:
                async for chunk in self._stream_once(chat_id, msg_id, pos):
                    yield chunk
                    pos += len(chunk)
                    failures = 0
                return
            except FloodWait as e:
                failures += 1
                if e.seconds > SHORT_FLOOD or failures > MAX_REOPENS:
                    raise  # lo trata quien lee (una subida falla y se reintentará más tarde)
                log.warning("FloodWait de %s s leyendo de Telegram en %d; se espera y se reabre",
                            e.seconds, pos)
                await asyncio.sleep(e.seconds + 1)
            except (TimeoutError, OSError, ConnectionError, TelegramUnavailable,
                    errors.FileReferenceExpiredError) as e:
                # (FileReferenceExpired: al reabrir se vuelve a pedir el mensaje y trae una referencia nueva)
                failures += 1
                if failures > MAX_REOPENS:
                    raise TelegramUnavailable(f"Telegram no responde ({type(e).__name__}: {e})") from e
                log.warning("flujo de Telegram interrumpido en %d (%s); reabriendo (%d/%d)",
                            pos, type(e).__name__, failures, MAX_REOPENS)
                await asyncio.sleep(min(failures, 3))

    async def _stream_once(self, chat_id: int, msg_id: int, offset: int) -> AsyncIterator[bytes]:
        # SIEMPRE volver a pedir el mensaje: la file_reference caduca.
        try:
            m = await asyncio.wait_for(self.client.get_messages(chat_id, ids=msg_id), CHUNK_TIMEOUT)
        except (OSError, ConnectionError) as e:
            raise TelegramUnavailable(str(e)) from e
        except errors.FloodWaitError as e:
            raise FloodWait(e.seconds) from e
        except (errors.ChannelPrivateError, errors.ChatForbiddenError, errors.MessageIdInvalidError) as e:
            raise FileGone from e
        if m is None or m.media is None:
            raise FileGone
        aligned = offset - offset % REQ
        raw = self.client.iter_download(m.media, offset=aligned, request_size=REQ)
        try:
            async for chunk in _prefetch(drop_prefix(raw, offset - aligned), PREFETCH_CHUNKS, CHUNK_TIMEOUT):
                yield chunk
        except errors.FloodWaitError as e:
            raise FloodWait(e.seconds) from e

    # ---- eventos en vivo (se filtra por chats compartidos en live_sync) ----
    def on_new_file(self, cb: NewFileCallback) -> None:
        self._new_cbs.append(cb)

    def on_deleted(self, cb: DeletedCallback) -> None:
        self._del_cbs.append(cb)

    async def _on_message(self, event: Any) -> None:
        if not self._new_cbs:
            return
        f = to_tgfile(event.message, event.chat_id)
        if f is None:
            return
        for cb in self._new_cbs:
            try:
                await cb(f)
            except Exception:
                log.exception("fallo en el callback de archivo nuevo")

    async def _on_deleted(self, event: Any) -> None:
        # En canales/supergrupos trae chat_id; en grupos básicos llega None.
        ids = list(event.deleted_ids)
        for cb in self._del_cbs:
            try:
                await cb(event.chat_id, ids)
            except Exception:
                log.exception("fallo en el callback de borrado")
