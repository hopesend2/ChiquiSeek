"""Clave de identidad de este usuario (Ed25519), guardada en el disco con permisos restringidos.

Sirve para demostrar quién eres a otros usuarios aunque el hub (que reparte los tokens de conexión) mienta.
Es **tu** clave: si la pierdes, los demás verán que ha cambiado y tendrán que volver a fiarse de ti.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

_RAW = serialization.Encoding.Raw, serialization.PublicFormat.Raw


def fingerprint(pub: bytes) -> str:
    """Huella para comparar de viva voz: 5 grupos de 4 hex (80 bits), p. ej. `a1b2 c3d4 e5f6 0718 293a`."""
    h = hashlib.sha256(b"tgshare-fp\0" + pub).hexdigest()[:20]
    return " ".join(h[i:i + 4] for i in range(0, 20, 4))


def fingerprint_b64(pub_b64: str) -> str:
    return fingerprint(base64.b64decode(pub_b64))


class Identity:
    def __init__(self, key: Ed25519PrivateKey):
        self._key = key
        self.pub = key.public_key().public_bytes(*_RAW)

    @classmethod
    def load_or_create(cls, path: Path) -> Identity:
        if path.exists():
            return cls(Ed25519PrivateKey.from_private_bytes(path.read_bytes()))
        key = Ed25519PrivateKey.generate()
        raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        with contextlib.suppress(OSError):
            path.chmod(0o600)
        return cls(key)

    @property
    def pub_b64(self) -> str:
        return base64.b64encode(self.pub).decode()

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.pub)

    def sign(self, data: bytes) -> bytes:
        return self._key.sign(data)
