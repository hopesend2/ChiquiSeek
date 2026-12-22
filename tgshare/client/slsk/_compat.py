"""Parches sobre aioslsk, todos en un sitio.

Hay tres puntos frágiles que dependen del código interno de aioslsk (fijado a 1.7.x):

1. `aioslsk.shares.utils.convert_item_to_file_data` se sustituye con `install()` (función global).
2. `TgNetwork.on_message_received` (en `net.py`) reescribe un método interno de `Network`.
3. `TgTransferManager._upload_file` (en `transfers.py`) es una copia de un método de `TransferManager`;
   su hash está en `UPSTREAM_UPLOAD_FILE_SHA256` y lo comprueba `tests/test_slsk_transfers.py`.

Para los dos primeros se guarda aquí el SHA-256 del código original (`inspect.getsource`); los tests de
`tests/test_slsk_compat.py` fallan si una versión nueva de aioslsk lo cambia: hay que revisar el parche.
"""
from __future__ import annotations

import os

from aioslsk.protocol.primitives import Attribute, FileData
from aioslsk.shares import utils as _slsk_utils
from aioslsk.shares.model import SharedItem

UPSTREAM_CONVERT_ITEM_SHA256 = "0763933b16e577053dd04caf972d44ad4e733642fc0979da7e9a78746b53e233"
UPSTREAM_ON_MESSAGE_RECEIVED_SHA256 = "7f2b35ea60c6b08f32ddb5c7b5f1fb4f5dbf8ee5e7f78cde45e300605e3e3ac5"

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
