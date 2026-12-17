"""Logging: RotatingFileHandler en logs/ + consola UTF-8, con filtro que oculta secretos."""
from __future__ import annotations

import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

# api_hash, contraseñas, sesión y códigos de login nunca deben llegar a un log.
_SECRET = re.compile(
    r"(?i)\b(api_hash|password|pw|pass|session|code|token)\b(\s*[=:]\s*)(\S+)"
)


class SecretFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        redacted = _SECRET.sub(r"\1\2***", msg)
        if redacted != msg:
            record.msg, record.args = redacted, None
        return True


def setup_logging(logs_dir: Path, level: int = logging.INFO, console: bool = True) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for h in list(root.handlers):  # idempotente
        root.removeHandler(h)
        h.close()
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    handlers: list[logging.Handler] = [
        RotatingFileHandler(logs_dir / "tgshare.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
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
