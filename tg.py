"""Indexador de Telegram (Telethon). Indexa solo METADATOS; el archivo se descarga bajo demanda
cuando otro peer lo pide (requiere que tú pertenezcas al grupo). pip install telethon"""
import os
from telethon import TelegramClient

CACHE = "tg_cache"


class TG:
    def __init__(self, api_id, api_hash, session="tgshare"):
        self.client = TelegramClient(session, api_id, api_hash)

    async def start(self):
        await self.client.start()  # login interactivo la primera vez

    async def index_chat(self, chat, index, limit=None):
        """Indexa documentos de un grupo. Hash = id único de Telegram (barato, sin descargar)."""
        cid = (await self.client.get_entity(chat)).id
        async for m in self.client.iter_messages(chat, limit=limit):
            if m.document:
                name = next((a.file_name for a in m.document.attributes if hasattr(a, "file_name")),
                            f"{m.document.id}")
                h = f"tg-{m.document.id}"
                index.add(name, m.document.size, h, "tg", f"{cid}:{m.id}")

    async def fetch(self, source, ref):
        """Descarga bajo demanda a caché y devuelve la ruta (usado por Node como fetcher)."""
        cid, mid = map(int, ref.split(":"))
        os.makedirs(CACHE, exist_ok=True)
        path = os.path.join(CACHE, ref.replace(":", "_"))
        if not os.path.exists(path):
            msg = await self.client.get_messages(cid, ids=mid)
            await self.client.download_media(msg, path)
        return path
