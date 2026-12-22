"""Implementación falsa de TelegramSource para tests: chats y archivos en memoria."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from .source import (
    BadCode,
    BadPassword,
    DeletedCallback,
    FileGone,
    FloodWait,
    NeedPassword,
    NewFileCallback,
    TelegramUnavailable,
    TgChat,
    TgFile,
)

STREAM_CHUNK = 64 * 1024


def fake_byte(index: int, msg_id: int) -> int:
    """Byte número `index` del contenido del mensaje `msg_id`."""
    return (index * 7 + msg_id) % 256


def fake_slice(msg_id: int, start: int, end: int) -> bytes:
    """Bytes [start, end) del contenido; el patrón (i*7+msg_id)%256 se repite cada 256 bytes."""
    if end <= start:
        return b""
    pattern = bytes((j * 7 + msg_id) % 256 for j in range(256))
    n = end - start
    return (pattern * (n // 256 + 2))[start % 256 : start % 256 + n]


def fake_content(msg_id: int, size: int, offset: int = 0) -> bytes:
    return fake_slice(msg_id, offset, size)


class FakeTelegramSource:
    def __init__(
        self,
        chats: list[TgChat] | None = None,
        files: list[TgFile] | None = None,
        *,
        authorized: bool = False,
        phone: str = "+34600000000",
        code: str = "12345",
        password: str | None = None,
    ):
        self.chats: list[TgChat] = list(chats or [])
        self.files: dict[tuple[int, int], TgFile] = {(f.chat_id, f.msg_id): f for f in files or []}
        self.authorized = authorized
        self.phone, self.code, self.password = phone, code, password
        self.connected = False
        self.available = True  # False => connect() lanza TelegramUnavailable
        self.connect_error: Exception | None = None  # si se pone, connect() lo lanza (tras `available`)
        self.gone: set[tuple[int, int]] = set()
        self.qr_refreshes = 1   # cuántos QR se muestran antes de que el usuario escanee
        self.qr_delay = 0.0
        self._code_sent = False
        self._code_ok = False
        self._new_cbs: list[NewFileCallback] = []
        self._del_cbs: list[DeletedCallback] = []
        self.flood_plan: list[tuple[int, int]] = []  # (tras N archivos servidos, segundos) → lanza FloodWait
        self._served = 0
        self.chunk_delay = 0.0  # segundos de espera por trozo servido (para probar solapes)
        self.stream_calls: list[tuple[int, int, int]] = []  # (chat_id, msg_id, offset) para los tests

    # ---- conexión y login ----
    async def connect(self) -> None:
        if not self.available:
            raise TelegramUnavailable("sin conexión (simulado)")
        if self.connect_error is not None:
            raise self.connect_error
        self.connected = True

    async def is_authorized(self) -> bool:
        return self.authorized

    async def send_code(self, phone: str) -> None:
        self._need_connection()
        self._code_sent = True
        self._phone = phone

    async def sign_in(self, phone: str, code: str) -> None:
        self._need_connection()
        if not self._code_sent or phone != self.phone or code != self.code:
            raise BadCode
        if self.password is not None:
            self._code_ok = True
            raise NeedPassword
        self.authorized = True

    async def qr_login(self) -> AsyncIterator[str]:
        """Emite `qr_refreshes` URLs (cada una «caduca» tras `qr_delay` s) y luego «escanea» el QR."""
        self._need_connection()
        for i in range(self.qr_refreshes):
            yield f"tg://login?token=fake{i}"
            await asyncio.sleep(self.qr_delay)
        self._need_connection()
        if self.password is not None:
            self._code_ok = True
            raise NeedPassword
        self.authorized = True

    async def sign_in_password(self, password: str) -> None:
        self._need_connection()
        if not self._code_ok or password != self.password:
            raise BadPassword
        self.authorized = True

    async def disconnect(self) -> None:
        self.connected = False

    def _need_connection(self) -> None:
        if not self.connected or not self.available:
            raise TelegramUnavailable("no conectado")

    # ---- chats y archivos ----
    async def list_chats(self) -> list[TgChat]:
        self._need_connection()
        return list(self.chats)

    async def iter_files(self, chat_id: int, kind: str, min_id: int) -> AsyncIterator[TgFile]:
        self._need_connection()
        rows = sorted(
            (f for f in self.files.values() if f.chat_id == chat_id and f.kind == kind and f.msg_id > min_id),
            key=lambda f: f.msg_id,
        )
        for f in rows:
            if self.flood_plan and self._served >= self.flood_plan[0][0]:
                raise FloodWait(self.flood_plan.pop(0)[1])
            self._served += 1
            yield f

    async def open_stream(self, chat_id: int, msg_id: int, offset: int) -> AsyncIterator[bytes]:
        self._need_connection()
        self.stream_calls.append((chat_id, msg_id, offset))
        f = self.files.get((chat_id, msg_id))
        if f is None or (chat_id, msg_id) in self.gone:
            raise FileGone
        pos = offset
        while pos < f.size:
            end = min(pos + STREAM_CHUNK, f.size)
            if self.chunk_delay:
                await asyncio.sleep(self.chunk_delay)
            yield fake_slice(msg_id, pos, end)
            pos = end

    # ---- eventos en vivo ----
    def on_new_file(self, cb: NewFileCallback) -> None:
        self._new_cbs.append(cb)

    def on_deleted(self, cb: DeletedCallback) -> None:
        self._del_cbs.append(cb)

    # ---- ayudas de test para simular actividad ----
    async def simulate_new_file(self, f: TgFile) -> None:
        self.files[(f.chat_id, f.msg_id)] = f
        for cb in self._new_cbs:
            await cb(f)

    async def simulate_deleted(self, chat_id: int | None, msg_ids: list[int]) -> None:
        for (c, m) in list(self.files):
            if m in msg_ids and (chat_id is None or c == chat_id):
                self.gone.add((c, m))
        for cb in self._del_cbs:
            await cb(chat_id, list(msg_ids))

    def mark_gone(self, chat_id: int, msg_id: int) -> None:
        """open_stream lanzará FileGone para este mensaje."""
        self.gone.add((chat_id, msg_id))


def make_file(chat_id: int, msg_id: int, kind: str = "document", name: str | None = None,
              size: int = 1000, **kw) -> TgFile:
    """Atajo para construir TgFile en tests."""
    return TgFile(
        chat_id=chat_id, msg_id=msg_id, key=f"tg-d{msg_id}", kind=kind,
        name=name or f"{kind}_{msg_id}.bin", size=size, mime=kw.get("mime"),
        date=kw.get("date", "2026-01-01T00:00:00+00:00"), duration=kw.get("duration"),
        width=kw.get("width"), height=kw.get("height"), performer=kw.get("performer"),
        title=kw.get("title"),
    )
