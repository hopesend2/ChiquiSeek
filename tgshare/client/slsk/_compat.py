"""Parches sobre aioslsk, todos en un sitio.

Hay tres puntos frágiles que dependen del código interno de aioslsk (fijado a 1.7.x):

1. `aioslsk.shares.utils.convert_item_to_file_data` se sustituye con `install()` (función global).
2. `TgNetwork.on_message_received` (en `net.py`) reescribe un método interno de `Network`.
3. `TgTransferManager._upload_file` (en `transfers.py`) es una copia de un método de `TransferManager`;
   su huella está en `UPSTREAM_UPLOAD_FILE_SHA256` y lo comprueba `tests/test_slsk_transfers.py`.

Para los dos primeros se guarda aquí el SHA-256 del código original (`inspect.getsource`); los tests de
`tests/test_slsk_compat.py` fallan si una versión nueva de aioslsk lo cambia: hay que revisar el parche.
"""
from __future__ import annotations

import hashlib
import inspect
import io
import os
import textwrap
import tokenize

from aioslsk.protocol.primitives import Attribute, FileData
from aioslsk.shares import utils as _slsk_utils
from aioslsk.shares.model import SharedItem

_SKIP = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT,
         tokenize.ENDMARKER}


def fingerprint(fn) -> str:
    """SHA-256 del código de `fn` sin tener en cuenta el formato (espacios, saltos de línea, comentarios y
    comas finales). aioslsk 1.7.4 solo reformateó el código de 1.7.3: así no salta, pero sí si cambia
    la lógica."""
    return fingerprint_source(inspect.getsource(fn))


def fingerprint_source(src: str) -> str:
    src = textwrap.dedent(src)
    toks = [t.string for t in tokenize.generate_tokens(io.StringIO(src).readline) if t.type not in _SKIP]
    out: list[str] = []
    for i, t in enumerate(toks):
        if t == "," and i + 1 < len(toks) and toks[i + 1] in (")", "]", "}"):
            continue
        out.append(t)
    return hashlib.sha256("\x00".join(out).encode()).hexdigest()


# Huellas (`fingerprint`) del código original de aioslsk 1.7.3 (idéntico en 1.7.4 salvo el formato).
UPSTREAM_CONVERT_ITEM_SHA256 = "a00ced1f9c2b56c346eb1ceb825b4300d500b863dfd2737ef637a57b268b7068"
UPSTREAM_ON_MESSAGE_RECEIVED_SHA256 = "503268d7e4371c5960090fd5453b2fdb7113c89b90463ed6d8011af5254a9422"

_original_convert = _slsk_utils.convert_item_to_file_data
_installed = False


def _convert_item_to_file_data(shared_item: SharedItem, use_full_path: bool = True) -> FileData:
    """aioslsk calcula el tamaño de cada resultado con os.path.getsize(<ruta>) y descarta el item si falla
    (ocurriría con todos los de Telegram, que no existen en disco). Esta versión usa el tamaño de la BD para
    ellos y delega en la original para el resto."""
    from .shares import TgSharedItem  # diferido: evita el ciclo de imports

    if not isinstance(shared_item, TgSharedItem):
        return _original_convert(shared_item, use_full_path=use_full_path)
    return FileData(
        unknown=1,
        filename=shared_item.get_remote_path() if use_full_path else shared_item.filename,
        filesize=shared_item.size,
        extension=os.path.splitext(shared_item.filename)[-1][1:],
        attributes=[Attribute(*a) for a in shared_item.attributes or []],
    )


def install() -> None:
    """Aplica los parches globales de aioslsk. Es idempotente."""
    global _installed
    if _installed:
        return
    _slsk_utils.convert_item_to_file_data = _convert_item_to_file_data
    _installed = True
