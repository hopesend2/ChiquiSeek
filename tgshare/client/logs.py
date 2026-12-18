"""Logging: RotatingFileHandler en logs/ + consola UTF-8, con filtro que oculta secretos."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from ..common.logfilter import SecretFilter, quiet_libraries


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
    if console:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        handlers.append(logging.StreamHandler())
    for h in handlers:
        h.setFormatter(fmt)
        h.addFilter(SecretFilter())
        root.addHandler(h)
