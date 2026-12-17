# tgshare — Plan de implementación

Red P2P estilo Soulseek para compartir archivos que provienen de grupos de Telegram.
Cada usuario indexa los documentos de sus grupos, otros peers los buscan por la red
y los descargan **de peer a peer**. Telegram solo se usa como origen bajo demanda.

> **Para el agente que continúe:** lee este archivo entero antes de tocar código.
> Trabaja fase por fase, en orden. Cada tarea tiene criterio de aceptación: no la des por
> terminada hasta cumplirlo y ejecutar `python test_local.py` (y los tests nuevos) sin errores.
> Al terminar una tarea, márcala `[x]` aquí y añade una línea en el *Registro de cambios* del final.

---

## 1. Estado actual (prototipo funcional, verificado)

| Archivo | Qué hace |
|---|---|
| `index.py` | `Index`: SQLite con tabla `files(name, size, hash UNIQUE, source, ref)`. `add`, `search` (LIKE por palabras), `get(hash)`. |
| `node.py` | `Node`: servidor asyncio TCP. Mensajes JSON con prefijo big-endian de 4 bytes. Tipos: `search` (inundación con TTL y dedupe por `id`), `get` (stream con `offset`), `peers`. Cliente: `search(q, ttl)`, `download(host, port, hash, dest)` con reanudación vía `.part`. |
| `tg.py` | `TG` (Telethon): `index_chat(chat, index)` indexa solo metadatos (`hash = "tg-<document.id>"`, `ref = "chat_id:msg_id"`); `fetch(source, ref)` descarga a `tg_cache/` bajo demanda. Se inyecta en `Node(fetcher=tg.fetch)`. **No probado** (requiere credenciales). |
| `test_local.py` | 3 nodos A→B→C en localhost; búsqueda a 2 saltos y descarga con reanudación desde 300 KB. **Pasa.** |

Ejecutar: `python test_local.py` (Python 3.10+, sin dependencias). Para Telegram: `pip install telethon`
y credenciales `api_id`/`api_hash` de <https://my.telegram.org>.

### Protocolo actual (v0)

```
trama   := uint32_be longitud || JSON utf-8
search  -> {"t":"search","id":hex,"q":str,"ttl":int}   <- {"results":[{name,size,hash,source,host,port}]}
get     -> {"t":"get","hash":str,"offset":int}         <- {"size":int,"name":str} + bytes crudos desde offset
           (error: {"error":"nf"})
peers   -> {"t":"peers"}                               <- {"peers":[[host,port],...]}
```
Una conexión por petición (se cierra al terminar).

---

## 2. Problemas conocidos del prototipo (arreglar en Fase 1)

1. `Node.start` escucha solo en `127.0.0.1` y los resultados anuncian `host="127.0.0.1"` fijo → no funciona entre máquinas.
2. `self.seen` crece sin límite → fuga de memoria.
3. La búsqueda recursiva espera a **todos** los vecinos sin timeout → un peer colgado bloquea la búsqueda entera.
4. No hay verificación de integridad al descargar (el hash `tg-<id>` no es un hash de contenido).
5. Si `source == "tg"` y `fetcher is None` → excepción no controlada.
6. `peers` solo se rellena a mano; no hay descubrimiento ni persistencia.
7. Sin límites: ni tamaño máximo de trama (un peer puede mandar `len=4GB`), ni rate limit, ni nº máximo de subidas simultáneas.
8. Resultados duplicados si el mismo archivo llega por varios caminos.
9. Consola de Windows: los acentos salen mal en `print` (usar `PYTHONIOENCODING=utf-8` o evitar acentos en logs).

---

## 3. Arquitectura objetivo

```
tgshare/
  tgshare/
    protocol.py     # framing, tipos de mensaje (dataclasses), validación, MAX_FRAME
    index.py        # SQLite + FTS5
    node.py         # servidor, búsqueda, transferencias
    peers.py        # tabla de peers, bootstrap, gossip, persistencia
    transfers.py    # colas, límites, reanudación, verificación
    tg.py           # indexador y fetcher de Telegram
    config.py       # TOML: puerto, carpetas, grupos, límites
    cli.py          # interfaz de línea de comandos (fase 3)
    api.py          # API HTTP local para una UI web (fase 4)
  tests/
  PLAN.md
  pyproject.toml
```

Principios: todo asíncrono (asyncio), SQLite como única persistencia, sin servidor central obligatorio
(nodos bootstrap opcionales), metadatos indexados y contenido descargado solo cuando alguien lo pide.

---

## 4. Fases

### Fase 1 — Robustez del núcleo
- [ ] **1.1 Paquete + pytest.** Mover a `tgshare/` como paquete, crear `pyproject.toml` (Python ≥3.10, deps opcionales `telethon`), convertir `test_local.py` en `tests/test_network.py` con `pytest-asyncio`. *Acepta:* `pytest` pasa.
- [ ] **1.2 `protocol.py`.** Sacar `send/recv` de `node.py`; `MAX_FRAME = 1 MiB` (rechazar y cerrar si se supera); validar que `t` existe y los campos tienen el tipo correcto. *Acepta:* test que envía trama de 10 MiB y el servidor cierra sin caerse.
- [ ] **1.3 Red real.** `Node(host="0.0.0.0", port, public_host=None)`. En resultados usar `public_host` si está, si no la IP local de la conexión (`writer.get_extra_info("sockname")`). *Acepta:* test con `public_host` configurado lo refleja en resultados.
- [ ] **1.4 Timeouts.** `asyncio.wait_for` en `_ask` (5 s conexión, 10 s respuesta). Búsqueda devuelve lo que haya llegado. *Acepta:* test con un peer que acepta y nunca responde; la búsqueda termina en <12 s con los resultados de los demás.
- [ ] **1.5 `seen` acotado.** `OrderedDict` con TTL de 60 s o máx. 10 000 entradas. *Acepta:* test unitario.
- [ ] **1.6 Dedupe de resultados** por `(hash, host, port)`. Límite de 200 resultados por respuesta.
- [ ] **1.7 Errores de `get`.** Sin fetcher → `{"error":"unavailable"}`. Fallo de Telegram → `{"error":"fetch_failed"}`. Nunca excepción sin capturar en `handle`; loguear con `logging`.

