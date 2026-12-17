"""Canal cifrado entre peers (PLAN.md Fase 10).

Antes de cualquier trama (incluido el `hello`) el que ABRE la conexión y el que la ACEPTA hacen un
intercambio X25519 efímero y derivan dos claves ChaCha20-Poly1305 (una por sentido) con HKDF-SHA256.
El **token de conexión** que el hub reparte solo a los dos extremos entra en la derivación como sal:
sin él no se llega a las mismas claves, así que quien escucha o se interpone en la red (incluido el
relay, que solo ve bytes) no puede ni leer ni suplantar a nadie.

Límite conocido: el operador del hub también conoce el token, de modo que podría hacerse pasar por el
otro extremo. Evitarlo exige claves de identidad por usuario (ver PLAN.md, riesgos).

Formato:
    abridor → aceptador:  b"TGS1" | tokid(16) | pub_abridor(32)        (en claro; tokid es un hash)
    aceptador → abridor:  pub_aceptador(32)
    después, registros:   uint16_be longitud | ChaCha20-Poly1305(texto ≤ 16 KiB), nonce = contador de 64 bits
"""
from __future__ import annotations

import asyncio
import hashlib
import struct
from collections.abc import Awaitable, Callable
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"TGS1"
TOKID_LEN = 16
PUB_LEN = 32
HEAD_LEN = len(MAGIC) + TOKID_LEN + PUB_LEN
MAX_PLAIN = 16 * 1024
TAG = 16
HANDSHAKE_TIMEOUT = 10.0


class SecureError(ConnectionError):
    """El intercambio de claves o un registro cifrado no es válido: hay que cerrar la conexión."""


def tok_id(tok: str) -> bytes:
    """Identificador público del token (no permite recuperarlo): el aceptador lo usa para elegir el token."""
    return hashlib.sha256(b"tgshare-tokid\0" + tok.encode()).digest()[:TOKID_LEN]


def _pub(priv: X25519PrivateKey) -> bytes:
    return priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _keys(priv: X25519PrivateKey, peer_pub: bytes, tok: str, pub_open: bytes,
          pub_accept: bytes) -> tuple[bytes, bytes]:
    try:
        shared = priv.exchange(X25519PublicKey.from_public_bytes(peer_pub))
    except ValueError as e:  # punto de orden bajo: la clave compartida sería todo ceros
        raise SecureError("clave pública inválida") from e
    okm = HKDF(algorithm=hashes.SHA256(), length=64, salt=hashlib.sha256(tok.encode()).digest(),
               info=b"tgshare-v1" + pub_open + pub_accept).derive(shared)
    return okm[:32], okm[32:]  # abridor→aceptador, aceptador→abridor


def _binding(tid: bytes, pub_open: bytes, pub_accept: bytes) -> bytes:
    return hashlib.sha256(b"tgshare-binding\0" + tid + pub_open + pub_accept).digest()


def _nonce(n: int) -> bytes:
    return b"\0\0\0\0" + n.to_bytes(8, "big")


class SecureWriter:
    """Imita la parte de `asyncio.StreamWriter` que usa el resto del código."""

    def __init__(self, inner: asyncio.StreamWriter, key: bytes, binding: bytes = b""):
        self._w, self._aead, self._n = inner, ChaCha20Poly1305(key), 0
        self.binding = binding  # resumen de este canal concreto: las firmas de identidad lo cubren

    def write(self, data: bytes) -> None:
        mv = memoryview(data)
        for i in range(0, len(mv), MAX_PLAIN):
            ct = self._aead.encrypt(_nonce(self._n), bytes(mv[i:i + MAX_PLAIN]), None)
            self._n += 1
            self._w.write(struct.pack(">H", len(ct)) + ct)

    async def drain(self) -> None:
        await self._w.drain()

    def close(self) -> None:
        self._w.close()

    async def wait_closed(self) -> None:
        await self._w.wait_closed()

    def is_closing(self) -> bool:
        return self._w.is_closing()

    def get_extra_info(self, name: str, default: Any = None) -> Any:
        return self._w.get_extra_info(name, default)


