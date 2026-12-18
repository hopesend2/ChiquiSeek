"""Traducciones puras entre los tipos de aioslsk y los de tgshare (PLAN.md 11.4)."""
from __future__ import annotations

import os
from typing import Any

from aioslsk.protocol.primitives import DirectoryData, FileData
from aioslsk.transfer.state import TransferState

from ..shares.local_indexer import KIND_BY_EXT

NET = "slsk"
ATTR_BITRATE = 0
ATTR_DURATION = 1


def kind_for(filename: str) -> str:
    ext = os.path.splitext(filename)[1][1:].lower()
    return KIND_BY_EXT.get(ext, "document")


def duration_of(f: FileData) -> int | None:
    for a in f.attributes or []:
        if a.key == ATTR_DURATION:
            return int(a.value)
    return None


def bitrate_of(f: FileData) -> int | None:
    for a in f.attributes or []:
        if a.key == ATTR_BITRATE:
            return int(a.value)
    return None


def file_to_item(remote_path: str, f: FileData) -> dict[str, Any]:
    """`remote_path` es la ruta completa tal cual la espera el otro cliente (es el `id` para descargar)."""
    shown = remote_path.replace("\\", "/")
    if shown.startswith("@@"):
        shown = shown[2:]
    return {"net": NET, "id": remote_path, "path": shown.lstrip("/"), "size": f.filesize,
            "kind": kind_for(f.filename), "dur": duration_of(f), "kbps": bitrate_of(f), "key": ""}


def result_items(files: list[FileData]) -> list[dict[str, Any]]:
    """Resultados de una búsqueda: `filename` ya es la ruta completa. Los bloqueados se descartan antes."""
    return [file_to_item(f.filename, f) for f in files]


def listing_items(directories: list[DirectoryData]) -> list[dict[str, Any]]:
    """Listado de «Explorar»: cada archivo lleva solo su nombre; la ruta es `<carpeta>\\<nombre>`."""
    items = []
    for d in directories:
        for f in d.files:
            items.append(file_to_item(f"{d.name}\\{f.filename}" if d.name else f.filename, f))
    return items


_STATES = {
    TransferState.VIRGIN: "queued",
    TransferState.UNSET: "queued",
    TransferState.QUEUED: "queued",
    TransferState.INITIALIZING: "connecting",
    TransferState.DOWNLOADING: "transferring",
    TransferState.UPLOADING: "transferring",
    TransferState.COMPLETE: "done",
    TransferState.FAILED: "failed",
    TransferState.INCOMPLETE: "failed",
    TransferState.ABORTED: "cancelled",
    TransferState.PAUSED: "paused",
}


def map_state(state: TransferState.State, remotely_queued: bool = False) -> str:
    out = _STATES[state]
    return "queued_remote" if out == "queued" and remotely_queued else out
