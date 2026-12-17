"""Trama peer<->peer: uint32 big-endian con la longitud + JSON utf-8."""
import asyncio
import json
import struct
from typing import Any

MAX_FRAME = 1 << 20  # 1 MiB


class FrameTooLarge(Exception):
    """La trama supera MAX_FRAME. El llamador debe cerrar la conexión."""


async def send(w: asyncio.StreamWriter, obj: Any) -> None:
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if len(data) > MAX_FRAME:
        raise FrameTooLarge(len(data))
    w.write(struct.pack(">I", len(data)) + data)
    await w.drain()


async def recv(r: asyncio.StreamReader) -> Any:
    """Lee una trama. Comprueba la longitud ANTES de leer el cuerpo."""
    n = struct.unpack(">I", await r.readexactly(4))[0]
    if n > MAX_FRAME:
        raise FrameTooLarge(n)
    return json.loads(await r.readexactly(n))
