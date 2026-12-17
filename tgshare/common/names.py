"""Saneado de nombres de archivo/carpeta (Windows + anti path traversal).

Se usa al indexar y, sobre todo, al guardar descargas: los nombres remotos no son de fiar.
"""
from __future__ import annotations

import re
from pathlib import Path

MAX_NAME = 150
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _split_ext(name: str) -> tuple[str, str]:
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem or len(ext) > 16:  # ".bashrc", "sin_ext" o "extensión" absurda
        return name, ""
    return stem, "." + ext


def safe_filename(name: str | None, fallback: str = "archivo") -> str:
    name = _FORBIDDEN.sub("", name or "")
    name = name.strip().rstrip(". ")
    if name in ("", ".", ".."):
        name = fallback
    stem, ext = _split_ext(name)
    if len(name) > MAX_NAME:  # conservar la extensión
        stem = stem[: max(1, MAX_NAME - len(ext))]
    stem = stem.rstrip(". ") or fallback
    if stem.split(".")[0].upper() in _RESERVED:  # CON, CON.txt, con.tar.gz...
        stem = "_" + stem
    return stem + ext


def safe_dirname(name: str | None, fallback: str = "carpeta") -> str:
    """Igual que safe_filename pero sin tratar el último punto como extensión."""
    name = _FORBIDDEN.sub("", name or "").strip().rstrip(". ")
    if name in ("", ".", ".."):
        name = fallback
    name = name[:MAX_NAME].rstrip(". ") or fallback
    if name.split(".")[0].upper() in _RESERVED:
        name = "_" + name
    return name


def confine(base: Path | str, *parts: str) -> Path:
    """base / safe(parts...) comprobando que el resultado queda dentro de base.

    Los componentes intermedios se tratan como carpetas y el último como archivo.
    """
    root = Path(base).resolve()
    if not parts:
        raise ValueError("falta el nombre")
    comps = [safe_dirname(p) for p in parts[:-1]] + [safe_filename(parts[-1])]
    dest = root.joinpath(*comps).resolve()
    if not dest.is_relative_to(root):
        raise ValueError(f"ruta fuera de la carpeta de descargas: {dest}")
    return dest
