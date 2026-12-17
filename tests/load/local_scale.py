"""Prueba de escala de las carpetas locales compartidas (PLAN.md Fase 9, «pendiente de probar a escala»).

No forma parte del CI. Uso:  python tests/load/local_scale.py [-n 50000] [--dirs 500] [--keep]

Crea N archivos de 1 byte en un árbol de carpetas y mide: escaneo, indexado (primera vez, sin cambios y con
cambios), búsqueda FTS, construcción del árbol, listado para «Explorar» (empaquetado/desempaquetado) y exportación.
También da el pico de memoria del proceso. Los archivos se crean en un directorio temporal (usa --tmp para elegir).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import random
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tgshare.client.db import Database  # noqa: E402
from tgshare.client.events import EventBus  # noqa: E402
from tgshare.client.gui.models import tree_rows  # noqa: E402
from tgshare.client.net.hub_client import pack_listing_parts, unpack_listing  # noqa: E402
from tgshare.client.shares.export import export_items  # noqa: E402
from tgshare.client.shares.local_indexer import LocalIndexer, scan_folder  # noqa: E402
from tgshare.client.shares.tree import ShareTree  # noqa: E402

WORDS = ["love", "night", "road", "fire", "blue", "story", "dream", "river", "shadow", "light", "wolf", "ocean",
         "city", "heart", "gold", "storm", "silver", "moon", "echo", "wild"]
EXTS = ["mp3", "flac", "mp4", "pdf", "jpg", "txt"]


def peak_mb() -> float:
    try:
        import resource  # Linux / macOS

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except ImportError:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        return pmc.PeakWorkingSetSize / 1024 / 1024


def make_tree(root: Path, n: int, dirs: int, rnd: random.Random) -> None:
    folders = []
    for i in range(dirs):
        depth = rnd.choice([1, 2, 3])
        parts = [f"{rnd.choice(WORDS)} {rnd.choice(WORDS)} {i}"] + [rnd.choice(WORDS) for _ in range(depth - 1)]
        d = root.joinpath(*parts)
        d.mkdir(parents=True, exist_ok=True)
        folders.append(d)
    for i in range(n):
        name = f"{rnd.choice(WORDS)} {rnd.choice(WORDS)} {i:06d}.{rnd.choice(EXTS)}"
        (folders[i % dirs] / name).write_bytes(b"x")


class Timer:
    def __init__(self) -> None:
        self.rows: list[tuple[str, float, str]] = []

    def __call__(self, label: str, note: str = ""):
        timer = self

        class Ctx:
            def __enter__(self):
                self.t = time.perf_counter()

            def __exit__(self, *exc):
                dt = time.perf_counter() - self.t
                timer.rows.append((label, dt, note))
                print(f"{label:<46}{dt:8.2f} s  {note}", flush=True)

        return Ctx()


async def main(args: argparse.Namespace) -> int:
    rnd = random.Random(7)
    work = Path(tempfile.mkdtemp(prefix="tgshare-scale-", dir=args.tmp))
    t = Timer()
    try:
        root = work / "musica"
        t0 = time.perf_counter()
        make_tree(root, args.n, args.dirs, rnd)
        print(f"creados {args.n} archivos en {args.dirs} carpetas ({time.perf_counter() - t0:.1f} s, no cuenta)\n")

        with t("escaneo del disco (scan_folder)"):
            found = await asyncio.to_thread(scan_folder, root)
        assert len(found) == args.n, len(found)

        db = await Database.open(work / "t.db")
        bus = EventBus()
        loc = LocalIndexer(db, bus)
        cid = await loc.add_folder(root, alias="Disco")
        await db.set_shared(cid, True, alias="Disco", types=["document", "audio", "video", "photo"])
        with t("1.er indexado (escaneo + BD + FTS)"):
            res = await loc.index_folder(cid)
        assert res[0] == args.n, res
        with t("reindexado SIN cambios"):
            assert await loc.index_folder(cid) == (0, 0, 0)

        k = max(1, args.n // 100)
        for f in rnd.sample(found, k):  # 1 % modificado, 1 % borrado, 1 % nuevo
            Path(f.path).write_bytes(b"xx")
        for f in rnd.sample(found, k):
            Path(f.path).unlink(missing_ok=True)
        extra = root / "nuevos"
        extra.mkdir()
        for i in range(k):
            (extra / f"nuevo {i}.mp3").write_bytes(b"x")
        with t(f"reindexado con cambios (~{k} nuevos/mod/borrados)"):
            added, changed, removed = await loc.index_folder(cid)
        print(f"{'':<46}          nuevos={added} modificados={changed} borrados={removed}")

        qs = ["love", "night road", "shadow light", "wolf", "zzzz", "silver moon 0042", "blue*"]
        lat = []
        for q in qs * 10:
            t1 = time.perf_counter()
            rows = await db.search_files(q, 100)
            lat.append(time.perf_counter() - t1)
        print(f"{'búsqueda FTS (70 consultas, límite 100)':<46}{statistics.median(lat) * 1000:8.1f} ms mediana, "
              f"p95 {sorted(lat)[int(len(lat) * .95)] * 1000:.1f} ms, máx {max(lat) * 1000:.1f} ms "
              f"(última: {len(rows)} filas)")

        tree = ShareTree(db, bus)
        with t("cargar items visibles + rutas únicas"):
            items = await tree.items()
        with t("construir el árbol"):
            node = await tree.tree()
        with t("totales"):
            tot = await tree.totals()
        print(f"{'':<46}          {tot.files} archivos, {tot.folders} carpetas")
        with t("filas de la raíz de «Compartidos»"):
            top = tree_rows(node)
        biggest = max((c for c, _ in top if c.is_dir), key=lambda c: len(c.children))
        with t("filas de la carpeta más grande"):
            sub = tree_rows(biggest)
        print(f"{'':<46}          raíz={len(top)} filas, subcarpeta mayor={len(sub)} filas")

        with t("empaquetar listado (Explorar, enviar)"):
            parts, _sent = await asyncio.to_thread(pack_listing_parts, items)
        print(f"{'':<46}          {len(parts)} parte(s), {sum(len(x) for x in parts) / 1024:.0f} KiB base64 en total "
              f"(límite 4096 KiB por parte)")
        with t("desempaquetar y validar (Explorar - recibir)"):
            back = [it for x in parts for it in await asyncio.to_thread(unpack_listing, x)]
        print(f"{'':<46}          {len(back)} de {len(items)} items recibidos")

        with t("exportar CSV"):
            await export_items(items, work / "lista.csv")
        with t("exportar JSON"):
            await export_items(items, work / "lista.json")

        size = sum(p.stat().st_size for p in work.glob("t.db*")) / 1024 / 1024
        print(f"\nBD: {size:.1f} MiB · pico de memoria del proceso: {peak_mb():.0f} MiB")
        lost = len(items) - len(back)
        if lost:
            print(f"AVISO: el listado de «Explorar» pierde {lost} archivos por el tope de 4 MB")
        await db.close()
        return 1 if lost else 0
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
        else:
            print("conservado en", work)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=50_000)
    ap.add_argument("--dirs", type=int, default=500)
    ap.add_argument("--tmp", default=None, help="directorio padre de los archivos de prueba")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    if a.tmp:
        os.makedirs(a.tmp, exist_ok=True)
    raise SystemExit(asyncio.run(main(a)))