class SecureReader:
    """Imita lo que usa el resto del código de `asyncio.StreamReader` (`read`, `readexactly`)."""

    def __init__(self, inner: asyncio.StreamReader, key: bytes, binding: bytes = b""):
        self._r, self._aead, self._n = inner, ChaCha20Poly1305(key), 0
        self.binding = binding
        self._buf = bytearray()
        self._eof = False

    async def _fill(self) -> bool:
        """Lee y descifra un registro. False si el otro lado cerró limpiamente entre registros."""
        try:
            head = await self._r.readexactly(2)
        except asyncio.IncompleteReadError as e:
            if e.partial:
                raise SecureError("registro cortado") from e
            self._eof = True
            return False
        (n,) = struct.unpack(">H", head)
        if not TAG < n <= MAX_PLAIN + TAG:
            raise SecureError("longitud de registro inválida")
        try:
            ct = await self._r.readexactly(n)
        except asyncio.IncompleteReadError as e:
            raise SecureError("registro cortado") from e
        try:
            self._buf += self._aead.decrypt(_nonce(self._n), ct, None)
        except InvalidTag as e:
            raise SecureError("registro corrupto o clave incorrecta") from e
        self._n += 1
        return True

    async def readexactly(self, n: int) -> bytes:
        while len(self._buf) < n:
            if self._eof or not await self._fill():
                partial = bytes(self._buf)
                self._buf.clear()
                raise asyncio.IncompleteReadError(partial, n)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    async def read(self, n: int = -1) -> bytes:
        if n == 0:
            return b""
        if not self._buf and (self._eof or not await self._fill()):
            return b""
        if n < 0:
            while not self._eof and await self._fill():
                pass
            n = len(self._buf)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def at_eof(self) -> bool:
        return self._eof and not self._buf


async def open_channel(r: asyncio.StreamReader, w: asyncio.StreamWriter, tok: str,
                       timeout: float = HANDSHAKE_TIMEOUT,  # noqa: ASYNC109
                       ) -> tuple[SecureReader, SecureWriter]:
    """Lado que ABRE el socket. Devuelve el par cifrado; el `hello` ya debe ir dentro."""
    priv = X25519PrivateKey.generate()
    mine = _pub(priv)
    w.write(MAGIC + tok_id(tok) + mine)
    await w.drain()
    try:
        theirs = await asyncio.wait_for(r.readexactly(PUB_LEN), timeout)
    except asyncio.IncompleteReadError as e:
        raise SecureError("el otro extremo cerró durante el intercambio de claves") from e
    k_oa, k_ao = _keys(priv, theirs, tok, mine, theirs)
    bind = _binding(tok_id(tok), mine, theirs)
    return SecureReader(r, k_ao, bind), SecureWriter(w, k_oa, bind)


async def accept_channel(r: asyncio.StreamReader, w: asyncio.StreamWriter,
                         find_tok: Callable[[bytes], Awaitable[str | None]],
                         timeout: float = HANDSHAKE_TIMEOUT,  # noqa: ASYNC109
                         ) -> tuple[SecureReader, SecureWriter, str]:
    """Lado que ACEPTA. `find_tok(tokid)` da el token esperado o None (se cierra sin responder)."""
    try:
        magic = await asyncio.wait_for(r.readexactly(len(MAGIC)), timeout)
        if magic != MAGIC:  # basura o un cliente antiguo (sin cifrado): se corta enseguida
            raise SecureError("no es un canal tgshare")
        head = magic + await asyncio.wait_for(r.readexactly(HEAD_LEN - len(MAGIC)), timeout)
    except asyncio.IncompleteReadError as e:
        raise SecureError("cabecera incompleta") from e
    tok = await find_tok(head[4:4 + TOKID_LEN])
    if tok is None:
        raise SecureError("token desconocido")
    their_pub = head[4 + TOKID_LEN:]
    priv = X25519PrivateKey.generate()
    mine = _pub(priv)
    k_oa, k_ao = _keys(priv, their_pub, tok, their_pub, mine)
    w.write(mine)
    await w.drain()
    bind = _binding(head[4:4 + TOKID_LEN], their_pub, mine)
    return SecureReader(r, k_oa, bind), SecureWriter(w, k_ao, bind), tok
