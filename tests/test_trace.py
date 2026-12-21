"""El trazado no debe volcar contenido de archivos ni valores devueltos al log."""
from __future__ import annotations

import logging

from tgshare.client import trace


class _Sample:
    async def get(self):
        return b"\x00" * 10

    def name(self):
        return "secreto"

    async def read(self):  # en _SKIP_NAMES: ni se envuelve
        return b"x"


async def test_no_registra_bytes_ni_valores(caplog):
    trace.trace_class(_Sample)
    with caplog.at_level(logging.DEBUG):
        s = _Sample()
        await s.get()
        s.name()
    texto = "\n".join(r.getMessage() for r in caplog.records)
    assert "b'" not in texto and "secreto" not in texto
    assert "_Sample.get" in texto  # sí se traza la llamada


def test_short_de_bytes_solo_da_la_longitud():
    assert trace._short(b"abc") == "<bytes len=3>"
    assert trace._short(bytearray(5)) == "<bytearray len=5>"


def test_read_no_se_traza():
    assert not getattr(_Sample.read, trace._MARK, False)
