"""Credenciales de Telegram incluidas en el build (opcional).

`packaging/make_api_blob.py` genera `_api_blob.py` (fuera de git) a partir de `telegram.api.id` y
`telegram.api.hash`. Con él, el asistente salta el paso de credenciales y empieza directamente en el QR.
Sin él, cada usuario pone las suyas. Un api_hash dentro de un cliente nunca es realmente secreto: esto solo
evita que quede a la vista y que lo comparta el repositorio."""
from __future__ import annotations

import base64


def builtin_api() -> tuple[int, str] | None:
    try:
        from . import _api_blob  # type: ignore[attr-defined]
    except ImportError:
        return None
    key = bytes.fromhex(_api_blob.KEY)
    raw = base64.b64decode(_api_blob.BLOB)
    plain = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw)).decode()
    api_id, _, api_hash = plain.partition(":")
    return (int(api_id), api_hash) if api_id.isdigit() and api_hash else None
