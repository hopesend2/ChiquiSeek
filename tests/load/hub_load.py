"""Prueba de carga del hub (PLAN.md 7.3): N clientes simulados que buscan y responden.

No forma parte del CI. Uso:  python tests/load/hub_load.py [-n 500] [--spread 20] [--real-argon2]

Cada cliente se registra, escucha `search_in` y contesta con 1 resultado; además lanza UNA búsqueda en un
instante aleatorio dentro de `--spread` segundos. Latencia = desde que se envía la búsqueda hasta el último `results_in`
recibido (primero y último); sin ningún resultado cuenta como incompleta. `--match` = fracción que responde.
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


async def client(match: float, i: int, url: str, n: int, spread: float, lat: list[float], first: list[float],
                 incomplete: list[int], ready: asyncio.Event, start_all: asyncio.Event, max_size: int) -> None:
    name = f"carga{i:04d}"
    async with connect(url, max_size=max_size, ping_interval=None) as ws:
        await ws.send(json.dumps(P.Login(name, "secreto1", P.PROTOCOL_VERSION, 4000 + i, True).to_dict()))
        while json.loads(await ws.recv())["t"] != "login_ok":
            pass
        ready_count[0] += 1
        if ready_count[0] == n:
            ready.set()
        await start_all.wait()
        my_tok = f"{i:016x}"
        t0 = 0.0
        got = 0
        last = [0.0]

        async def reader() -> None:
            nonlocal got
            async for raw in ws:
                m = json.loads(raw)
                if m["t"] == "search_in" and random.random() < match:
                    await ws.send(json.dumps(P.Results(m["tok"], m["from"], [
                        {"id": i, "path": f"{name}/Audio/tema {i}.mp3", "size": 1000, "kind": "audio", "dur": 60, "key": f"tg-d{i}"}
                    ], 2, 0).to_dict()))
                elif m["t"] == "results_in" and m["tok"] == my_tok:
                    if got == 0:
                        first.append(time.perf_counter() - t0)
                    got += 1
                    last[0] = time.perf_counter()

        async def watch() -> None:
            await reader()
            print(name, 'cerrado', ws.close_code, ws.close_reason)

        task = asyncio.create_task(watch())
        await asyncio.sleep(random.uniform(0, spread))
        t0 = time.perf_counter()
        await ws.send(json.dumps(P.Search(my_tok, "tema").to_dict()))
        await asyncio.sleep(spread + 10)  # fin de todas las búsquedas
        if got:
            lat.append(last[0] - t0)
        else:
            incomplete.append(got)
        task.cancel()


ready_count = [0]


async def main(n: int, spread: float, real_argon2: bool, match: float) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        hub = await start_hub(Path(tmp), argon2_fast=not real_argon2, ping_interval=300, idle_timeout=600)
        url = f"ws://127.0.0.1:{hub.port}"
        lat: list[float] = []
        first: list[float] = []
        incomplete: list[int] = []
        ready, start_all = asyncio.Event(), asyncio.Event()
        t = time.perf_counter()
        tasks = [asyncio.create_task(client(match, i, url, n, spread, lat, first, incomplete, ready, start_all,
                                            hub.cfg.max_message)) for i in range(n)]
        await asyncio.wait_for(ready.wait(), 300)
        print(f"{n} clientes conectados en {time.perf_counter() - t:.1f} s")
        start_all.set()
        for r in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(r, BaseException):
                print("error de cliente:", repr(r))
        await hub.stop()

    def pct(xs: list[float], p: float) -> float:
        return sorted(xs)[min(len(xs) - 1, int(len(xs) * p))] if xs else float("nan")

    print(f"búsquedas completas: {len(lat)}/{n}, incompletas: {len(incomplete)}")
    for label, xs in (("primer resultado", first), ("todos los resultados", lat)):
        if xs:
            print(f"{label}: media {statistics.mean(xs):.2f} s · p50 {pct(xs, .5):.2f} · p95 {pct(xs, .95):.2f} "
                  f"· máx {max(xs):.2f}")
    if lat and pct(lat, .95) > 2:
        print("AVISO: el p95 de la búsqueda completa supera 2 s (PLAN.md 7.3: documentarlo)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=500)
    ap.add_argument("--spread", type=float, default=20.0, help="segundos en los que se reparten las búsquedas")
    ap.add_argument("--match", type=float, default=0.1, help="fracción de clientes que tienen resultados")
    ap.add_argument("--real-argon2", action="store_true", help="coste real de argon2 en el registro")
    a = ap.parse_args()
    asyncio.run(main(a.n, a.spread, a.real_argon2, a.match))
