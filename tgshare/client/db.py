"""Esquema, migraciones y consultas del cliente (aiosqlite). PLAN.md 5.1."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import aiosqlite

from .telegram.source import KINDS, TgChat

SCHEMA_VERSION = 1
DEFAULT_TYPES = "document,audio,video"

SCHEMA_V1 = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE chats(
  chat_id      INTEGER PRIMARY KEY,
  title        TEXT NOT NULL,
  kind         TEXT NOT NULL,
  protected    INTEGER NOT NULL DEFAULT 0,
  shared       INTEGER NOT NULL DEFAULT 0,
  alias        TEXT,
  types        TEXT NOT NULL DEFAULT 'document,audio,video',
  available    INTEGER NOT NULL DEFAULT 1,
  indexed_at   TEXT
);

CREATE TABLE chat_sync(
  chat_id      INTEGER NOT NULL,
  kind         TEXT NOT NULL,
  last_msg_id  INTEGER NOT NULL DEFAULT 0,
  done         INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(chat_id, kind)
);

CREATE TABLE files(
  id         INTEGER PRIMARY KEY,
  chat_id    INTEGER NOT NULL,
  msg_id     INTEGER NOT NULL,
  key        TEXT NOT NULL,
  kind       TEXT NOT NULL,
  name       TEXT NOT NULL,
  size       INTEGER NOT NULL,
  mime       TEXT,
  date       TEXT,
  duration   INTEGER,
  width      INTEGER, height INTEGER,
  performer  TEXT, title TEXT,
  deleted    INTEGER NOT NULL DEFAULT 0,
  UNIQUE(chat_id, msg_id)
);
CREATE INDEX files_key ON files(key);
CREATE INDEX files_chat ON files(chat_id, kind);

CREATE VIRTUAL TABLE files_fts USING fts5(
  name, performer, title, folder,
  content='', tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE downloads(
  id          INTEGER PRIMARY KEY,
  peer        TEXT NOT NULL,
  remote_id   INTEGER NOT NULL,
  remote_path TEXT NOT NULL,
  size        INTEGER NOT NULL,
  local_path  TEXT NOT NULL,
  received    INTEGER NOT NULL DEFAULT 0,
  state       TEXT NOT NULL,
  error       TEXT,
  sha256      TEXT,
  created_at  TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE ignored_users(username TEXT PRIMARY KEY);
"""

# Migraciones: MIGRATIONS[n] lleva de la versión n-1 a la n. La versión 1 es el esquema inicial.
MIGRATIONS: dict[int, str] = {1: SCHEMA_V1}


class ProtectedChat(Exception):
    """El chat tiene contenido protegido (noforwards) y no se puede compartir."""


class UnknownChat(Exception):
    """El chat no está en la base de datos (ejecuta `tgshare chats` para actualizarla)."""


class Database:
    def __init__(self, conn: aiosqlite.Connection):
        self.conn = conn

    @classmethod
    async def open(cls, path: Path | str) -> Database:
        conn = await aiosqlite.connect(str(path))
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA journal_mode=WAL")
        await conn.execute("PRAGMA foreign_keys=ON")
        db = cls(conn)
        try:
            await db._migrate()
        except BaseException:
            await conn.close()
            raise
        return db

    async def close(self) -> None:
        await self.conn.close()

    async def _migrate(self) -> None:
        cur = await self.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='meta'")
        version = 0
        if await cur.fetchone():
            version = int(await self.get_meta("schema_version", "0"))
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"base de datos de una versión más nueva ({version} > {SCHEMA_VERSION})")
        for v in range(version + 1, SCHEMA_VERSION + 1):
            await self.conn.executescript(MIGRATIONS[v])  # executescript hace COMMIT implícito
            await self.conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(v),),
            )
            await self.conn.commit()

    async def schema_version(self) -> int:
        return int(await self.get_meta("schema_version", "0"))

    # ---------- chats ----------
    async def upsert_chats(self, chats: Iterable[TgChat]) -> None:
        """Sincroniza con la lista actual de Telegram.

        Conserva shared/alias/types de los chats ya conocidos. Los que ya no aparecen quedan
        `available=0`. Si un chat pasa a protegido se deja de compartir.
        """
        chats = list(chats)
        for c in chats:
            await self.conn.execute(
                "INSERT INTO chats(chat_id, title, kind, protected, available) VALUES(?,?,?,?,1) "
                "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, kind=excluded.kind, "
                "protected=excluded.protected, available=1, "
                "shared=CASE WHEN excluded.protected=1 THEN 0 ELSE chats.shared END",
                (c.chat_id, c.title, c.kind, int(c.protected)),
            )
        ids = [c.chat_id for c in chats]
        marks = ",".join("?" * len(ids))
        where = f" WHERE chat_id NOT IN ({marks})" if ids else ""
        await self.conn.execute("UPDATE chats SET available=0" + where, ids)
        await self.conn.commit()

    async def get_chat(self, chat_id: int) -> aiosqlite.Row | None:
        return await (await self.conn.execute("SELECT * FROM chats WHERE chat_id=?", (chat_id,))).fetchone()

    async def list_chats(self, shared_only: bool = False) -> list[aiosqlite.Row]:
        where = " WHERE shared=1" if shared_only else ""
        q = "SELECT * FROM chats" + where + " ORDER BY title COLLATE NOCASE"
        return list(await (await self.conn.execute(q)).fetchall())

    async def set_shared(
        self, chat_id: int, shared: bool, alias: str | None = None, types: Iterable[str] | None = None
    ) -> None:
        """Marca/desmarca un chat como compartido.

        `alias`/`types` solo se tocan si se pasan. Dejar de compartir NO borra el índice (7.3).
        """
        chat = await self.get_chat(chat_id)
        if chat is None:
            raise UnknownChat(chat_id)
        if shared and chat["protected"]:
            raise ProtectedChat(chat_id)
        sets, args = ["shared=?"], [int(shared)]
        if alias is not None:
            sets.append("alias=?")
            args.append(alias.strip() or None)  # "" = volver al título
        if types is not None:
            tl = list(dict.fromkeys(types))
            bad = [t for t in tl if t not in KINDS]
            if bad or not tl:
                raise ValueError(f"tipos no válidos: {bad or 'vacío'} (usa {','.join(KINDS)})")
            sets.append("types=?")
            args.append(",".join(tl))
        await self.conn.execute(f"UPDATE chats SET {', '.join(sets)} WHERE chat_id=?", (*args, chat_id))
        await self.conn.commit()

    async def shared_chat_ids(self) -> set[int]:
        cur = await self.conn.execute("SELECT chat_id FROM chats WHERE shared=1 AND available=1")
        rows = await cur.fetchall()
        return {r["chat_id"] for r in rows}

    # ---------- utilidades ----------
    async def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = await (await self.conn.execute("SELECT value FROM meta WHERE key=?", (key,))).fetchone()
        return row["value"] if row else default

    async def set_meta(self, key: str, value: Any) -> None:
        await self.conn.execute(
            "INSERT INTO meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
        await self.conn.commit()
