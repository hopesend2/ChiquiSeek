import asyncio
from types import SimpleNamespace

import pytest

from tgshare.client.slsk.transfers import UploadStalled, _send_watched


async def test_stalled_send_is_cancelled():
    t = SimpleNamespace(bytes_transfered=0)
    cancelled = asyncio.Event()

    async def hang():
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    with pytest.raises(UploadStalled):
        await _send_watched(hang(), t, stall=0.2, tick=0.05)
    assert cancelled.is_set()


async def test_progress_keeps_send_alive():
    t = SimpleNamespace(bytes_transfered=0)

    async def slow():
        for _ in range(8):
            await asyncio.sleep(0.05)
            t.bytes_transfered += 1
        return "ok"

    assert await _send_watched(slow(), t, stall=0.2, tick=0.02) == "ok"
