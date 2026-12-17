"""Filtro de logging que oculta secretos (compartido por el cliente y el hub)."""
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


def quiet_libraries(level: int) -> None:
    """Las bibliotecas de red registran, en DEBUG, tramas completas (login con contraseña, teléfono…):
    nunca bajan de INFO (websockets, aioslsk) / WARNING (telethon), pida lo que pida el usuario."""
    logging.getLogger("websockets").setLevel(max(level, logging.INFO))
    logging.getLogger("telethon").setLevel(max(level, logging.WARNING))
    logging.getLogger("aioslsk").setLevel(max(level, logging.INFO))  # puede volcar el login
