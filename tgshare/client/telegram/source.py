"""Interfaz TelegramSource + dataclasses TgChat, TgFile (PLAN.md 7.1).

Todo el código de tgshare habla con Telegram a través de esta interfaz. Los tests usan FakeTelegramSource.
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

KINDS = ("document", "audio", "video", "photo")
CHAT_KINDS = ("group", "supergroup", "channel")


class NeedPassword(Exception):
    """La cuenta tiene 2FA: llamar a sign_in_password()."""


class BadCode(Exception):
    """Código de login incorrecto o caducado."""


class BadPassword(Exception):
    """Contraseña 2FA incorrecta."""


class SessionInvalid(Exception):
    """La sesión guardada ya no vale (revocada, caducada, cuenta borrada): hay que volver a iniciar sesión."""


class FileGone(Exception):
    """El mensaje o su archivo ya no existe (o no es accesible)."""


class TelegramUnavailable(Exception):
    """Sin conexión con Telegram; se puede reintentar."""


class FloodWait(Exception):
    """Telegram pide esperar `seconds` (espera larga; las cortas las duerme Telethon)."""

    def __init__(self, seconds: int):
        super().__init__(f"FloodWait {seconds}s")
        self.seconds = seconds


@dataclass
class TgChat:
    chat_id: int  # id "marcado" de Telethon (utils.get_peer_id)
    title: str
    kind: str  # group | supergroup | channel
    protected: bool  # noforwards
    members: int | None
    migrated_to: int | None = None  # id del supergrupo al que se migró este grupo básico


@dataclass
class TgFile:
    chat_id: int
    msg_id: int
    key: str  # tg-d<document.id> | tg-p<photo.id>
    kind: str  # document | audio | video | photo
    name: str
    size: int
    mime: str | None
    date: str
    duration: int | None
    width: int | None
    height: int | None
    performer: str | None
    title: str | None


NewFileCallback = Callable[[TgFile], Awaitable[None]]
DeletedCallback = Callable[[int | None, list[int]], Awaitable[None]]  # (chat_id o None, msg_ids)


class TelegramSource(Protocol):
    # `qr_login()` es un generador asíncrono: emite la URL `tg://login?token=…` que hay que mostrar como QR
    # (otra nueva cada vez que caduca, ~30 s) y termina cuando el usuario la escanea con Telegram
    # («Ajustes → Dispositivos → Vincular dispositivo»). Lanza NeedPassword si la cuenta tiene 2FA (después se
    # llama a sign_in_password) y TelegramUnavailable si se cae la conexión. Cancelarlo lo cancela.
    async def connect(self) -> None: ...
    async def is_authorized(self) -> bool: ...
    async def send_code(self, phone: str) -> None: ...
    async def sign_in(self, phone: str, code: str) -> None: ...  # lanza NeedPassword
    async def sign_in_password(self, password: str) -> None: ...
    def qr_login(self) -> AsyncIterator[str]: ...  # inicio de sesión por QR; ver abajo
    async def list_chats(self) -> list[TgChat]: ...
    def iter_files(self, chat_id: int, kind: str, min_id: int) -> AsyncIterator[TgFile]: ...  # ascendente
    def open_stream(self, chat_id: int, msg_id: int, offset: int) -> AsyncIterator[bytes]: ...  # FileGone
    def on_new_file(self, cb: NewFileCallback) -> None: ...
    def on_deleted(self, cb: DeletedCallback) -> None: ...
    async def disconnect(self) -> None: ...
