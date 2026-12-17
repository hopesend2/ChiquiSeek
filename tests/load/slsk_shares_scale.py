"""Memoria y tiempo de `DbSharesManager` con N archivos (PLAN.md 11.2). Uso: python tests/load/slsk_shares_scale.py [-n 200000]"""
from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from aioslsk.events import EventBus as SlskBus  # noqa: E402
from aioslsk.settings import Settings  # noqa: E402
from local_scale import peak_mb  # noqa: E402

from tgshare.client.db import Database  # noqa: E402
from tgshare.client.events import EventBus  # noqa: E402
from tgshare.client.shares.tree import ShareTree  # noqa: E402
from tgshare.client.slsk.shares import DbSharesManager  # noqa: E402
from tgshare.client.telegram.fake_source import make_file  # noqa: E402
from tgshare.client.telegram.source import TgChat  # noqa: E402

WORDS = ["love", "night", "road", "fire", "blue", "story", "dream", "river", "shadow", "light"]


async def main(n: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = await Database.open(Path(tmp) / "t.db")
        chats = [TgChat(-1000 - i, f"Canal {i}", "channel", False, 1) for i in range(20)]
        await db.upsert_chats(chats)
        for c in chats:
            await db.set_shared(c.chat_id, True, types=["document", "audio", "video", "photo"])
        per = n // len(chats)
        for c in chats:
            await db.add_files([make_file(c.chat_id, i, "audio", name=f"{WORDS[i % 10]} {WORDS[i % 7]} {i}.mp3",
                                          duration=180) for i in range(1, per + 1)], c.title)
        base = peak_mb()
        bus = EventBus()
        mgr = DbSharesManager(Settings(credentials={"username": "u", "password": "p"}), SlskBus(), MagicMock(),
                              db=db, tree=ShareTree(db, bus), bus=bus)
        t = time.perf_counter()
        await mgr.rebuild()
        print(f"{n} archivos: reconstrucción {time.perf_counter() - t:.1f} s, "
              f"pico {peak_mb():.0f} MiB (antes {base:.0f})")
        t = time.perf_counter()
        for _ in range(20):
            mgr.query("love night", username="bob")
        print(f"búsqueda: {(time.perf_counter() - t) / 20 * 1000:.0f} ms")
        t = time.perf_counter()
        vis, _ = mgr.create_shares_reply("bob")
        print(f"listado completo: {time.perf_counter() - t:.1f} s ({sum(len(d.files) for d in vis)} archivos)")
        await db.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=200_000)
    asyncio.run(main(ap.parse_args().n))
