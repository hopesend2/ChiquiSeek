"""Indexado inicial e incremental de los chats compartidos (PLAN.md 7.3).

Solo metadatos. Un punto de control por (chat, tipo) permite cortar y reanudar sin perder ni duplicar nada.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from ..db import Database, folder_name
from ..events import EventBus, IndexDone, IndexPaused, IndexProgress, SharesChanged
from ..telegram.source import FloodWait, TelegramSource, TgFile

log = logging.getLogger(__name__)

BATCH = 500


class ChatNotShared(Exception):
    pass


class Indexer:
    def __init__(
        self,
        db: Database,
        source: TelegramSource,
        bus: EventBus | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.db, self.source, self.bus = db, source, bus or EventBus()
        self._sleep = sleep
        self._lock = asyncio.Lock()  # máximo 1 chat indexándose a la vez (evita FloodWait)

    async def refresh_chats(self) -> None:
        """Al arrancar: los chats compartidos que ya no aparecen quedan available=0."""
        chats = await self.source.list_chats()
        await self.db.upsert_chats(chats)
        moved = [c.chat_id for c in chats
                 if c.migrated_to and await self.db.migrate_chat(c.chat_id, c.migrated_to)]
        for old in moved:
            log.info("el chat %s migró a supergrupo: se mueve lo compartido", old)
        if moved:
            self.bus.emit(SharesChanged())

    async def index_all(self) -> None:
        for chat in await self.db.list_chats(shared_only=True):
            if chat["available"] and chat["kind"] != "folder":  # las carpetas locales las indexa LocalIndexer
                await self.index_chat(chat["chat_id"])

    async def index_chat(self, chat_id: int) -> None:
        """Indexa (o continúa indexando) un chat compartido. Se puede cancelar en cualquier momento."""
        async with self._lock:
            chat = await self.db.get_chat(chat_id)
            if chat is None or not chat["shared"] or not chat["available"]:
                raise ChatNotShared(chat_id)
            folder = folder_name(chat["alias"], chat["title"])
            for kind in chat["types"].split(","):
                await self._index_kind(chat_id, kind, folder)
            async with self.db.transaction():
                await self.db.set_indexed_now(chat_id)
            self.bus.emit(IndexDone(chat_id, await self.db.count_files(chat_id)))
            self.bus.emit(SharesChanged(chat_id))

    async def _index_kind(self, chat_id: int, kind: str, folder: str) -> None:
        last, _ = await self.db.get_sync(chat_id, kind)
        count = 0
        batch: list[TgFile] = []

        async def flush() -> None:
            nonlocal last, count, batch
            if not batch:
                return
            top = max(f.msg_id for f in batch)
            async with self.db.transaction():  # filas + FTS + punto de control, todo o nada
                await self.db.add_files(batch, folder)
                await self.db.set_checkpoint(chat_id, kind, max(last, top))
            last, count, batch = max(last, top), count + len(batch), []
            self.bus.emit(IndexProgress(chat_id, kind, count))

        while True:
            try:
                async for f in self.source.iter_files(chat_id, kind, last):
                    batch.append(f)
                    if len(batch) >= BATCH:
                        await flush()
                break
            except FloodWait as e:
                await flush()
                log.warning("FloodWait de %s s indexando %s/%s", e.seconds, chat_id, kind)
                self.bus.emit(IndexPaused(e.seconds))
                await self._sleep(e.seconds + 1)  # y se reanuda desde el último punto de control
        await flush()
        async with self.db.transaction():
            await self.db.set_checkpoint(chat_id, kind, last, done=True)
