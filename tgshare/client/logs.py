"""Logging: RotatingFileHandler en logs/ + consola UTF-8, con filtro que oculta secretos."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from ..common.logfilter import BenignToDebug, SecretFilter, quiet_libraries

# Además de tgshare.log (todo), cada área tiene su propio archivo: (nombre, prefijos de logger, nivel mínimo).
AREA_LOGS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("errores.log", ("",), logging.WARNING),
    ("transferencias.log", ("tgshare.client.slsk.transfers", "tgshare.client.slsk.net",
                            "tgshare.client.gui.transfers_tab", "aioslsk.transfer",
                            "tgshare.client.transfers"), logging.DEBUG),
    ("busquedas.log", ("tgshare.client.gui.search_tab", "tgshare.client.slsk.shares", "tgshare.client.shares",
                       "aioslsk.search"), logging.DEBUG),
    ("red.log", ("aioslsk.network", "aioslsk.peer", "aioslsk.server", "aioslsk.room", "aioslsk.user",
                 "aioslsk.client"), logging.DEBUG),
    ("telegram.log", ("tgshare.client.telegram", "telethon"), logging.DEBUG),
    ("interfaz.log", ("tgshare.client.gui", "tgshare.client.trace"), logging.DEBUG),
)


class _Area(logging.Filter):
    def __init__(self, prefixes: tuple[str, ...], level: int):
        super().__init__()
        self.prefixes, self.level = prefixes, level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= self.level and any(
            p == "" or record.name == p or record.name.startswith(p + ".") for p in self.prefixes)


def setup_logging(logs_dir: Path, level: int = logging.INFO, console: bool = True) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for h in list(root.handlers):  # idempotente
        root.removeHandler(h)
        h.close()
    root.setLevel(level)
    quiet_libraries(level)
    for noisy in ("asyncio", "PIL", "urllib3", "charset_normalizer", "markdown_it"):
        logging.getLogger(noisy).setLevel(max(level, logging.INFO))
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    handlers: list[logging.Handler] = [
        RotatingFileHandler(logs_dir / "tgshare.log", maxBytes=10_000_000, backupCount=5, encoding="utf-8")
    ]
    if level <= logging.DEBUG:  # los archivos por área solo valen la pena con detalle
        for name, prefixes, lvl in AREA_LOGS:
            h = RotatingFileHandler(logs_dir / name, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
            h.addFilter(_Area(prefixes, lvl))
            handlers.append(h)
    if console:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        handlers.append(logging.StreamHandler())
    for h in handlers:
        h.setFormatter(fmt)
        h.addFilter(SecretFilter())
        root.addHandler(h)
    for name in ("aioslsk.search.manager", "aioslsk.transfer.state"):  # ruido esperable de la red P2P
        lg = logging.getLogger(name)
        for f in [f for f in lg.filters if isinstance(f, BenignToDebug)]:
            lg.removeFilter(f)
        lg.addFilter(BenignToDebug())
