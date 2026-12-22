"""Filtro de logging que oculta secretos."""
from __future__ import annotations

import logging
import re

# api_hash, contraseñas, sesión, códigos de login y tokens de conexión nunca deben llegar a un log.
# Cubre `clave=valor`, `clave: valor` y JSON (`"pw": "valor con espacios"`).
_SECRET = re.compile(
    r"""(?ix)
    \b(api_hash|password|pw|pass|md5hash|session|code|tok|token)\b
    (["']?\s*[=:]\s*)
    ("(?:[^"\\]|\\.)*"|'[^']*'|[^\s,}\]]+)
    """
)


def redact(text: str) -> str:
    return _SECRET.sub(r"\1\2***", text)


class SecretFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        redacted = redact(msg)
        if redacted != msg:
            record.msg, record.args = redacted, None
        return True


_BENIGN = re.compile(
    r"failed to deliver search results"
    r"|undefined state transition from (COMPLETE|FAILED|ABORTED|INCOMPLETE) to ABORTED"
    r"|undefined state transition from QUEUED to QUEUED"
)


class BenignToDebug(logging.Filter):
    """Avisos de aioslsk esperables en una red P2P: pasan a DEBUG (fuera de errores.log)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno == logging.WARNING and _BENIGN.search(record.getMessage()):
            record.levelno, record.levelname = logging.DEBUG, "DEBUG"
            return logging.getLogger().isEnabledFor(logging.DEBUG)
        return True


def quiet_libraries(level: int) -> None:
    """Las bibliotecas de red registran, en DEBUG, tramas completas (login con contraseña, teléfono…):
    nunca bajan de INFO (websockets, aioslsk) / WARNING (telethon), pida lo que pida el usuario."""
    logging.getLogger("websockets").setLevel(max(level, logging.INFO))
    logging.getLogger("telethon").setLevel(max(level, logging.WARNING))
    logging.getLogger("aioslsk").setLevel(max(level, logging.INFO))  # puede volcar el login
