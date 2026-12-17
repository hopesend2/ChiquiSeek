"""Prueba de carga del chat del hub (PLAN.md Fase 9, «pendiente de probar a escala»).

No forma parte del CI. Uso:  python tests/load/chat_load.py [-n 1000] [--say 40] [--rooms 1]

N clientes entran a la vez en la(s) sala(s) (el caso peor: tormenta de `join` + presencia), luego `--say` de ellos
escriben un mensaje cada uno repartidos en unos segundos, y al final todos se desconectan (tormenta de `leave`).
Mide cuánto tarda cada fase, la latencia de entrega de los mensajes a TODOS los miembros y el retraso del bucle de
eventos (cuánto se «congela» el hub). Hub y clientes comparten proceso y bucle, así que las cifras son pesimistas.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hubutil import start_hub  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402

from tgshare.common import protocol as P  # noqa: E402


class Stats:
    def __init__(self) -> None:
        self.joined = 0
        self.presence = 0
        self.delivery: list[float] = []
        self.deliveries = 0
        self.errors: dict[str, int] = {}
        self.lag: list[float] = []


async def loop_lag(stats: Stats, stop: asyncio.Event) -> None:
    while not stop.is_set():
        t = time.perf_counter()
        await asyncio.sleep(0.05)
        stats.lag.append(time.perf_counter() - t - 0.05)


async def client(i: int, url: str, rooms: list[str], st: Stats, ready: asyncio.Event, go: asyncio.Event,
                 speak: asyncio.Event, bye: asyncio.Event, say_me: bool, max_size: int, n: int) -> None:
    name = f"chat{i:04d}"
    async with connect(url, max_size=max_size, ping_interval=None) as ws:
        await ws.send(json.dumps(P.Login(name, "secreto1", P.PROTOCOL_VERSION, 0, True).to_dict()))
        while json.loads(await ws.recv())["t"] != "login_ok":
            pass
        st.joined += 1
        if st.joined == n:
            ready.set()
        mine = rooms[i % len(rooms)]
        joined = asyncio.Event()

        async def reader() -> None:
            async for raw in ws:
                if '"room_presence"' in raw:
                    st.presence += 1
                elif '"room_users"' in raw:
                    joined.set()
                elif '"room_in"' in raw:
                    m = json.loads(raw)
                    st.delivery.append(time.perf_counter() - float(m["text"]))
                    st.deliveries += 1
                elif '"error"' in raw:
                    r = json.loads(raw)["reason"]
                    st.errors[r] = st.errors.get(r, 0) + 1

        task = asyncio.create_task(reader())
        await go.wait()
        await ws.send(json.dumps(P.Join(mine).to_dict()))
        try:
            await asyncio.wait_for(joined.wait(), 120)
        except TimeoutError:
            st.errors["join_timeout"] = st.errors.get("join_timeout", 0) + 1
        await speak.wait()
        if say_me:
            await asyncio.sleep(random.uniform(0, 8))
            await ws.send(json.dumps(P.Say(mine, repr(time.perf_counter())).to_dict()))
        await bye.wait()
        task.cancel()


async def main(a: argparse.Namespace) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        hub = await start_hub(Path(tmp), argon2_fast=True, ping_interval=300, idle_timeout=600, login_timeout=60)
        url = f"ws://127.0.0.1:{hub.port}"
        st = Stats()
        stop = asyncio.Event()
        lagt = asyncio.create_task(loop_lag(st, stop))
        ready, go, speak, bye = (asyncio.Event() for _ in range(4))
        rooms = [f"sala{r}" for r in range(a.rooms)]
        speakers = set(random.sample(range(a.n), min(a.say, a.n)))
        t = time.perf_counter()
        tasks = []
        for i in range(a.n):  # las conexiones se abren por tandas: el cuello es el login, no lo que se mide
            tasks.append(asyncio.create_task(client(i, url, rooms, st, ready, go, speak, bye, i in speakers,
                                                    hub.cfg.max_message, a.n)))
            if i % 50 == 49:
                await asyncio.sleep(0.2)
        await asyncio.wait_for(ready.wait(), 600)
        print(f"{a.n} clientes conectados en {time.perf_counter() - t:.1f} s")

        st.lag.clear()
        t = time.perf_counter()
        go.set()  # tormenta de entradas
        want_presence = sum(len([i for i in range(a.n) if i % a.rooms == r]) for r in range(a.rooms))
        for _ in range(1200):
            await asyncio.sleep(0.1)
            if len(hub.rooms) == a.rooms and sum(len(e[1]) for e in hub.rooms.values()) >= want_presence:
                break
        dt_join = time.perf_counter() - t
        per_room = max(len(e[1]) for e in hub.rooms.values()) if hub.rooms else 0
        print(f"entrada: {sum(len(e[1]) for e in hub.rooms.values())} usuarios en {len(hub.rooms)} sala(s) "
              f"(mayor: {per_room}) en {dt_join:.1f} s · retraso del bucle: máx {max(st.lag) * 1000:.0f} ms, "
              f"p95 {sorted(st.lag)[int(len(st.lag) * .95)] * 1000:.0f} ms")
        await asyncio.sleep(3)  # que termine de repartirse la presencia
        print(f"  presencias entregadas: {st.presence}")

        st.lag.clear()
        speak.set()
        await asyncio.sleep(8 + 6)
        expected = sum(1 for s in speakers for _ in [0]) and sum(
            len([i for i in range(a.n) if i % a.rooms == s % a.rooms]) for s in speakers)
        d = st.delivery
        if d:
            q = sorted(d)
            print(f"mensajes: {len(speakers)} enviados, {st.deliveries}/{expected} entregas · latencia mediana "
                  f"{statistics.median(d) * 1000:.0f} ms, p95 {q[int(len(q) * .95)] * 1000:.0f} ms, "
                  f"máx {q[-1] * 1000:.0f} ms · bucle: máx {max(st.lag) * 1000:.0f} ms")
        else:
            print("AVISO: no se entregó ningún mensaje")

        st.lag.clear()
        t = time.perf_counter()
        bye.set()
        for r in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(r, BaseException):
                st.errors[type(r).__name__] = st.errors.get(type(r).__name__, 0) + 1
        for _ in range(600):
            if not hub.rooms:
                break
            await asyncio.sleep(0.1)
        print(f"salida: salas restantes {len(hub.rooms)} tras {time.perf_counter() - t:.1f} s · retraso del bucle: "
              f"máx {max(st.lag, default=0) * 1000:.0f} ms")
        stop.set()
        await lagt
        if st.errors:
            print("errores:", st.errors)
        await hub.stop()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=1000)
    ap.add_argument("--say", type=int, default=40, help="cuántos clientes escriben un mensaje")
    ap.add_argument("--rooms", type=int, default=1)
    asyncio.run(main(ap.parse_args()))
