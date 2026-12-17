import asyncio
import struct

import pytest

from tgshare.common.framing import MAX_FRAME, FrameTooLarge, recv, send


async def _pair():
    got: asyncio.Future = asyncio.get_running_loop().create_future()

    async def handler(r, w):
        got.set_result((r, w))

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    cr, cw = await asyncio.open_connection("127.0.0.1", port)
    sr, sw = await got
    return server, (cr, cw), (sr, sw)


async def test_roundtrip():
    server, (_, cw), (sr, sw) = await _pair()
    msg = {"t": "hello", "v": 1, "user": "ñandú", "tok": "abc"}
    await send(cw, msg)
    assert await recv(sr) == msg
    cw.close()
    sw.close()
    server.close()


async def test_oversized_incoming_frame_rejected_without_hanging():
    server, (_, cw), (sr, sw) = await _pair()
    # El emisor anuncia 10 MiB y solo manda la cabecera: recv no debe esperar el cuerpo.
    cw.write(struct.pack(">I", 10 * 1024 * 1024))
    await cw.drain()
    with pytest.raises(FrameTooLarge):
        await asyncio.wait_for(recv(sr), timeout=2)
    cw.close()
    sw.close()
    server.close()


async def test_oversized_outgoing_frame_rejected():
    server, (_, cw), (_, sw) = await _pair()
    with pytest.raises(FrameTooLarge):
        await send(cw, {"x": "a" * (MAX_FRAME + 1)})
    cw.close()
    sw.close()
    server.close()
