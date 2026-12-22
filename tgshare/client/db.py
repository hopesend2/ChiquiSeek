"""Esquema, migraciones y consultas del cliente (aiosqlite). PLAN.md 5.1."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite

from ..common.names import safe_dirname
from .search_query import build_fts_query
from .telegram.source import KINDS, TgChat, TgFile

SCHEMA_VERSION = 5
DEFAULT_TYPES = "document,audio,video"
LOCAL_BASE = -(2**50)  # ids de «chat» de las carpetas locales: lejos de los de Telegram
SQL_CHUNK = 500        # máximo de parámetros en un `IN (...)`

# files_fts es una tabla sin contenido: cada alta y baja debe llevar EXACTAMENTE los mismos valores.
FTS_INSERT = "INSERT INTO files_fts(rowid, name, performer, title, folder) VALUES(?,?,?,?,?)"
FTS_DELETE = ("INSERT INTO files_fts(files_fts, rowid, name, performer, title, folder) "
              "VALUES('delete',?,?,?,?,?)")


def _chunks(items: list, n: int = SQL_CHUNK) -> Iterator[list]:
    for i in range(0, len(items), n):
        yield items[i:i + n]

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

# Fase 9: carpetas locales (chats de tipo 'folder'), descarga multi-fuente y lista de deseos.
SCHEMA_V2 = """
ALTER TABLE chats ADD COLUMN path TEXT;
ALTER TABLE files ADD COLUMN path TEXT;
ALTER TABLE files ADD COLUMN subdir TEXT;
ALTER TABLE files ADD COLUMN mtime INTEGER;
ALTER TABLE downloads ADD COLUMN key TEXT;
ALTER TABLE downloads ADD COLUMN alts TEXT;

