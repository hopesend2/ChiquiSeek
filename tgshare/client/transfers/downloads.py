"""Descargas persistentes con reanudación y verificación (PLAN.md 7.8).

Estados (`downloads.state`): queued_local → connecting → transferring → done
                              │                 └→ queued_remote (el peer nos puso en cola) → connecting …
                              └ paused / failed / cancelled
Se escribe en `local_path + ".part"`; el `offset` de cada intento es el tamaño real del `.part`.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ...common import protocol as P
from ...common.framing import FrameTooLarge, recv, send
from ...common.names import confine
from ..db import Database
from ..events import EventBus, TransferUpdate
from ..net.connector import ConnectFailed, PeerConn, PeerOffline
from ..net.peer_auth import IdentityError
from .throttle import RateLimiter

log = logging.getLogger(__name__)

CHUNK = 256 * 1024
READ_TIMEOUT = 60.0
RESPONSE_TIMEOUT = 30.0
UPDATE_EVERY = 0.25
SAVE_EVERY = 1.0

REQUEUE_ON_START = ("queued_local", "connecting", "queued_remote", "transferring")


class IgnoredUser(Exception):
    pass


SWITCHABLE = ("not_shared", "gone", "ignored", "too_big")  # «este peer no puede darme el archivo»


class _Outcome:
    DONE, FAILED, QUEUED, RETRY, SWITCH = "done", "failed", "queued", "retry", "switch"


class DownloadManager:
    def __init__(
        self,
        db: Database,
        connect: Callable[[str], Awaitable[PeerConn]],
        download_dir: Path | str,
        bus: EventBus | None = None,
        *,
        max_downloads: int = 3,
        speed_kbps: int = 0,
        retry_interval: float = 60.0,  # reintento del flujo de conexión si el peer nos puso en cola
        retry_delay: float = 5.0,  # espera tras un corte o un fallo de conexión
        max_attempts: int = 10,  # fallos de conexión/corte seguidos antes de dar la descarga por fallida
    ):
        self.db, self._connect, self.dir = db, connect, Path(download_dir)
        self.bus = bus or EventBus()
        self.sem = asyncio.Semaphore(max_downloads)
        self.limiter = RateLimiter(speed_kbps * 1024)
        self.retry_interval, self.retry_delay, self.max_attempts = retry_interval, retry_delay, max_attempts
        self._tasks: dict[int, asyncio.Task] = {}

    # ───────────── ciclo de vida ─────────────
    async def start(self) -> None:
        """Al arrancar vuelven a la cola las descargas sin terminar (pausadas y fallidas esperan)."""
        for row in await self.db.list_downloads(REQUEUE_ON_START):
            self._spawn(row["id"])

    async def stop(self) -> None:
        tasks = list(self._tasks.values())
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    def _spawn(self, did: int) -> None:
        if did not in self._tasks or self._tasks[did].done():
            task = asyncio.create_task(self._run(did))
            self._tasks[did] = task
            task.add_done_callback(lambda t, d=did: self._tasks.get(d) is t and self._tasks.pop(d, None))

    # ───────────── API ─────────────
    async def enqueue(self, peer: str, item: dict[str, Any],
                      alts: list[tuple[str, int]] | None = None) -> int:
        """Pone en cola un archivo del listado de `peer` (item = {id, path, size…}); devuelve downloads.id.

        `alts` = otras fuentes del MISMO archivo (misma `key`): [(usuario, id remoto)]. Si `peer` no responde,
        lo niega o no tiene el archivo, se prueba con la siguiente conservando lo ya descargado.
        """
        ignored = await self.db.list_ignored()
        if peer.lower() in ignored:
            raise IgnoredUser(peer)
        alts = [(u, i) for u, i in dict.fromkeys(alts or [])
                if u.lower() not in ignored and u.lower() != peer.lower()]
        existing = await self.db.find_active_download(peer, item["id"])
        if existing is not None:
            return existing["id"]
        parts = [p for p in item["path"].split("/") if p]
        if not parts:
            raise ValueError("ruta remota vacía")
        local = await self._unique(confine(self.dir, *parts))  # nunca fuera de la carpeta de descargas
        did = await self.db.add_download(peer, item["id"], item["path"], item["size"], str(local),
                                         key=item.get("key"), alts=json.dumps(alts) if alts else None)
        self._spawn(did)
        return did

    async def pause(self, did: int) -> None:
        await self._stop_task(did)
        await self.db.update_download(did, state="paused")
        await self._emit(did)

    async def resume(self, did: int) -> None:
        """Reanuda una descarga pausada o fallida (el `.part` se conserva)."""
        row = await self.db.get_download(did)
        if row is None or row["state"] in ("done", "cancelled"):
            return
        await self.db.update_download(did, state="queued_local", error=None)
        self._spawn(did)

    async def cancel(self, did: int) -> None:
        await self._stop_task(did)
        row = await self.db.get_download(did)
        if row is not None and row["state"] != "done":
            Path(row["local_path"] + ".part").unlink(missing_ok=True)
            await self.db.update_download(did, state="cancelled")
            await self._emit(did)

    async def _stop_task(self, did: int) -> None:
        task = self._tasks.pop(did, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def wait(self, did: int, timeout: float | None = None) -> str:  # noqa: ASYNC109
        """Espera a que la descarga termine (o falle/cancele). Devuelve su estado final. Para tests y CLI."""
        async def poll() -> str:
            while True:
                row = await self.db.get_download(did)
                if row["state"] in ("done", "failed", "cancelled", "paused"):
                    return row["state"]
                await asyncio.sleep(0.02)

        return await asyncio.wait_for(poll(), timeout)

    async def _unique(self, path: Path) -> Path:
        base, n = path, 1
        while (path.exists() or Path(str(path) + ".part").exists()
               or await self.db.local_path_taken(str(path))):
            n += 1
            path = base.with_name(f"{base.stem} ({n}){base.suffix}")
        return path

    # ───────────── estado y eventos ─────────────
    async def _set(self, did: int, **fields: Any) -> None:
        await self.db.update_download(did, **fields)
        await self._emit(did)

    async def _emit(
        self, did: int, speed: float = 0.0, mode: str | None = None, pos: int | None = None
    ) -> None:
        row = await self.db.get_download(did)
        if row is not None:
            self.bus.emit(TransferUpdate("down", did, row["peer"], Path(row["local_path"]).name, row["size"],
                                         row["received"], row["state"], speed, row["error"], mode, pos))

    # ───────────── bucle de una descarga ─────────────
    async def _run(self, did: int) -> None:
        failures = switches = 0
        while True:
            await self._set(did, state="queued_local")
            async with self.sem:  # el hueco local solo se ocupa mientras se conecta o transfiere
                outcome, detail = await self._attempt(did)
            if outcome in (_Outcome.DONE, _Outcome.FAILED):
                return
            if outcome == _Outcome.SWITCH:
                switches += 1
                if switches <= len(await self._alts(did)):  # aún quedan fuentes sin probar en esta vuelta
                    if await self._rotate(did):
                        continue
                switches = 0  # dio la vuelta a todas: espera como un fallo normal
                outcome, detail = _Outcome.RETRY, "ninguna fuente disponible"
            else:
                switches = 0
            if outcome == _Outcome.QUEUED:  # el peer no tiene hueco: reintentar todo el flujo más tarde
                failures = 0
                await self._set(did, state="queued_remote", error=None)
                await self._emit(did, pos=detail)
                await asyncio.sleep(self.retry_interval)
                continue
            failures += 1  # fallo de conexión o corte: se conserva el .part y se reintenta
            if failures >= self.max_attempts:
                await self._set(did, state="failed", error=str(detail))
                return
            await self._set(did, state="queued_remote", error=str(detail))
            await asyncio.sleep(self.retry_delay)

    async def _alts(self, did: int) -> list[list]:
        row = await self.db.get_download(did)
        return json.loads(row["alts"]) if row and row["alts"] else []

    async def _rotate(self, did: int) -> bool:
        """Pasa a la siguiente fuente (la actual va al final de la cola). False si no hay otra."""
        alts = await self._alts(did)
        row = await self.db.get_download(did)
        if not alts:
            return False
        (peer, rid), rest = alts[0], alts[1:]
        rotated = json.dumps([*rest, [row["peer"], row["remote_id"]]])
        await self.db.update_download(did, peer=peer, remote_id=rid, alts=rotated, error=None)
        log.info("descarga %s: cambio de fuente %s → %s", did, row["peer"], peer)
        return True

    async def _fail(self, did: int, error: str) -> tuple[str, Any]:
        await self._set(did, state="failed", error=error)
        return _Outcome.FAILED, error

    async def _attempt(self, did: int) -> tuple[str, Any]:
        row = await self.db.get_download(did)
        await self._set(did, state="connecting")
        try:
            conn = await self._connect(row["peer"])
        except PeerOffline:
            return (_Outcome.SWITCH if row["alts"] else _Outcome.RETRY), "usuario desconectado"
        except IdentityError as e:
            if row["alts"]:
                return _Outcome.SWITCH, f"identidad de {e.user} no verificada ({e.reason})"
            if e.reason == "changed":
                return await self._fail(did, "la clave del usuario ha cambiado: posible suplantación")
            return await self._fail(did, "no se pudo verificar la identidad del usuario")
        except (ConnectFailed, OSError, TimeoutError, ConnectionError) as e:
            return (_Outcome.SWITCH if row["alts"] else _Outcome.RETRY), f"sin conexión con el peer ({e})"
        try:
            return await self._talk(did, row, conn)
        except (ConnectionError, OSError, TimeoutError, asyncio.IncompleteReadError, FrameTooLarge) as e:
            return _Outcome.RETRY, f"conexión cortada ({type(e).__name__})"
        finally:
            conn.writer.close()

    async def _talk(self, did: int, row: Any, conn: PeerConn) -> tuple[str, Any]:
        part = Path(row["local_path"] + ".part")
        offset = part.stat().st_size if part.exists() else 0
        if offset > row["size"]:  # resto corrupto
            part.unlink()
            offset = 0
        await send(conn.writer, P.Xfer(row["remote_id"], offset).to_dict())
        try:
            msg = P.parse_peer(await asyncio.wait_for(recv(conn.reader), RESPONSE_TIMEOUT))
        except (P.ProtocolError, ValueError):
            return await self._fail(did, "respuesta inválida del peer")
        if isinstance(msg, P.Denied):
            if row["alts"] and msg.reason in SWITCHABLE:
                return _Outcome.SWITCH, msg.reason
            return await self._fail(did, msg.reason)
        if isinstance(msg, P.Queued):
            return _Outcome.QUEUED, msg.pos
        if not isinstance(msg, P.Ready):
            return await self._fail(did, "respuesta inesperada del peer")
        if msg.size != row["size"]:  # el archivo cambió desde el listado: de cero y con el tamaño nuevo
            part.unlink(missing_ok=True)
            await self.db.update_download(did, size=msg.size, received=0)
            return _Outcome.RETRY, "el archivo cambió en el origen"
        return await self._receive(did, row, conn, msg, part, offset)

    async def _receive(self, did: int, row: Any, conn: PeerConn, ready: P.Ready, part: Path,
                       offset: int) -> tuple[str, Any]:
        size, received = ready.size, offset
        await self._set(did, state="transferring", received=received, error=None)
        await self._emit(did, mode=conn.mode)  # la UI muestra cómo se conectó (directa/inversa/relay)
        part.parent.mkdir(parents=True, exist_ok=True)
        free = await asyncio.to_thread(lambda: shutil.disk_usage(part.parent).free)
        if size - received > free:  # el tamaño lo dice el otro extremo: no dejar que llene el disco
            return await self._fail(did, "disk_full")
        t_emit = t_save = time.monotonic()
        last = received
        f = await asyncio.to_thread(open, part, "ab" if offset else "wb")
        try:
            while received < size:
                data = await asyncio.wait_for(conn.reader.read(min(CHUNK, size - received)), READ_TIMEOUT)
                if not data:  # corte: se conserva el .part y se reintenta desde ahí
                    await self.db.update_download(did, received=received)
                    return _Outcome.RETRY, "conexión cortada"
                await self.limiter.acquire(len(data))
                await asyncio.to_thread(f.write, data)
                received += len(data)
                now = time.monotonic()
                if now - t_emit >= UPDATE_EVERY:
                    speed = (received - last) / (now - t_emit)
                    self.bus.emit(TransferUpdate("down", did, row["peer"], part.with_suffix("").name, size,
                                                 received, "transferring", speed, None, conn.mode))
                    t_emit, last = now, received
                if now - t_save >= SAVE_EVERY:
                    await self.db.update_download(did, received=received)
                    t_save = now
        finally:
            await asyncio.to_thread(f.close)
        await self.db.update_download(did, received=received)
        return await self._finish(did, row, ready, part)

    async def _finish(self, did: int, row: Any, ready: P.Ready, part: Path) -> tuple[str, Any]:
        if part.stat().st_size != ready.size:
            part.unlink(missing_ok=True)
            return await self._fail(did, "size")
        digest = await asyncio.to_thread(_sha256, part)
        if ready.sha256 and digest != ready.sha256.lower():
            part.unlink(missing_ok=True)
            return await self._fail(did, "integrity")
        os.replace(part, row["local_path"])
        await self._set(did, state="done", received=ready.size, sha256=digest, error=None)
        return _Outcome.DONE, digest


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()
