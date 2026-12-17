"""Códigos QR (sin GTK, para poder probarlos): PNG para la GUI y matriz para el terminal."""
from __future__ import annotations

import io

import segno


def qr_png(text: str, scale: int = 8, border: int = 2) -> bytes:
    """PNG en blanco y negro (también legible con el tema oscuro: fondo blanco explícito)."""
    out = io.BytesIO()
    segno.make(text, error="m").save(out, kind="png", scale=scale, border=border,
                                     dark="#000000", light="#ffffff")
    return out.getvalue()
