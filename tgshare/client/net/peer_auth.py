"""Autenticación mutua de los peers con claves de identidad fijadas en el primer contacto (PLAN.md 10.4).

Cada extremo firma, con su clave de identidad, un resumen del canal cifrado (`binding`: claves efímeras
y token) más su nombre y su papel (`O` = abre el socket, `A` = lo acepta). Así la firma no vale en otro
canal ni para otro usuario, y el hub —que conoce el token pero no puede firmar— no puede hacerse pasar por
nadie que ya conozcamos. La primera vez que vemos a un usuario fijamos su clave (como SSH); si luego cambia,
se corta.
"""
from __future__ import annotations

import base64
import binascii

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from ..db import Database
from ..events import EventBus, KeyChanged
from ..identity import Identity, fingerprint_b64

OPENER, ACCEPTOR = b"O", b"A"


class IdentityError(Exception):
    """El otro extremo no demostró quién es. `reason`: bad_sig | missing | changed."""

    def __init__(self, user: str, reason: str):
        super().__init__(f"{user}: {reason}")
        self.user, self.reason = user, reason


def _message(role: bytes, binding: bytes, user: str) -> bytes:
    return b"tgshare-auth-v1\0" + role + binding + user.casefold().encode()


class PeerAuth:
    def __init__(self, identity: Identity, db: Database, bus: EventBus):
        self.identity, self.db, self.bus = identity, db, bus
        self.me = ""  # nuestro nombre en el hub; lo fija el núcleo al conectar

    def sign(self, role: bytes, binding: bytes) -> tuple[str, str]:
        sig = self.identity.sign(_message(role, binding, self.me))
        return self.identity.pub_b64, base64.b64encode(sig).decode()

    async def verify(self, user: str, role: bytes, binding: bytes, id_b64: str, sig_b64: str) -> None:
        try:
            pub = base64.b64decode(id_b64, validate=True)
            sig = base64.b64decode(sig_b64, validate=True)
            Ed25519PublicKey.from_public_bytes(pub).verify(sig, _message(role, binding, user))
        except (ValueError, binascii.Error, InvalidSignature) as e:
            raise IdentityError(user, "missing" if not id_b64 else "bad_sig") from e
        pinned = await self.db.get_peer_key(user)
        if pinned is None:
            pinned = await self.db.pin_peer_key(user, id_b64)  # primer contacto: nos fiamos y lo fijamos
        if pinned != id_b64:
            self.bus.emit(KeyChanged(user, fingerprint_b64(pinned), fingerprint_b64(id_b64)))
            raise IdentityError(user, "changed")
