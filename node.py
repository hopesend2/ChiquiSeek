"""Nodo P2P: mensajes JSON con prefijo de longitud (4 bytes). Búsqueda por inundación con TTL."""
import asyncio, json, struct, uuid, os
from index import Index

CHUNK = 256 * 1024


async def send(w, obj):
    b = json.dumps(obj).encode()
    w.write(struct.pack(">I", len(b)) + b)
    await w.drain()


async def recv(r):
    n = struct.unpack(">I", await r.readexactly(4))[0]
    return json.loads(await r.readexactly(n))


class Node:
    def __init__(self, port, index: Index, fetcher=None):
        self.port, self.index = port, index
        self.peers = set()          # (host, port) conocidos
        self.seen = set()           # ids de búsqueda ya vistos
        self.fetcher = fetcher      # async (source, ref) -> ruta local (p.ej. descarga de Telegram)

    async def start(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", self.port)

    # ---------- lado servidor ----------
    async def handle(self, r, w):
        try:
            m = await recv(r)
            t = m["t"]
            if t == "search":
                await self.on_search(m, w)
            elif t == "get":
                await self.on_get(m, w)
            elif t == "peers":
                await send(w, {"peers": list(self.peers)})
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()

    async def on_search(self, m, w):
        sid = m["id"]
        if sid in self.seen:
            return await send(w, {"results": []})
        self.seen.add(sid)
        res = [dict(name=n, size=s, hash=h, source=src, host="127.0.0.1", port=self.port)
               for n, s, h, src in self.index.search(m["q"])]
        if m["ttl"] > 1:  # reenviar a vecinos
            sub = await asyncio.gather(*(self._ask(p, {**m, "ttl": m["ttl"] - 1}) for p in self.peers),
                                       return_exceptions=True)
            for s in sub:
                if isinstance(s, dict):
                    res += s.get("results", [])
        await send(w, {"results": res})

    async def on_get(self, m, w):
        row = self.index.get(m["hash"])
        if not row:
            return await send(w, {"error": "nf"})
        name, size, source, ref = row
        path = ref if source == "local" else await self.fetcher(source, ref)
        await send(w, {"size": size, "name": name})
        with open(path, "rb") as f:
            f.seek(m.get("offset", 0))
            while chunk := f.read(CHUNK):
                w.write(chunk)
                await w.drain()

    # ---------- lado cliente ----------
    async def _ask(self, peer, msg):
        r, w = await asyncio.open_connection(*peer)
        await send(w, msg)
        out = await recv(r)
        w.close()
        return out

    async def search(self, q, ttl=3):
        sid = uuid.uuid4().hex
        self.seen.add(sid)
        out = []
        for s in await asyncio.gather(*(self._ask(p, {"t": "search", "id": sid, "q": q, "ttl": ttl})
                                        for p in self.peers), return_exceptions=True):
            if isinstance(s, dict):
                out += s["results"]
        return out

    async def download(self, host, port, h, dest):
        part = dest + ".part"
        off = os.path.getsize(part) if os.path.exists(part) else 0  # reanudación
        r, w = await asyncio.open_connection(host, port)
        await send(w, {"t": "get", "hash": h, "offset": off})
        meta = await recv(r)
        if "error" in meta:
            raise FileNotFoundError(h)
        with open(part, "ab") as f:
            remaining = meta["size"] - off
            while remaining > 0:
                data = await r.read(min(CHUNK, remaining))
                if not data:
                    raise ConnectionError("cortado; reintenta para reanudar")
                f.write(data)
                remaining -= len(data)
        w.close()
        os.replace(part, dest)
        return dest