CREATE TABLE wishes(
  id         INTEGER PRIMARY KEY,
  query      TEXT NOT NULL UNIQUE COLLATE NOCASE,
  enabled    INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  last_run   TEXT
);
CREATE TABLE wish_seen(
  wish_id INTEGER NOT NULL,
  key     TEXT NOT NULL,
  PRIMARY KEY(wish_id, key)
);
"""

# Fase 10.4: claves de identidad de otros usuarios, fijadas en el primer contacto.
SCHEMA_V3 = """
CREATE TABLE peer_keys(
  user       TEXT PRIMARY KEY COLLATE NOCASE,
  pub        TEXT NOT NULL,
  first_seen TEXT NOT NULL
);
"""

# Se elimina todo lo de la red propia (hub): descargas entre peers y claves de identidad.
SCHEMA_V4 = """
DROP TABLE IF EXISTS downloads;
DROP TABLE IF EXISTS peer_keys;
"""

# Historial de mensajes privados de Soulseek: la conversación sobrevive a reiniciar la sesión.
SCHEMA_V5 = """
CREATE TABLE pm_log(
  id   INTEGER PRIMARY KEY AUTOINCREMENT,
  user TEXT NOT NULL COLLATE NOCASE,
  mine INTEGER NOT NULL,
  ts   TEXT NOT NULL,
  text TEXT NOT NULL
);
CREATE INDEX pm_log_user ON pm_log(user, id);
"""

# Migraciones: MIGRATIONS[n] lleva de la versión n-1 a la n. La versión 1 es el esquema inicial.
MIGRATIONS: dict[int, str] = {1: SCHEMA_V1, 2: SCHEMA_V2, 3: SCHEMA_V3, 4: SCHEMA_V4, 5: SCHEMA_V5}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def folder_name(alias: str | None, title: str) -> str:
    """Nombre de carpeta visible para otros: alias o título, siempre saneado."""
    return safe_dirname(alias or title)


class ProtectedChat(Exception):
    """El chat tiene contenido protegido (noforwards) y no se puede compartir."""


class UnknownChat(Exception):
    """El chat no está en la base de datos (ejecuta `tgshare chats` para actualizarla)."""


class Database:
    def __init__(self, conn: aiosqlite.Connection):
        self.conn = conn
        self._tx_lock = asyncio.Lock()  # una sola transacción a la vez sobre la conexión compartida

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        """Todo o nada: commit al salir, rollback si hay error o cancelación."""
        async with self._tx_lock:
            try:
                yield
                await self.conn.commit()
            except BaseException:
                await self.conn.rollback()
                raise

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
        async with self.transaction():
            old = {r["chat_id"]: folder_name(r["alias"], r["title"]) for r in await self.list_chats()}
            await self.conn.executemany(
                "INSERT INTO chats(chat_id, title, kind, protected, available) VALUES(?,?,?,?,1) "
                "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, kind=excluded.kind, "
                "protected=excluded.protected, available=1, "
                "shared=CASE WHEN excluded.protected=1 THEN 0 ELSE chats.shared END",
                [(c.chat_id, c.title, c.kind, int(c.protected)) for c in chats],
            )
            ids = [c.chat_id for c in chats]
            marks = ",".join("?" * len(ids))
            where = f" AND chat_id NOT IN ({marks})" if ids else ""
            # las carpetas locales no aparecen en Telegram: su disponibilidad la decide el indexador local
            await self.conn.execute("UPDATE chats SET available=0 WHERE kind!='folder'" + where, ids)
            rows = await (await self.conn.execute("SELECT chat_id, alias, title FROM chats")).fetchall()
            current = {r["chat_id"]: folder_name(r["alias"], r["title"]) for r in rows}
            for c in chats:  # el título puede cambiar la carpeta (si no hay alias)
                new = current[c.chat_id]
                if c.chat_id in old and old[c.chat_id] != new:
                    await self._refresh_fts_folder(c.chat_id, old[c.chat_id], new)

    # ---------- carpetas locales (Fase 9) ----------
    async def add_folder(self, path: str, alias: str | None = None) -> int:
        """Registra una carpeta local como un «chat» de tipo folder. Si ya estaba, devuelve el mismo id."""
        async with self.transaction():  # el SELECT va dentro: el lock serializa las altas simultáneas
            row = await (await self.conn.execute("SELECT chat_id FROM chats WHERE kind='folder' AND path=?",
                                                 (path,))).fetchone()
            if row:
                return row["chat_id"]
            low = await (await self.conn.execute(
                "SELECT MIN(chat_id) FROM chats WHERE chat_id<=?", (LOCAL_BASE,))).fetchone()
            new_id = (low[0] - 1) if low[0] is not None else LOCAL_BASE
            title = Path(path).name or path
            await self.conn.execute(
                "INSERT INTO chats(chat_id, title, kind, protected, shared, alias, types, available, path) "
                "VALUES(?,?,?,0,0,?,?,1,?)",
                (new_id, title, "folder", (alias or "").strip() or None, "document,audio,video,photo", path))
        return new_id

    async def remove_folder(self, chat_id: int) -> None:
        """Quita la carpeta y todo su índice."""
        chat = await self.get_chat(chat_id)
        if chat is None or chat["kind"] != "folder":
            return
        async with self.transaction():
            folder = folder_name(chat["alias"], chat["title"])
            rows = await (await self.conn.execute(
                "SELECT id, name, performer, title FROM files WHERE chat_id=? AND deleted=0", (chat_id,)
            )).fetchall()
            await self.conn.executemany(FTS_DELETE, [
                (r["id"], r["name"], r["performer"] or "", r["title"] or "", folder) for r in rows])
            await self.conn.execute("DELETE FROM files WHERE chat_id=?", (chat_id,))
            await self.conn.execute("DELETE FROM chats WHERE chat_id=?", (chat_id,))

    async def set_available(self, chat_id: int, available: bool) -> None:
        async with self.transaction():
            await self.conn.execute("UPDATE chats SET available=? WHERE chat_id=?",
                                    (int(available), chat_id))

    async def local_files(self, chat_id: int) -> list[aiosqlite.Row]:
        cur = await self.conn.execute("SELECT * FROM files WHERE chat_id=?", (chat_id,))
        return list(await cur.fetchall())

    async def sync_local_files(self, chat_id: int, found: list[Any], folder: str) -> tuple[int, int, int]:
        """Pone el índice de la carpeta al día con lo encontrado en disco (todo o nada).

        `found`: objetos con path, subdir, name, size, mtime, kind, key.
        Devuelve (nuevos, cambiados, borrados).
        """
        added = changed = removed = 0
        async with self.transaction():
            old = {r["path"]: r for r in await self.local_files(chat_id)}
            seen: set[str] = set()
            next_msg = (await (await self.conn.execute(
                "SELECT COALESCE(MAX(msg_id), 0) FROM files WHERE chat_id=?", (chat_id,))).fetchone())[0]
            first_new = next_msg + 1
            new_rows: list[tuple] = []
            new_names: dict[int, str] = {}  # msg_id -> nombre
            revived: list[tuple] = []
            updates: list[tuple] = []
            for f in found:
                seen.add(f.path)
                r = old.get(f.path)
                if r is None:
                    next_msg += 1
                    new_rows.append((chat_id, next_msg, f.key, f.kind, f.name, f.size, f.path,
                                     f.subdir, f.mtime))
                    new_names[next_msg] = f.name
                    added += 1
                    continue
                if r["deleted"]:  # reapareció
                    revived.append((r["id"], r["name"], "", "", folder))
                if r["deleted"] or (r["size"], r["mtime"], r["kind"]) != (f.size, f.mtime, f.kind):
                    updates.append((f.size, f.mtime, f.kind, f.key, r["id"]))
                    changed += 1
            gone = [r for p, r in old.items() if p not in seen and not r["deleted"]]
            removed = len(gone)
            await self.conn.executemany(
                "INSERT INTO files(chat_id, msg_id, key, kind, name, size, path, subdir, mtime) "
                "VALUES(?,?,?,?,?,?,?,?,?)", new_rows)
            if new_rows:
                ids = await (await self.conn.execute(
                    "SELECT id, msg_id FROM files WHERE chat_id=? AND msg_id>=?", (chat_id, first_new))
                ).fetchall()
                revived += [(r["id"], new_names[r["msg_id"]], "", "", folder) for r in ids]
            await self.conn.executemany(FTS_INSERT, revived)
            await self.conn.executemany(
                "UPDATE files SET size=?, mtime=?, kind=?, key=?, deleted=0 WHERE id=?", updates)
            await self.conn.executemany(FTS_DELETE, [
                (r["id"], r["name"], r["performer"] or "", r["title"] or "", folder) for r in gone])
            await self.conn.executemany("UPDATE files SET deleted=1 WHERE id=?", [(r["id"],) for r in gone])
        return added, changed, removed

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
        new_alias = chat["alias"]
        if alias is not None:
            new_alias = alias.strip() or None  # "" = volver al título
            sets.append("alias=?")
            args.append(new_alias)
        if types is not None:
            tl = list(dict.fromkeys(types))
            bad = [t for t in tl if t not in KINDS]
            if bad or not tl:
                raise ValueError(f"tipos no válidos: {bad or 'vacío'} (usa {','.join(KINDS)})")
            sets.append("types=?")
            args.append(",".join(tl))
        async with self.transaction():
            await self.conn.execute(f"UPDATE chats SET {', '.join(sets)} WHERE chat_id=?", (*args, chat_id))
            old_f, new_f = folder_name(chat["alias"], chat["title"]), folder_name(new_alias, chat["title"])
            if old_f != new_f:
                await self._refresh_fts_folder(chat_id, old_f, new_f)

    async def migrate_chat(self, old_id: int, new_id: int) -> bool:
        """El grupo `old_id` pasó a ser el supergrupo `new_id`: éste hereda shared/alias/types y el viejo
        deja de compartirse (su índice se conserva). Devuelve True si hay que indexar el nuevo."""
        old, new = await self.get_chat(old_id), await self.get_chat(new_id)
        if old is None or new is None or not old["shared"] or new["shared"] or new["protected"]:
            return False
        await self.set_shared(new_id, True, alias=old["alias"] or "", types=old["types"].split(","))
        await self.set_shared(old_id, False)
        return True

    async def shared_chat_ids(self) -> set[int]:
        cur = await self.conn.execute("SELECT chat_id FROM chats WHERE shared=1 AND available=1")
        rows = await cur.fetchall()
        return {r["chat_id"] for r in rows}

    # ---------- utilidades ----------
    async def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = await (await self.conn.execute("SELECT value FROM meta WHERE key=?", (key,))).fetchone()
        return row["value"] if row else default

    async def set_meta(self, key: str, value: Any) -> None:
        async with self.transaction():
            await self.conn.execute(
                "INSERT INTO meta(key, value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )

    async def prune_daily_usage(self, cutoff_day: str) -> int:
        """Borra los contadores diarios de Telegram (`tg_bytes:<fecha ISO>`) anteriores a `cutoff_day`."""
        async with self.transaction():
            cur = await self.conn.execute(
                "DELETE FROM meta WHERE key LIKE 'tg_bytes:%' AND key < ?", (f"tg_bytes:{cutoff_day}",))
            return cur.rowcount

    # ---------- índice de archivos ----------
    # add_files / set_checkpoint / mark_deleted NO hacen commit: usar `async with db.transaction():`.
    # files_fts es una tabla sin contenido: cada alta y baja debe llevar EXACTAMENTE los mismos valores.

    async def add_files(self, files: Iterable[TgFile], folder: str) -> int:
        """Inserta (ignorando duplicados chat_id+msg_id) y los indexa en FTS. Devuelve cuántos son nuevos."""
        unique: dict[tuple[int, int], TgFile] = {}
        for f in files:
            unique.setdefault((f.chat_id, f.msg_id), f)  # el primero de cada clave gana
        by_chat: dict[int, list[TgFile]] = {}
        for f in unique.values():
            by_chat.setdefault(f.chat_id, []).append(f)
        new = 0
        for chat_id, items in by_chat.items():
            existing: set[int] = set()
            for part in _chunks([f.msg_id for f in items]):
                existing.update(await self._existing_msg_ids(chat_id, part))
            fresh = [f for f in items if f.msg_id not in existing]
            if not fresh:
                continue
            await self.conn.executemany(
                "INSERT OR IGNORE INTO files(chat_id, msg_id, key, kind, name, size, mime, date, duration, "
                "width, height, performer, title) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(f.chat_id, f.msg_id, f.key, f.kind, f.name, f.size, f.mime, f.date, f.duration,
                  f.width, f.height, f.performer, f.title) for f in fresh],
            )
            ids: dict[int, int] = {}
            for part in _chunks([f.msg_id for f in fresh]):
                marks = ",".join("?" * len(part))
                rows = await (await self.conn.execute(
                    f"SELECT id, msg_id FROM files WHERE chat_id=? AND msg_id IN ({marks})", (chat_id, *part)
                )).fetchall()
                ids.update({r["msg_id"]: r["id"] for r in rows})
            await self.conn.executemany(FTS_INSERT, [
                (ids[f.msg_id], f.name, f.performer or "", f.title or "", folder) for f in fresh])
            new += len(fresh)
        return new

    async def _existing_msg_ids(self, chat_id: int, msg_ids: list[int]) -> list[int]:
        marks = ",".join("?" * len(msg_ids))
        rows = await (await self.conn.execute(
            f"SELECT msg_id FROM files WHERE chat_id=? AND msg_id IN ({marks})", (chat_id, *msg_ids)
        )).fetchall()
        return [r["msg_id"] for r in rows]

    async def mark_deleted(self, chat_id: int | None, msg_ids: list[int], groups_only: bool = False) -> int:
        """Marca archivos como borrados y los saca de FTS.

        `chat_id=None` (grupos básicos: Telegram no informa del chat) → solo chats de tipo 'group'.
        """
        if not msg_ids:
            return 0
        rows: list[aiosqlite.Row] = []
        for part in _chunks(list(msg_ids)):
            rows += await self._deleted_candidates(chat_id, part, groups_only)
        await self.conn.executemany(FTS_DELETE, [
            (r["id"], r["name"], r["performer"] or "", r["ftitle"] or "",
             folder_name(r["alias"], r["ctitle"]))
            for r in rows])
        await self.conn.executemany("UPDATE files SET deleted=1 WHERE id=?", [(r["id"],) for r in rows])
        return len(rows)

    async def _deleted_candidates(self, chat_id: int | None, msg_ids: list[int],
                                  groups_only: bool) -> list[aiosqlite.Row]:
        marks = ",".join("?" * len(msg_ids))
        q = (
            "SELECT f.id, f.name, f.performer, f.title AS ftitle, c.alias, c.title AS ctitle "
            "FROM files f JOIN chats c ON c.chat_id=f.chat_id "
            f"WHERE f.deleted=0 AND f.msg_id IN ({marks})"
        )
        args: list[Any] = list(msg_ids)
        if chat_id is not None:
            q += " AND f.chat_id=?"
            args.append(chat_id)
        if chat_id is None or groups_only:
            q += " AND c.kind='group'"
        return list(await (await self.conn.execute(q, args)).fetchall())

    async def _refresh_fts_folder(self, chat_id: int, old: str, new: str) -> None:
        """La carpeta (alias/título) forma parte del texto indexado: reindexar los archivos del chat."""
        rows = await (await self.conn.execute(
            "SELECT id, name, performer, title FROM files WHERE chat_id=? AND deleted=0", (chat_id,)
        )).fetchall()
        await self.conn.executemany(FTS_DELETE, [
            (r["id"], r["name"], r["performer"] or "", r["title"] or "", old) for r in rows])
        await self.conn.executemany(FTS_INSERT, [
            (r["id"], r["name"], r["performer"] or "", r["title"] or "", new) for r in rows])

    async def get_sync(self, chat_id: int, kind: str) -> tuple[int, bool]:
        row = await (await self.conn.execute(
            "SELECT last_msg_id, done FROM chat_sync WHERE chat_id=? AND kind=?", (chat_id, kind)
        )).fetchone()
        return (row["last_msg_id"], bool(row["done"])) if row else (0, False)

    async def set_checkpoint(self, chat_id: int, kind: str, last_msg_id: int, done: bool = False) -> None:
        await self.conn.execute(
            "INSERT INTO chat_sync(chat_id, kind, last_msg_id, done) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id, kind) DO UPDATE SET last_msg_id=excluded.last_msg_id, done=excluded.done",
            (chat_id, kind, last_msg_id, int(done)),
        )

    async def set_indexed_now(self, chat_id: int) -> None:
        await self.conn.execute("UPDATE chats SET indexed_at=datetime('now') WHERE chat_id=?", (chat_id,))

    async def count_files(self, chat_id: int | None = None) -> int:
        q, a = "SELECT COUNT(*) FROM files", ()
        if chat_id is not None:
            q, a = q + " WHERE chat_id=?", (chat_id,)
        return (await (await self.conn.execute(q, a)).fetchone())[0]

    # ---------- consultas sobre lo compartido ----------
    # Visible = no borrado, chat compartido y disponible, y tipo incluido en chats.types.
    _VISIBLE = (
        "f.deleted=0 AND c.shared=1 AND c.available=1 "
        "AND instr(',' || c.types || ',', ',' || f.kind || ',') > 0"
    )

    async def search_files(self, text: str, limit: int = 100) -> list[aiosqlite.Row]:
        match = build_fts_query(text)
        if match is None:
            return []
        cur = await self.conn.execute(
            "SELECT f.*, c.alias AS chat_alias, c.title AS chat_title FROM files_fts "
            "JOIN files f ON f.id = files_fts.rowid JOIN chats c ON c.chat_id = f.chat_id "
            f"WHERE files_fts MATCH ? AND {self._VISIBLE} ORDER BY files_fts.rank LIMIT ?",
            (match, limit),
        )
        return list(await cur.fetchall())

    async def shared_files(self) -> list[aiosqlite.Row]:
        """Todos los archivos visibles, en orden de inserción (estable para resolver duplicados)."""
        cur = await self.conn.execute(
            "SELECT f.*, c.alias AS chat_alias, c.title AS chat_title FROM files f "
            f"JOIN chats c ON c.chat_id = f.chat_id WHERE {self._VISIBLE} ORDER BY f.id"
        )
        return list(await cur.fetchall())

    async def get_file(self, file_id: int) -> aiosqlite.Row | None:
        """Un archivo por su id local, sin filtrar por visibilidad (herramientas del propietario)."""
        cur = await self.conn.execute(
            "SELECT f.*, c.alias AS chat_alias, c.title AS chat_title FROM files f "
            "JOIN chats c ON c.chat_id = f.chat_id WHERE f.id=?",
            (file_id,),
        )
        return await cur.fetchone()

    async def get_shared_file(self, file_id: int) -> aiosqlite.Row | None:
        """Un archivo por su id local, solo si es visible (lo que puede pedir un peer)."""
        cur = await self.conn.execute(
            "SELECT f.*, c.alias AS chat_alias, c.title AS chat_title FROM files f "
            f"JOIN chats c ON c.chat_id = f.chat_id WHERE f.id=? AND {self._VISIBLE}",
            (file_id,),
        )
        return await cur.fetchone()

    # ---------- lista de deseos ----------
    async def add_wish(self, query: str) -> int:
        query = " ".join(query.split())
        if not query:
            raise ValueError("búsqueda vacía")
        async with self.transaction():
            await self.conn.execute(
                "INSERT OR IGNORE INTO wishes(query, created_at) VALUES(?,?)", (query, _now()))
        row = await (await self.conn.execute("SELECT id FROM wishes WHERE query=?", (query,))).fetchone()
        return row["id"]

    async def list_wishes(self, enabled_only: bool = False) -> list[aiosqlite.Row]:
        q = "SELECT * FROM wishes" + (" WHERE enabled=1" if enabled_only else "") + " ORDER BY id"
        return list(await (await self.conn.execute(q)).fetchall())

    async def remove_wish(self, wish_id: int) -> None:
        async with self.transaction():
            await self.conn.execute("DELETE FROM wish_seen WHERE wish_id=?", (wish_id,))
            await self.conn.execute("DELETE FROM wishes WHERE id=?", (wish_id,))

    async def set_wish_enabled(self, wish_id: int, enabled: bool) -> None:
        async with self.transaction():
            await self.conn.execute("UPDATE wishes SET enabled=? WHERE id=?", (int(enabled), wish_id))

    async def wish_mark_seen(self, wish_id: int, keys: Iterable[str]) -> list[str]:
        """Registra las claves vistas y devuelve solo las que eran nuevas."""
        new = []
        async with self.transaction():
            for k in dict.fromkeys(keys):
                cur = await self.conn.execute(
                    "INSERT OR IGNORE INTO wish_seen(wish_id, key) VALUES(?,?)", (wish_id, k))
                if cur.rowcount == 1:
                    new.append(k)
        return new

    async def touch_wish(self, wish_id: int) -> None:
        async with self.transaction():
            await self.conn.execute("UPDATE wishes SET last_run=? WHERE id=?", (_now(), wish_id))

    # ---------- mensajes privados ----------
    async def add_pm(self, user: str, mine: bool, text: str) -> None:
        async with self.transaction():
            await self.conn.execute("INSERT INTO pm_log(user, mine, ts, text) VALUES(?,?,?,?)",
                                    (user, int(mine), _now(), text))

    async def load_pms(self, per_user: int = 200) -> list[aiosqlite.Row]:
        """Los últimos `per_user` mensajes de cada usuario, de más antiguo a más nuevo (ordenados por id)."""
        return list(await (await self.conn.execute(
            "SELECT user, mine, ts, text FROM ("
            " SELECT id, user, mine, ts, text, ROW_NUMBER() OVER (PARTITION BY user ORDER BY id DESC) AS n"
            " FROM pm_log) WHERE n <= ? ORDER BY id", (per_user,))).fetchall())

    async def delete_pms(self, user: str) -> None:
        async with self.transaction():
            await self.conn.execute("DELETE FROM pm_log WHERE user=?", (user,))

    # ---------- usuarios ignorados ----------
    async def list_ignored(self) -> set[str]:
        rows = await (await self.conn.execute("SELECT username FROM ignored_users")).fetchall()
        return {r["username"].lower() for r in rows}

    async def set_ignored(self, username: str, ignored: bool = True) -> None:
        async with self.transaction():
            if ignored:
                await self.conn.execute(
                    "INSERT OR IGNORE INTO ignored_users(username) VALUES(?)", (username,)
                )
            else:
                await self.conn.execute(
                    "DELETE FROM ignored_users WHERE username=? COLLATE NOCASE", (username,)
                )
