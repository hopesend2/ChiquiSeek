"""Comandos para probar sin GUI: tg-login, chats, share, unshare."""
from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections.abc import Callable, Sequence
from contextlib import aclosing
from pathlib import Path

from .config import Config, Paths, load_config, save_config
from .db import Database, ProtectedChat, UnknownChat
from .events import EventBus, IndexDone, IndexPaused, IndexProgress
from .logs import setup_logging
from .shares.export import export_items, guess_format
from .shares.indexer import ChatNotShared, Indexer
from .shares.tree import ShareTree, TreeNode, row_path
from .telegram.source import (
    BadCode,
    BadPassword,
    FileGone,
    NeedPassword,
    TelegramSource,
    TelegramUnavailable,
)
from .transfers.cache import FileCache, sha256_file
from .transfers.streamer import Streamer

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

def print_qr(url: str) -> None:
    """Dibuja el QR en el terminal (y deja la URL por si el terminal no lo muestra bien)."""
    import segno

    print()
    segno.make(url, error="m").terminal(compact=True, border=2)
    print(f"{url}\n")


async def _qr_login(src) -> None:
    print("Abre Telegram en el móvil → Ajustes → Dispositivos → Vincular dispositivo de escritorio, "
          "y escanea este código (se renueva solo cada ~30 s):")
    async for url in src.qr_login():
        print_qr(url)


async def cmd_tg_login(paths: Paths, cfg: Config, factory: SourceFactory, use_phone: bool = False) -> None:
    if not cfg.api_id or not cfg.api_hash:
        print("Necesitas un api_id y un api_hash: https://my.telegram.org → «API development tools».")
        try:
            cfg.api_id = int(ask("api_id: "))
        except ValueError as e:
            raise CliError("api_id debe ser un número") from e
        cfg.api_hash = ask("api_hash: ", secret=True)
        if not cfg.api_hash:
            raise CliError("api_hash vacío")
        cfg.api_builtin = False
        save_config(paths, cfg)
    print("AVISO: telegram.session da acceso completo a tu cuenta; no la compartas. "
          "Se recomienda usar una cuenta secundaria.")
    src = factory(paths, cfg)
    await src.connect()
    try:
        if await src.is_authorized():
            print("Ya has iniciado sesión en Telegram.")
            return
        try:
            try:
                if use_phone:
                    phone = ask("Teléfono (con prefijo, p. ej. +34600111222): ")
                    await src.send_code(phone)
                    await src.sign_in(phone, ask("Código recibido en Telegram: "))
                else:
                    await _qr_login(src)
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


def format_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}".replace(".", ",")
        size /= 1024
    raise AssertionError  # pragma: no cover


