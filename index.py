"""Índice local de archivos (SQLite). Fuente: Telegram o carpeta local."""
import sqlite3


class Index:
    def __init__(self, path="tgshare.db"):
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS files(
            id INTEGER PRIMARY KEY, name TEXT, size INTEGER, hash TEXT UNIQUE,
            source TEXT, ref TEXT)""")  # ref: ruta local o 'chat_id:msg_id'
        self.db.commit()

    def add(self, name, size, h, source, ref):
        self.db.execute("INSERT OR IGNORE INTO files(name,size,hash,source,ref) VALUES(?,?,?,?,?)",
                        (name, size, h, source, ref))
        self.db.commit()

    def search(self, q, limit=50):
        like = "%" + "%".join(q.lower().split()) + "%"
        return self.db.execute(
            "SELECT name,size,hash,source FROM files WHERE lower(name) LIKE ? LIMIT ?",
            (like, limit)).fetchall()

    def get(self, h):
        return self.db.execute("SELECT name,size,source,ref FROM files WHERE hash=?", (h,)).fetchone()
