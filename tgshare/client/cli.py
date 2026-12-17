"""Comandos para probar sin GUI: tg-login, chats, share, unshare."""
from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from .config import Config, Paths, load_config, save_config
from .db import Database, ProtectedChat, UnknownChat
from .logs import setup_logging
from .telegram.source import (
    BadCode,
    BadPassword,
    NeedPassword,
    TelegramSource,
    TelegramUnavailable,
)

SourceFactory = Callable[[Paths, Config], TelegramSource]


def default_source_factory(paths: Paths, cfg: Config) -> TelegramSource:
    from .telegram.telethon_source import TelethonSource

    paths.ensure()
    return TelethonSource(paths.session, cfg.api_id, cfg.api_hash)


def ask(prompt: str, secret: bool = False) -> str:
    return (getpass.getpass(prompt) if secret else input(prompt)).strip()


class CliError(Exception):
    pass


# ───────────────────────── comandos ─────────────────────────

async def cmd_tg_login(paths: Paths, cfg: Config, factory: SourceFactory) -> None:
    if not cfg.api_id or not cfg.api_hash:
        print("Necesitas un api_id y un api_hash: https://my.telegram.org → «API development tools».")
        try:
            cfg.api_id = int(ask("api_id: "))
        except ValueError as e:
            raise CliError("api_id debe ser un número") from e
        cfg.api_hash = ask("api_hash: ", secret=True)
        if not cfg.api_hash:
            raise CliError("api_hash vacío")
        save_config(paths, cfg)
    print("AVISO: telegram.session da acceso completo a tu cuenta; no la compartas. "
          "Se recomienda usar una cuenta secundaria.")
    src = factory(paths, cfg)
    await src.connect()
    try:
        if await src.is_authorized():
            print("Ya has iniciado sesión en Telegram.")
            return
        phone = ask("Teléfono (con prefijo, p. ej. +34600111222): ")
        await src.send_code(phone)
        try:
            try:
                await src.sign_in(phone, ask("Código recibido en Telegram: "))
            except NeedPassword:
                await src.sign_in_password(ask("Contraseña 2FA: ", secret=True))
        except BadCode as e:
            raise CliError("Código incorrecto o caducado.") from e
        except BadPassword as e:
            raise CliError("Contraseña 2FA incorrecta.") from e
        print("Sesión iniciada.")
    finally:
        await src.disconnect()


def _row_text(r) -> list[str]:
    return [
        str(r["chat_id"]),
        r["kind"],
        "sí" if r["protected"] else "no",
        "sí" if r["shared"] else "no",
        r["title"] + ("" if r["available"] else "  (no disponible)"),
    ]


def format_table(header: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(x) for x in col) for col in zip(header, *rows, strict=True)]
    fmt = lambda row: "  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip()  # noqa: E731
    return "\n".join([fmt(header), fmt(["-" * w for w in widths]), *map(fmt, rows)])


async def cmd_chats(paths: Paths, cfg: Config, factory: SourceFactory) -> None:
    db = await Database.open(paths.db)
    try:
        src = factory(paths, cfg)
        await src.connect()
        try:
            if not await src.is_authorized():
                raise CliError("No has iniciado sesión: ejecuta `tgshare tg-login`.")
            await db.upsert_chats(await src.list_chats())
        finally:
            await src.disconnect()
        rows = [_row_text(r) for r in await db.list_chats()]
        if not rows:
            print("No perteneces a ningún grupo o canal.")
            return
        print(format_table(["id", "tipo", "protegido", "compartido", "título"], rows))
    finally:
        await db.close()


async def cmd_share(paths: Paths, chat_id: int, alias: str | None, types: str | None) -> None:
    db = await Database.open(paths.db)
    try:
        try:
            await db.set_shared(chat_id, True, alias=alias, types=types.split(",") if types else None)
        except UnknownChat as e:
            raise CliError(f"Chat {chat_id} desconocido: ejecuta `tgshare chats` primero.") from e
        except ProtectedChat as e:
            raise CliError("Ese chat tiene el contenido protegido y no se puede compartir.") from e
        except ValueError as e:
            raise CliError(str(e)) from e
        print(f"Compartiendo chat {chat_id}.")
    finally:
        await db.close()


async def cmd_unshare(paths: Paths, chat_id: int) -> None:
    db = await Database.open(paths.db)
    try:
        try:
            await db.set_shared(chat_id, False)
        except UnknownChat as e:
            raise CliError(f"Chat {chat_id} desconocido.") from e
        print(f"Chat {chat_id} ya no se comparte (el índice se conserva).")
    finally:
        await db.close()


# ───────────────────────── entrada ─────────────────────────

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tgshare", description="Comparte archivos de tus chats de Telegram.")
    p.add_argument("--data-dir", type=Path, help="directorio de datos (permite varias instancias)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tg-login", help="iniciar sesión en Telegram")
    sub.add_parser("chats", help="listar tus grupos y canales")
    s = sub.add_parser("share", help="compartir un chat")
    s.add_argument("chat_id", type=int)
    s.add_argument("--alias", help="nombre de carpeta visible para otros")
    s.add_argument("--types", help="document,audio,video,photo (separados por comas)")
    u = sub.add_parser("unshare", help="dejar de compartir un chat")
    u.add_argument("chat_id", type=int)
    return p


def main(
    argv: Sequence[str] | None = None,
    source_factory: SourceFactory | None = None,
    setup_log: bool = True,
) -> int:
    args = build_parser().parse_args(argv)
    paths = Paths(args.data_dir)
    paths.ensure()
    if setup_log:
        import logging

        setup_logging(paths.logs, level=logging.WARNING)
    cfg = load_config(paths)
    factory = source_factory or default_source_factory
    try:
        match args.cmd:
            case "tg-login":
                asyncio.run(cmd_tg_login(paths, cfg, factory))
            case "chats":
                if not cfg.api_id or not cfg.api_hash:
                    raise CliError("Falta api_id/api_hash: ejecuta `tgshare tg-login`.")
                asyncio.run(cmd_chats(paths, cfg, factory))
            case "share":
                asyncio.run(cmd_share(paths, args.chat_id, args.alias, args.types))
            case "unshare":
                asyncio.run(cmd_unshare(paths, args.chat_id))
    except CliError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except TelegramUnavailable as e:
        print(f"Sin conexión con Telegram: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
