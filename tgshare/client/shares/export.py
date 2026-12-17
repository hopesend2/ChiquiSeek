"""Exportar la lista de compartidos a CSV o JSON (path, size, kind, dur)."""
from __future__ import annotations

import asyncio
import csv
import json
from pathlib import Path
from typing import Any

FIELDS = ("path", "size", "kind", "dur")


def _write(items: list[dict[str, Any]], path: Path, fmt: str) -> None:
    rows = [{k: it.get(k) for k in FIELDS} for it in items]
    if fmt == "csv":
        # utf-8-sig para que Excel reconozca los acentos
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            w.writerows({**r, "dur": "" if r["dur"] is None else r["dur"]} for r in rows)
    elif fmt == "json":
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        raise ValueError(f"formato desconocido: {fmt}")


def guess_format(path: Path | str) -> str:
    return "json" if str(path).lower().endswith(".json") else "csv"


async def export_items(items: list[dict[str, Any]], path: Path | str, fmt: str | None = None) -> None:
    path = Path(path)
    await asyncio.to_thread(_write, items, path, fmt or guess_format(path))
