"""Un nodo tgshare completo en proceso (sin GUI): BD, fake de Telegram, índice, subidas, descargas y red."""
from __future__ import annotations

import socket
from dataclasses import dataclass, field
from pathlib import Path

from tgshare.client.db import Database
from tgshare.client.events import EventBus, TransferUpdate
from tgshare.client.net.connector import Connector
from tgshare.client.net.hub_client import HubClient
from tgshare.client.net.peer_listener import PeerListener
from tgshare.client.shares.indexer import Indexer
from tgshare.client.shares.tree import ShareTree
from tgshare.client.telegram.fake_source import FakeTelegramSource, make_file
from tgshare.client.telegram.source import TgChat
from tgshare.client.transfers.cache import FileCache
from tgshare.client.transfers.downloads import DownloadManager
from tgshare.client.transfers.streamer import Streamer
from tgshare.client.transfers.uploads import UploadManager

CHAT = TgChat(-1001, "Música", "channel", False, 3)


def closed_port() -> int:
    """Un puerto en el que seguro no escucha nadie."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@dataclass
class PNode:
    name: str
    db: Database
    src: FakeTelegramSource
    bus: EventBus
    tree: ShareTree
    cache: FileCache
    streamer: Streamer
    uploads: UploadManager
    listener: PeerListener
    client: HubClient
    connector: Connector
    downloads: DownloadManager
    dl_dir: Path
    updates: list[TransferUpdate] = field(default_factory=list)

    async def close(self) -> None:
        await self.downloads.stop()
        await self.connector.close()
        await self.client.stop()
        await self.listener.stop()
        await self.db.close()

    def ups(self, direction: str, state: str | None = None) -> list[TransferUpdate]:
        return [u for u in self.updates if u.direction == direction and (state is None or u.state == state)]


async def make_pnode(tmp_path: Path, hub, name: str, files: list[tuple[str, int]] | None = None, *,
                     listen: bool = True, advertise: int | None = None, connect_hub: bool = True,
                     max_uploads: int = 2, daily_limit: int = 20 * 1024**3, chunk_delay: float = 0.0,
                     direct_timeout: float = 5.0, **dl_kw) -> PNode:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    db = await Database.open(root / "t.db")
    src = FakeTelegramSource([CHAT], [make_file(-1001, i + 1, "audio", name=n, size=s, duration=60)
                                      for i, (n, s) in enumerate(files or [])], authorized=True)
    src.chunk_delay = chunk_delay
    await src.connect()
    await db.upsert_chats([CHAT])
    await db.set_shared(-1001, True)
    await Indexer(db, src).index_chat(-1001)
    bus = EventBus()
    updates: list[TransferUpdate] = []
    bus.subscribe(TransferUpdate, updates.append)
    tree = ShareTree(db, bus)
    cache = FileCache(root / "cache", 1024**3)
    streamer = Streamer(src, cache, db, bus)
    uploads = UploadManager(db, streamer, bus, max_uploads=max_uploads, daily_limit_bytes=daily_limit)
    listener = PeerListener(uploads.serve, expect_wait=1.0)
    if listen:
        await listener.start("127.0.0.1", 0)
    port = listener.port if advertise is None else advertise
    client = HubClient(f"ws://127.0.0.1:{hub.port}", name, "secreto1", db, tree, bus, peer_port=port,
                       register=True, slots=uploads.slots_free, queue=uploads.queue_len,
                       backoff=(0.05, 0.2))
    connector = Connector(client, listener, direct_timeout=direct_timeout, reverse_timeout=4.0)
    dl_kw.setdefault("retry_interval", 0.3)
    dl_kw.setdefault("retry_delay", 0.1)
    dl_dir = root / "descargas"
    downloads = DownloadManager(db, connector.connect, dl_dir, bus, **dl_kw)
    if connect_hub:
        client.start()
        await client.wait_connected()
    return PNode(name, db, src, bus, tree, cache, streamer, uploads, listener, client, connector, downloads,
                 dl_dir, updates)
