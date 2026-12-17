"""Usuarios del hub: SQLite + argon2id (PLAN.md 5.2). Es lo único que el hub guarda en disco."""
from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,24}$")
MIN_PASSWORD, MAX_PASSWORD = 6, 128

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  username   TEXT PRIMARY KEY COLLATE NOCASE,
  pw_hash    TEXT NOT NULL,
  created_at TEXT NOT NULL,
  banned     INTEGER NOT NULL DEFAULT 0
);
"""


class AuthError(Exception):
    """`reason` es uno de los motivos de `login_err` (protocol.LOGIN_ERRORS)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def valid_username(name: str) -> bool:
    return bool(NAME_RE.match(name))


class UserStore:
    def __init__(self, conn: aiosqlite.Connection, hasher: PasswordHasher | None = None):
        self.conn = conn
        self.hasher = hasher or PasswordHasher()  # argon2id por defecto
        self._dummy = self.hasher.hash("tgshare-dummy")  # para igualar tiempos si el usuario no existe
        self._register_lock = asyncio.Lock()

    @classmethod
    async def open(cls, path: Path | str, hasher: PasswordHasher | None = None) -> UserStore:
        conn = await aiosqlite.connect(str(path))
        conn.row_factory = aiosqlite.Row
        await conn.executescript(SCHEMA)
        await conn.commit()
        return cls(conn, hasher)

    async def close(self) -> None:
        await self.conn.close()

    async def _verify(self, pw_hash: str, pw: str) -> bool:
        try:
            return await asyncio.to_thread(self.hasher.verify, pw_hash, pw)
        except (VerificationError, InvalidHashError):
            return False

    async def _get(self, username: str) -> aiosqlite.Row | None:
        cur = await self.conn.execute("SELECT * FROM users WHERE username=?", (username,))
        return await cur.fetchone()

    async def authenticate(self, username: str, pw: str, register: bool = False) -> str:
        """Devuelve el nombre canónico (tal como se registró) o lanza AuthError.

        `register=True` crea la cuenta si no existe; si existe con otra contraseña → `taken`.
        """
        if not valid_username(username):
            raise AuthError("invalid_name")
        if not MIN_PASSWORD <= len(pw) <= MAX_PASSWORD:
            raise AuthError("bad_credentials")
        async with self._register_lock:  # evita que dos registros simultáneos pisen el mismo nombre
            row = await self._get(username)
            if row is None:
                if not register:
                    await self._verify(self._dummy, pw)  # no revelar si el usuario existe por el tiempo
                    raise AuthError("bad_credentials")
                pw_hash = await asyncio.to_thread(self.hasher.hash, pw)
                await self.conn.execute(
                    "INSERT INTO users(username, pw_hash, created_at) VALUES(?,?,?)",
                    (username, pw_hash, datetime.now(UTC).isoformat()),
                )
                await self.conn.commit()
                return username
        if not await self._verify(row["pw_hash"], pw):
            raise AuthError("taken" if register else "bad_credentials")
        if row["banned"]:  # solo se revela tras acertar la contraseña
            raise AuthError("banned")
        return row["username"]

    async def set_banned(self, username: str, banned: bool = True) -> bool:
        cur = await self.conn.execute("UPDATE users SET banned=? WHERE username=?", (int(banned), username))
        await self.conn.commit()
        return cur.rowcount > 0