def format_duration(sec: int | None) -> str:
    if sec is None:
        return ""
    h, rest = divmod(int(sec), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


async def cmd_index(paths: Paths, cfg: Config, factory: SourceFactory, chat_id: int | None) -> None:
    db = await Database.open(paths.db)
    try:
        src = factory(paths, cfg)
        await src.connect()
        try:
            if not await src.is_authorized():
                raise CliError("No has iniciado sesión: ejecuta `tgshare tg-login`.")
            bus = EventBus()
            titles = {r["chat_id"]: r["title"] for r in await db.list_chats()}
            def name(chat_id: int) -> str:
                return titles.get(chat_id, str(chat_id))

            bus.subscribe(IndexProgress, lambda e: print(f"  {name(e.chat_id)} [{e.kind}]: {e.count}"))
            bus.subscribe(IndexPaused, lambda e: print(f"  Telegram pide esperar {e.seconds} s…"))
            bus.subscribe(IndexDone, lambda e: print(f"Listo: {name(e.chat_id)} ({e.total} archivos)"))
            indexer = Indexer(db, src, bus)
            await indexer.refresh_chats()
            if chat_id is not None:
                try:
                    await indexer.index_chat(chat_id)
                except ChatNotShared as e:
                    raise CliError(f"El chat {chat_id} no está compartido o no está disponible.") from e
            else:
                if not await db.list_chats(shared_only=True):
                    raise CliError("No hay chats compartidos: usa `tgshare share <chat_id>`.")
                await indexer.index_all()
        finally:
            await src.disconnect()
    finally:
        await db.close()


def _print_tree(node: TreeNode, indent: int = 0) -> None:
    for ch in node.sorted_children():
        if ch.is_dir:
            print("  " * indent + f"[{ch.name}]")
            _print_tree(ch, indent + 1)
        else:
            it = ch.item
            extra = f"  {format_duration(it['dur'])}" if it["dur"] is not None else ""
            print("  " * indent + f"{ch.name}  ({format_size(it['size'])}){extra}")


async def cmd_tree(paths: Paths) -> None:
    db = await Database.open(paths.db)
    try:
        st = ShareTree(db)
        if not await st.items():
            print("No hay archivos compartidos (¿has ejecutado `tgshare index`?).")
            return
        _print_tree(await st.tree())
        t = await st.totals()
        print(f"\n{t.files} archivos, {t.folders} carpetas, {format_size(t.size)}")
    finally:
        await db.close()


async def cmd_find(paths: Paths, text: str) -> None:
    db = await Database.open(paths.db)
    try:
        rows = await db.search_files(text)
        if not rows:
            print("Sin resultados.")
            return
        table = [
            [str(r["id"]), row_path(r), format_size(r["size"]), format_duration(r["duration"])] for r in rows
        ]
        print(format_table(["id", "ruta", "tamaño", "duración"], table))
    finally:
        await db.close()


async def cmd_export(paths: Paths, dest: Path, fmt: str | None) -> None:
    db = await Database.open(paths.db)
    try:
        items = await ShareTree(db).items()
        await export_items(items, dest, fmt)
        print(f"{len(items)} archivos exportados a {dest} ({fmt or guess_format(dest)}).")
    finally:
        await db.close()


async def cmd_fetch(paths: Paths, cfg: Config, factory: SourceFactory, file_id: int, dest: Path) -> None:
    """Baja un archivo del índice con reanudación (`dest.part`); prueba del streamer sin la red tgshare."""
    from ..common.names import safe_filename

    db = await Database.open(paths.db)
    try:
        row = await db.get_file(file_id)
        if row is None or row["deleted"]:
            raise CliError(f"No existe el archivo {file_id} en el índice.")
        if dest.is_dir():  # noqa: ASYNC240 - comando de CLI, un stat no importa
            dest = dest / safe_filename(row["name"])
        if dest.exists():
            raise CliError(f"{dest} ya existe.")
        part = dest.with_name(dest.name + ".part")
        size = row["size"]
        offset = part.stat().st_size if part.exists() else 0
        if offset > size:  # resto corrupto
            part.unlink()
            offset = 0
        src = factory(paths, cfg)
        await src.connect()
        try:
            if not await src.is_authorized():
                raise CliError("No has iniciado sesión: ejecuta `tgshare tg-login`.")
            cache = FileCache(paths.cache, cfg.cache_max_gb * 1024**3)
            cache.cleanup()
            streamer = Streamer(src, cache, db)
            if offset:
                print(f"Reanudando desde {format_size(offset)} de {format_size(size)}.")
            try:
                with open(part, "ab") as f:  # noqa: ASYNC230
                    async with aclosing(streamer.read(row, offset)) as chunks:
                        async for chunk in chunks:
                            await asyncio.to_thread(f.write, chunk)
                            offset += len(chunk)
                            print(f"\r  {offset * 100 // max(size, 1)}%", end="", file=sys.stderr, flush=True)
            except FileGone as e:
                raise CliError("El mensaje original ya no existe en Telegram.") from e
            print(file=sys.stderr)
        finally:
            await src.disconnect()
        if part.stat().st_size != size:
            got = part.stat().st_size
            raise CliError(f"Descarga incompleta ({got} de {size} bytes); vuelve a ejecutar para reanudar.")
        part.replace(dest)
        digest = await asyncio.to_thread(sha256_file, dest)
        print(f"OK: {dest} ({format_size(size)}) sha256={digest}")
    finally:
        await db.close()


# ───────────────────────── entrada ─────────────────────────

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tgshare", description="Comparte archivos de tus chats de Telegram.")
    p.add_argument("--data-dir", type=Path, help="directorio de datos (permite varias instancias)")
    p.add_argument("--debug", action="store_true", help="registro detallado en los logs")
    sub = p.add_subparsers(dest="cmd", required=True)
    p_login = sub.add_parser("tg-login", help="iniciar sesión en Telegram (por defecto con un código QR)")
    p_login.add_argument("--phone", action="store_true", help="usar teléfono y código en lugar del QR")
    sub.add_parser("chats", help="listar tus grupos y canales")
    s = sub.add_parser("share", help="compartir un chat")
    s.add_argument("chat_id", type=int)
    s.add_argument("--alias", help="nombre de carpeta visible para otros")
    s.add_argument("--types", help="document,audio,video,photo (separados por comas)")
    u = sub.add_parser("unshare", help="dejar de compartir un chat")
    u.add_argument("chat_id", type=int)
    i = sub.add_parser("index", help="indexar los chats compartidos (solo metadatos)")
    i.add_argument("chat_id", type=int, nargs="?", help="solo este chat (por defecto, todos los compartidos)")
    sub.add_parser("tree", help="mostrar el árbol de compartidos")
    f = sub.add_parser("find", help="buscar en tus compartidos")
    f.add_argument("text")
    e = sub.add_parser("export", help="exportar la lista de compartidos")
    e.add_argument("dest", type=Path)
    e.add_argument("--format", choices=["csv", "json"], help="por defecto, según la extensión")
    fe = sub.add_parser("fetch", help="bajar un archivo del índice (reanuda si se corta)")
    fe.add_argument("file_id", type=int, help="id local (columna id de `tgshare find`)")
    fe.add_argument("dest", type=Path, help="archivo o carpeta de destino")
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

        setup_logging(paths.logs, level=logging.DEBUG if args.debug else logging.WARNING)
    cfg = load_config(paths)
    factory = source_factory or default_source_factory
    try:
        match args.cmd:
            case "tg-login":
                asyncio.run(cmd_tg_login(paths, cfg, factory, args.phone))
            case "chats":
                if not cfg.api_id or not cfg.api_hash:
                    raise CliError("Falta api_id/api_hash: ejecuta `tgshare tg-login`.")
                asyncio.run(cmd_chats(paths, cfg, factory))
            case "share":
                asyncio.run(cmd_share(paths, args.chat_id, args.alias, args.types))
            case "unshare":
                asyncio.run(cmd_unshare(paths, args.chat_id))
            case "index":
                if not cfg.api_id or not cfg.api_hash:
                    raise CliError("Falta api_id/api_hash: ejecuta `tgshare tg-login`.")
                asyncio.run(cmd_index(paths, cfg, factory, args.chat_id))
            case "tree":
                asyncio.run(cmd_tree(paths))
            case "find":
                asyncio.run(cmd_find(paths, args.text))
            case "fetch":
                if not cfg.api_id or not cfg.api_hash:
                    raise CliError("Falta api_id/api_hash: ejecuta `tgshare tg-login`.")
                asyncio.run(cmd_fetch(paths, cfg, factory, args.file_id, args.dest))
            case "export":
                asyncio.run(cmd_export(paths, args.dest, args.format))
    except CliError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrumpido; vuelve a ejecutar el comando para reanudar.", file=sys.stderr)
        return 130
    except TelegramUnavailable as e:
        print(f"Sin conexión con Telegram: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
