"""Prueba: A (cliente) -> B (vecino) -> C (tiene el archivo). Búsqueda a 2 saltos + descarga + reanudación."""
import asyncio, os, tempfile
from index import Index
from node import Node


async def main():
    d = tempfile.mkdtemp()
    fp = os.path.join(d, "informe_final.bin")
    open(fp, "wb").write(os.urandom(1_000_000))
    a, b, c = (Index(os.path.join(d, f"{n}.db")) for n in "abc")
    c.add("informe_final.bin", 1_000_000, "h1", "local", fp)
    A, B, C = Node(9001, a), Node(9002, b), Node(9003, c)
    for n in (A, B, C):
        await n.start()
    A.peers.add(("127.0.0.1", 9002)); B.peers.add(("127.0.0.1", 9003))
    res = await A.search("informe final")
    print("resultados:", res)
    r = res[0]
    # simular descarga parcial previa para probar reanudación
    dest = os.path.join(d, "out.bin")
    open(dest + ".part", "wb").write(open(fp, "rb").read(300_000))
    await A.download(r["host"], r["port"], r["hash"], dest)
    print("OK idéntico:", open(dest, "rb").read() == open(fp, "rb").read())


asyncio.run(main())