### Fase 2 — Contenido, integridad y peers
- [ ] **2.1 Hash de contenido.** Mantener `hash` (id de búsqueda) y añadir columna `sha256` (NULL hasta conocerse). Para `local`: calcular al indexar en un hilo (`asyncio.to_thread`). Para `tg`: calcular tras el primer `fetch` y guardar. En la cabecera de `get` enviar `sha256` si se conoce; el cliente verifica al terminar y borra el `.part` si no coincide. *Acepta:* test que corrompe un byte en el servidor → el cliente lanza `IntegrityError`.
- [ ] **2.2 FTS5.** Tabla virtual `files_fts(name)` sincronizada con triggers; `search` usa `MATCH` con tokens con prefijo (`palabra*`). Normalizar acentos y mayúsculas (`unicodedata`). *Acepta:* "cancion" encuentra "Canción_01.mp3".
- [ ] **2.3 `peers.py`.** Tabla SQLite `peers(host, port, last_seen, fails)`. Bootstrap desde config. Cada 5 min pedir `peers` a 3 vecinos aleatorios y añadir los nuevos (máx. 50 activos). Descartar tras 5 fallos seguidos. Mensaje nuevo `hello {port}` al conectar para que el otro lado aprenda nuestro puerto de escucha. *Acepta:* test con 5 nodos encadenados que acaban conociéndose sin configuración manual completa.
- [ ] **2.4 Compartir carpeta local.** `index_folder(path)` recursivo e incremental (comparar `mtime`+`size` con lo guardado; borrar entradas de archivos que ya no existen).

### Fase 3 — Transferencias y CLI
- [ ] **3.1 `transfers.py`.** Cola de subidas con `asyncio.Semaphore(max_uploads)` (defecto 3). Peers en espera reciben `{"queued": posición}` y reintentan. Límite de ancho de banda con token bucket (KB/s configurable). Descargas: cola persistente en SQLite (`downloads(hash, host, port, dest, state)`) que se reanuda al arrancar.
- [ ] **3.2 Multi-fuente (opcional).** Si varios peers tienen el mismo `sha256`, al fallar uno pasar al siguiente reanudando desde el `offset`.
- [ ] **3.3 `config.py`.** TOML (`tomllib`): `port`, `public_host`, `bootstrap`, `share_folders`, `telegram.{api_id, api_hash, chats}`, `limits.{max_uploads, up_kbps, down_kbps}`. Las credenciales nunca en el código ni en logs.
- [ ] **3.4 `cli.py`** con `argparse`: `run`, `index-tg <chat>`, `index-folder <path>`, `search <q>`, `get <n>` (número del último resultado), `status`. Entrada: `python -m tgshare`.

### Fase 4 — Telegram en serio y UI
- [ ] **4.1 Telegram.** Manejar `FloodWaitError` (esperar `e.seconds`). Indexado incremental: guardar el último `msg_id` por chat y usar `min_id`. Escuchar `events.NewMessage` para indexar en vivo. Limpieza de `tg_cache/` por LRU con tamaño máximo configurable. Probar con una cuenta real en un grupo de prueba propio.
- [ ] **4.2 `api.py`.** API HTTP local (aiohttp o FastAPI) solo en `127.0.0.1`: `/search`, `/downloads`, `/shares`, `/peers`. Servir una UI web mínima (HTML+JS estático).
- [ ] **4.3 Empaquetado.** `pyinstaller` para Windows; documentar en README.

### Fase 5 — Más allá (no empezar sin pedirlo)
- NAT traversal (UPnP con `miniupnpc`, o conexión inversa vía un peer con IP pública, como el `ConnectToPeer` de Soulseek).
- Cifrado de transporte (TLS con certificados autofirmados + identidad por clave pública).
- Sustituir la inundación por DHT (Kademlia) si la red crece por encima de cientos de nodos.

---

## 5. Convenciones
- Python 3.10+, `asyncio`, tipado con anotaciones, `logging` (no `print`) salvo en la CLI.
- Ninguna operación de disco o hash bloqueante en el event loop: usar `asyncio.to_thread`.
- Cada cambio de protocolo se documenta en la sección *Protocolo* y sube la versión (`v0` → `v1`…); añadir `"v"` al mensaje `hello`.
- Tests en `tests/`, puertos libres con `port=0` y leyendo `server.sockets[0].getsockname()`.

## 6. Referencias
- Protocolo Soulseek (inspiración para búsqueda distribuida, colas y conexiones indirectas): <https://nicotine-plus.org/doc/SLSKPROTOCOL.html>
- Flujos de conexión: <https://aioslsk.readthedocs.io/en/stable/SOULSEEK.html>
- Telethon: <https://docs.telethon.dev/>

## 7. Aviso
Lo que se comparte procede de grupos de Telegram: los usuarios son responsables de tener derecho a redistribuir esos archivos.
Respetar los términos de Telegram (no hacer scraping masivo, respetar `FloodWait`).

---

## Registro de cambios
- 2026-12-17 — Prototipo v0: índice SQLite, nodo P2P con búsqueda por inundación y descarga reanudable, indexador Telethon (sin probar). `test_local.py` pasa.
