"""Archivos nuevos y borrados en vivo (PLAN.md 7.2 «En vivo»).

TelegramSource emite los eventos de TODOS los chats; aquí se filtra por los chats compartidos.
"""
from __future__ import annotations

from ..db import Database, folder_name
from ..events import EventBus, SharesChanged
from ..telegram.source import TelegramSource, TgFile


class LiveSync:
    def __init__(self, db: Database, source: TelegramSource, bus: EventBus | None = None):
        self.db, self.source, self.bus = db, source, bus or EventBus()

    def start(self) -> None:
        """Registrar una sola vez (la lista de chats compartidos se consulta en cada evento)."""
        self.source.on_new_file(self.on_new_file)
        self.source.on_deleted(self.on_deleted)

    async def on_new_file(self, f: TgFile) -> None:
        chat = await self.db.get_chat(f.chat_id)
        if chat is None or not chat["shared"] or not chat["available"]:
            return
        if f.kind not in chat["types"].split(","):
            return
        async with self.db.transaction():
            new = await self.db.add_files([f], folder_name(chat["alias"], chat["title"]))
        if new:
            self.bus.emit(SharesChanged(f.chat_id))

    async def on_deleted(self, chat_id: int | None, msg_ids: list[int]) -> None:
        # chat_id None = grupo básico (Telegram no dice cuál): solo chats de tipo 'group'.
        async with self.db.transaction():
            n = await self.db.mark_deleted(chat_id, msg_ids)
        if n:
            self.bus.emit(SharesChanged(chat_id))
