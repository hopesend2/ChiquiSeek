# tgshare — Plan de implementación (v1)

> **Nota (2026-12-18):** el hub propio de ChiquiSeek (red «tgshare», `tgshare/hub`, relé, cifrado entre peers,
> huellas de identidad, descargas multi-fuente) se ha **eliminado**. La aplicación funciona solo sobre Soulseek.
> Las secciones de este documento que hablan del hub son históricas.


Aplicación de escritorio estilo **SoulseekQT** cuyo contenido compartido sale de **grupos y canales de Telegram**.
El usuario inicia sesión con su Telegram, marca qué chats quiere compartir, la app genera en su PC una
**lista de archivos compartidos** (virtual: carpetas = chats) y otros usuarios de tgshare pueden **buscar,
explorar y descargar** esos archivos igual que en Soulseek.

> ## 0. Instrucciones para el agente que implemente (Sonnet)
> 1. Lee este archivo **entero** antes de escribir código. Las decisiones de la sección 2 están cerradas:
>    no las cambies sin preguntar al usuario.
> 2. Trabaja **una fase por sesión**, en orden. No empieces una fase sin que la anterior cumpla sus criterios de aceptación.
> 3. Cada tarea tiene un **Acepta:**. No marques `[x]` hasta cumplirlo y hasta que `pytest` pase entero.
> 4. Al terminar una tarea: márcala `[x]` y añade una línea al *Registro de cambios* (al final).
> 5. El protocolo (sección 6) tiene una única fuente de verdad: `tgshare/common/protocol.py`. Si cambias un
>    mensaje, actualiza a la vez el código y la sección 6, y sube `PROTOCOL_VERSION`.
> 6. El núcleo **no importa ningún toolkit gráfico (GTK)**. La UI solo llama al núcleo y escucha sus eventos.
> 7. Telegram siempre detrás de la interfaz `TelegramSource` (sección 7.1). Los tests usan `FakeTelegramSource`:
>    ningún test necesita una cuenta real salvo los marcados `@pytest.mark.telegram` (se saltan por defecto).
> 8. Si algo de este plan resulta ser falso al implementarlo (una API de Telethon que no existe, etc.), corrige
>    el plan en la sección afectada y anótalo en el registro: no lo rodees en silencio.

---

## 1. Qué hace la app (experiencia de usuario)

1. **Primer arranque (asistente):**
   - Pide `api_id` y `api_hash` de Telegram (enlace a <https://my.telegram.org> → *API development tools*).
   - Login de Telegram: teléfono → código → contraseña 2FA si la tiene.
   - Cuenta de la red tgshare: nombre de usuario + contraseña (se registra en el hub la primera vez).
     **Este nombre no tiene relación con Telegram**: nunca se expone teléfono, @usuario ni id de Telegram.
2. **Elegir qué compartir:** diálogo con todos los grupos/canales del usuario (checkbox, nombre, tipo,
   alias de carpeta, tipos de archivo: Documentos / Audio / Vídeo / Fotos). Los chats con contenido protegido
   (`noforwards`) aparecen deshabilitados.
3. **Indexado:** la app recorre los mensajes de esos chats y guarda **solo metadatos** (nombre, tamaño, tipo,
   duración…). No se descarga nada. Barra de progreso por chat. Después escucha mensajes nuevos en vivo.
4. **Pestaña "Compartidos":** árbol como el de SoulseekQT:
   ```
   📁 Música Indie (alias del chat)
      📁 Audio
         🎵 Artista - Tema.mp3      8,2 MB   3:41
      📁 Documentos
         📄 partitura.pdf           1,1 MB
   📁 Libros SciFi
      ...
   ```
   Con contador total (archivos / carpetas / tamaño) y botón "Exportar lista" (CSV/JSON).
5. **Buscar:** escribe "artista tema -live" → resultados de todos los usuarios conectados (usuario, ruta,
   tamaño, duración, huecos libres, cola). Doble clic = descargar.
6. **Explorar usuario:** ver el árbol completo de compartidos de otro usuario.
7. **Transferencias:** descargas y subidas con estado, progreso, velocidad, pausar/reintentar/cancelar.
8. **Cuando alguien te descarga algo:** tu app lo baja de Telegram bajo demanda (con caché) y se lo envía
   en streaming. Tú tienes que seguir en el chat y la app tiene que estar abierta.

---

## 2. Decisiones de arquitectura (cerradas)

| # | Decisión | Por qué |
|---|---|---|
| D1 | **Hub central ligero + transferencias P2P + relay de respaldo** (como Soulseek). El hub gestiona login, presencia, reparte búsquedas, transmite listados y hace de intermediario para abrir conexiones. Los archivos van de peer a peer. | El prototipo v0 (inundación sin servidor) no funciona en Internet real: casi todos los PCs domésticos están detrás de NAT/CGNAT y no aceptan conexiones entrantes. Un hub resuelve el descubrimiento y permite conexión inversa y relay. |
| D2 | **Índice virtual.** Indexar = metadatos. El contenido se pide a Telegram solo cuando un peer lo descarga. | Compartir 50.000 archivos sin ocupar disco ni gastar ancho de banda de Telegram. |
| D3 | **Identidad tgshare separada de Telegram.** | Privacidad: nadie de la red debe poder saber quién eres en Telegram. |
| D4 | **Streaming + caché LRU en disco.** El que sube lee de Telegram y va escribiendo al socket a la vez. Si la descarga empieza en el byte 0, además guarda en caché. | El que descarga no espera a que el otro termine de bajarlo entero. Los archivos populares no se vuelven a pedir a Telegram. |
| D5 | **GUI de escritorio con GTK4 + libadwaita (PyGObject), para Linux y Windows.** *(Decisión del usuario, 2026-12-17; sustituye a PySide6 + qasync.)* El núcleo corre en un hilo asyncio y la GUI (hilo principal, bucle de GLib) recibe sus eventos por `GLib.idle_add` (`gui/bridge.py`); sin qasync ni `GLibEventLoopPolicy`. | Interfaz moderna y consistente en ambos sistemas. **Riesgo confirmado en la Fase 6 (en la máquina de desarrollo no hay GTK y no se pudo ejecutar la GUI):** en Windows GTK4/libadwaita no se instalan con `pip`; hay que usar el runtime de MSYS2 o gvsbuild, y empaquetar (8.1) es más laborioso que con Qt. El núcleo no cambia: no importa nada de la GUI. |
| D6 | **Telethon 1.x** (+ `cryptg`). | Cliente MTProto maduro. `cryptg` multiplica la velocidad de descarga (cifrado en C). |
| D7 | **Clave de archivo = `tg-d<document.id>` / `tg-p<photo.id>`.** | El id de documento de Telegram se mantiene al reenviar el archivo → mismo archivo en varios chats o usuarios = misma clave (deduplicación y, más adelante, descarga desde varias fuentes). |
| D8 | **SQLite (aiosqlite) + FTS5** con `tokenize='unicode61 remove_diacritics 2'`. | Búsqueda rápida que ignora acentos y mayúsculas, sin servidor de base de datos. |
| D9 | **Hub en Python con `websockets`** (JSON sobre WSS) y TLS terminado en Caddy. | Mismo lenguaje que el cliente, comparten `protocol.py`. |
| D10 | **Dos redes que conviven** *(decisión del usuario, 2026-12-17)*: la red privada tgshare (hub propio, cifrada, D1) **y la red pública Soulseek** (servidor `server.slsknet.org:2416`, como Nicotine+), vía la librería **aioslsk** (GPL-3.0). Cada una se activa por separado. Lo compartido (carpetas locales **y** los canales/grupos de Telegram elegidos) se publica en las dos. | El usuario quiere que «vaya solo» como Nicotine+ sin montar servidor. Aceptado por el usuario: en Soulseek lo compartido es **público** para cualquiera, las transferencias **no van cifradas** ni hay huellas (Fase 10 solo aplica a la red tgshare), y tgshare pasa a ser **GPL-3.0-or-later**. |

---

## 3. Stack y dependencias

Python **3.12** o superior (desarrollado y probado con 3.14; `requires-python = ">=3.12"`). `pyproject.toml` con estos grupos:

```toml
[project]
name = "tgshare"
requires-python = ">=3.12"
dependencies = [
  "telethon>=1.36,<2",
  "cryptg",
  "aiosqlite>=0.20",
  "websockets>=12",
  "platformdirs>=4",
  "tomli-w>=1",
  "async-upnp-client>=0.38",
]
[project.optional-dependencies]
gui = ["PyGObject>=3.50"]
tray = ["pystray>=0.19", "Pillow>=10"]
hub = ["argon2-cffi>=23"]
dev = ["pytest>=8", "pytest-asyncio>=0.23", "ruff"]

[project.scripts]
tgshare = "tgshare.client.cli:main"
tgshare-gui = "tgshare.client.gui.app:main"
tgshare-hub = "tgshare.hub.main:main"
```

`pytest.ini` / `[tool.pytest.ini_options]`: `asyncio_mode = "auto"`, `markers = ["telegram: necesita cuenta real"]`,
`addopts = "-m 'not telegram'"`.

Datos del usuario en `platformdirs.user_data_dir("tgshare")` (en Windows `%LOCALAPPDATA%\tgshare\`):
`config.toml`, `tgshare.db`, `telegram.session`, `cache/`, `logs/`.

---

## 4. Estructura del proyecto

```
tgshare/
  pyproject.toml
  PLAN.md
  docs/PLAN_v0.md            # plan antiguo (solo referencia)
  tgshare/
    common/
      framing.py             # trama uint32_be + JSON, MAX_FRAME (viene de node.py del prototipo)
      protocol.py            # PROTOCOL_VERSION, tipos de mensaje (dataclasses), validación
      names.py               # saneado de nombres de archivo/carpeta (Windows + anti path traversal)
    client/
      config.py              # carga/guarda config.toml, rutas (platformdirs)
      logs.py                # logging: RotatingFileHandler + consola UTF-8 + filtro de secretos
      events.py              # EventBus: suscripción a eventos del núcleo (sin GUI)
      core.py                # clase App: arranca y conecta todos los servicios
      db.py                  # esquema, migraciones, consultas (aiosqlite)
      search_query.py        # texto del usuario -> consulta FTS5 segura
      telegram/
        source.py            # interfaz TelegramSource + dataclasses TgChat, TgFile
        telethon_source.py   # implementación real con Telethon
        fake_source.py       # implementación falsa para tests
      shares/
        indexer.py           # indexado inicial e incremental
        live_sync.py         # mensajes nuevos / borrados en vivo
        tree.py              # construir el árbol virtual (Compartidos / Explorar)
        export.py            # exportar lista CSV/JSON
      slsk/                  # Fase 11: red Soulseek (aioslsk)
        shares.py            # DbSharesManager: compartidos de Soulseek desde nuestra BD (local + Telegram)
        transfers.py         # TgTransferManager: baja de Telegram a disco antes de subir
        mapping.py           # funciones puras: resultados/listados/estados de aioslsk -> nuestros eventos
        net.py               # SlskNet: arranque, login, búsqueda, explorar, descargas, chat
      net/
        hub_client.py        # conexión WSS al hub, reconexión, despacho de mensajes
        peer_listener.py     # servidor TCP de entrada para peers
        connector.py         # abrir conexión con un peer: directa -> inversa -> relay
        upnp.py              # abrir puerto en el router
      transfers/
        cache.py             # caché LRU en disco
        streamer.py          # leer de caché o de Telegram con offset (alineado)
        uploads.py           # cola de subidas, huecos, límites
        downloads.py         # descargas persistentes, reanudación, verificación
      cli.py                 # comandos para probar sin GUI
      gui/
        app.py               # main(): Adw.Application + puente asyncio + App; --data-dir
        main_window.py       # pestañas
        wizard.py            # primer arranque
        chat_selector.py     # elegir grupos/canales
        shared_tab.py        # árbol de compartidos
        search_tab.py
        browse_tab.py
        transfers_tab.py
        settings_dialog.py
        models.py            # modelos puros (sin GTK): transferencias, búsquedas, árbol, selector de chats
        bridge.py, context.py, widgets.py, tray.py  # puente asyncio↔GTK, errores en español, Gtk.ColumnView, bandeja
    hub/
      config.py              # HubConfig (puertos, relay, tiempos) + carga desde TOML
      main.py                # arranque, puertos, config
      server.py              # sesiones WS, login, despacho
      users.py               # SQLite de usuarios, argon2
      relay.py               # relay TCP de respaldo
      ratelimit.py
  tests/
    conftest.py              # fixtures: hub en proceso, clientes con FakeTelegramSource, puertos libres
    ...
  deploy/
    Dockerfile.hub
    Caddyfile
```

---

## 5. Modelo de datos

### 5.1 Cliente (`tgshare.db`)

```sql
PRAGMA journal_mode=WAL;

CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);          -- schema_version, etc.

CREATE TABLE chats(
  chat_id      INTEGER PRIMARY KEY,      -- id "marcado" de Telethon (utils.get_peer_id), p.ej. -100123...
  title        TEXT NOT NULL,
  kind         TEXT NOT NULL,            -- 'group' | 'supergroup' | 'channel'
  protected    INTEGER NOT NULL DEFAULT 0,  -- noforwards
  shared       INTEGER NOT NULL DEFAULT 0,
  alias        TEXT,                     -- nombre de carpeta visible para otros (NULL = title saneado)
  types        TEXT NOT NULL DEFAULT 'document,audio,video',   -- subconjunto de document,audio,video,photo
  available    INTEGER NOT NULL DEFAULT 1,  -- 0 si el usuario ya no está en el chat
  indexed_at   TEXT
);

CREATE TABLE chat_sync(                  -- un punto de control por chat y tipo
  chat_id      INTEGER NOT NULL,
  kind         TEXT NOT NULL,            -- document|audio|video|photo
  last_msg_id  INTEGER NOT NULL DEFAULT 0,
  done         INTEGER NOT NULL DEFAULT 0,  -- 1 = indexado inicial completo
  PRIMARY KEY(chat_id, kind)
);

CREATE TABLE files(
  id         INTEGER PRIMARY KEY,        -- id local; es lo que ven los peers en resultados
  chat_id    INTEGER NOT NULL,
  msg_id     INTEGER NOT NULL,
  key        TEXT NOT NULL,              -- tg-d<document.id> | tg-p<photo.id>
  kind       TEXT NOT NULL,              -- document|audio|video|photo
  name       TEXT NOT NULL,              -- nombre ya saneado
  size       INTEGER NOT NULL,
  mime       TEXT,
  date       TEXT,                       -- ISO8601 del mensaje
  duration   INTEGER,                    -- segundos (audio/vídeo)
  width      INTEGER, height INTEGER,
  performer  TEXT, title TEXT,           -- audio
  deleted    INTEGER NOT NULL DEFAULT 0,
  UNIQUE(chat_id, msg_id)
);
CREATE INDEX files_key ON files(key);
CREATE INDEX files_chat ON files(chat_id, kind);

CREATE VIRTUAL TABLE files_fts USING fts5(
  name, performer, title, folder,
  content='', tokenize='unicode61 remove_diacritics 2'
);
-- content='' (tabla sin contenido): se inserta a mano con rowid = files.id desde db.py
-- (folder = alias del chat). Al borrar: INSERT INTO files_fts(files_fts, rowid, name, performer, title, folder)
-- VALUES('delete', ...) con los MISMOS valores que se insertaron. Encapsular en db.add_file / db.mark_deleted.

CREATE TABLE downloads(
  id          INTEGER PRIMARY KEY,
  peer        TEXT NOT NULL,             -- usuario tgshare remoto
  remote_id   INTEGER NOT NULL,          -- files.id en el peer
  remote_path TEXT NOT NULL,             -- "Alias/Audio/archivo.mp3" tal como lo envió el peer
  size        INTEGER NOT NULL,
  local_path  TEXT NOT NULL,             -- destino final (saneado)
  received    INTEGER NOT NULL DEFAULT 0,
  state       TEXT NOT NULL,             -- queued_local|connecting|queued_remote|transferring|done|failed|paused|cancelled
  error       TEXT,
  sha256      TEXT,
  created_at  TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE ignored_users(username TEXT PRIMARY KEY);
```

El `chat_id` se guarda siempre como **id marcado** (`telethon.utils.get_peer_id(entity)`), que distingue
usuario/chat/canal y funciona con `client.get_input_entity(chat_id)` si la entidad está en caché (ver 7.1).

### 5.2 Hub (`hub.db`)

```sql
CREATE TABLE users(
  username   TEXT PRIMARY KEY COLLATE NOCASE,   -- 3-24 chars, [A-Za-z0-9_.-]
  pw_hash    TEXT NOT NULL,                     -- argon2id
  created_at TEXT NOT NULL,
  banned     INTEGER NOT NULL DEFAULT 0
);
```
El hub **no guarda** índices, búsquedas ni IPs en disco.

---

## 6. Protocolos

### 6.1 Cliente ↔ Hub (WebSocket, un mensaje JSON por frame)

Todos los mensajes llevan `"t"` (tipo). Desarrollo: `ws://127.0.0.1:8765`. Producción: `wss://hub.dominio` (Caddy → hub).

| Dirección | `t` | Campos | Notas |
|---|---|---|---|
| C→H | `login` | `user, pw, ver, port, register:bool` | `port` = puerto TCP de escucha para peers (0 si no hay). `register=true` crea la cuenta si no existe. |
| H→C | `login_ok` | `ip` | IP pública vista por el hub. |
| H→C | `login_err` | `reason` | `bad_credentials` `banned` `version` `taken` `invalid_name` |
| C→H | `status` | `files, folders` | Estadísticas para que otros las vean. |
| C→H | `search` | `tok, q` | `tok` lo genera el cliente (`secrets.token_hex(8)`). Máx. 1 cada 2 s por usuario. `q` máx. 200 chars. |
| H→C | `search_in` | `tok, from, q` | El hub lo manda a **todos** los conectados menos al autor. |
| C→H | `results` | `tok, to, items, slots, queue` | `items` máx. 100 (formato abajo). El hub solo lo reenvía si `tok` es una búsqueda viva (60 s) de `to`. |
| H→C | `results_in` | `tok, from, items, slots, queue` | |
| C→H | `browse` | `tok, to` | Pedir el árbol de otro usuario. |
| H→C | `browse_in` | `tok, from` | |
| C→H | `browse_data` | `tok, to, data` | `data` = base64(zlib(JSON lista de items)). Máx. 4 MB. |
| H→C | `browse_data_in` | `tok, from, data` | |
| C→H | `connect` | `to` | Quiero abrir conexión con `to` para transferir. |
| H→C | `connect_info` | `tok, user, ip, port, online` | Respuesta al que pidió (`tok` lo genera el hub). |
| H→C | `connect_in` | `tok, from, ip, port` | Aviso al otro: "`from` va a conectarse contigo con este `tok`". |
| C→H | `reverse` | `tok` | La conexión directa falló: pide que el otro conecte hacia mí. |
| H→C | `reverse_in` | `tok, from, ip, port` | El receptor intenta conectar a `ip:port` y se presenta con `tok`. |
| C→H | `relay` | `tok` | La inversa también falló: usar relay. |
| H→C | `relay_in` | `tok, host, port` | A **ambos**: conectad al relay TCP `host:port` y enviad `tok`. |
| C↔H | `ping` / `pong` | | Cada 30 s. 90 s sin nada = desconectado. |
| H→C | `error` | `reason, ref_t` | `rate_limit` `user_offline` `bad_token` `bad_target` `protocol` `no_listener` `relay_disabled`. |

**Item de resultado / listado:**
```json
{"id": 4711, "path": "Música Indie/Audio/Artista - Tema.mp3", "size": 8597234,
 "kind": "audio", "dur": 221, "key": "tg-d5432112345"}
```

**Reglas del hub:** los tokens de `connect` caducan a los 60 s y quedan ligados al par (A, B): el hub solo
reenvía `reverse`/`relay` si los pide **A (quien hizo `connect`)**; B o un tercero reciben `bad_token`. Tamaño máximo
de `data` en `browse_data`: 4 MiB; el límite del frame WebSocket es 4 MiB + 64 KiB (sobrecarga del JSON), y un frame
mayor cierra la conexión (código 1009). Los tokens de búsqueda/browse (`tok`, 1–64 caracteres) también caducan a
los 60 s y no se pueden reutilizar mientras vivan (`bad_token`). `results` para un `tok` desconocido, caducado o de
otro destinatario se descarta **sin avisar**. `browse_data` solo lo acepta el usuario explorado y una sola vez.
Un nombre de usuario se compara sin distinguir mayúsculas y el hub usa el nombre canónico (el registrado) en `from`/`user`.
`login`: con `register=true` y el nombre ya existente, si la contraseña coincide se entra (no es error) y si no → `taken`;
el hub no revela si un usuario existe (usuario inexistente = `bad_credentials`) y `banned` solo se muestra tras acertar
la contraseña. Contraseña: 6–128 caracteres. `ping`/`pong`: el hub contesta `pong`, y si un cliente lleva `ping_interval`
(30 s) en silencio le manda `ping`; sin ningún mensaje durante `idle_timeout` (90 s) cierra con 1001. Un cliente que
infringe el rate limit repetidamente (20 veces en una ventana de 10 s) o manda 5 mensajes inválidos se desconecta (1008).
Cada sesión tiene una cola de salida de 1000 mensajes; si no los lee, se la desconecta.
Un usuario solo puede tener una sesión: un login nuevo cierra la anterior.

### 6.2 Peer ↔ Peer (TCP)

Trama = `uint32_be longitud || JSON utf-8` (de `framing.py`, `MAX_FRAME = 1 MiB`). Después de `ready`, bytes crudos.

```
D (descarga) abre o recibe la conexión según el modo (6.3). El que ABRE el socket manda primero:
  → {"t":"hello","v":1,"user":"<yo>","tok":"<tok del hub>"}
El otro lado comprueba que el hub le avisó de ese tok y de ese usuario (connect_in / reverse_in, caducidad 60 s).
Si no cuadra: cierra sin responder.

Después, siempre D:
  → {"t":"xfer","id":4711,"offset":0}
U responde UNO de:
  ← {"t":"denied","reason":"not_shared|gone|ignored|too_big"}             (cerrar)
  ← {"t":"queued","pos":3}                                               (cerrar; D reintenta en 60 s)
  ← {"t":"ready","size":8597234,"name":"Artista - Tema.mp3","sha256":null|"hex"}
     seguido de (size - offset) bytes crudos. U cierra al terminar.
```

- U solo acepta ids que existan en `files` con `deleted=0` **y** cuyo chat esté `shared=1` y `available=1` **y** cuyo
  tipo esté en `chats.types` (si no: `not_shared`; borrado: `gone`; `offset` > tamaño: `gone`).
  Nunca acepta un `chat_id`/`msg_id` del peer: así un peer no puede pedir mensajes de chats no compartidos.
- Cola: U guarda `(user, id, primera_petición, última_petición)`. Si D no vuelve a preguntar en 180 s, sale de la cola.
  Es FIFO estricta: si hay hueco libre pero delante hay otro en cola, el que llega después recibe `queued` (el primero
  de la cola cuyo usuario no tenga ya una subida activa es el único que puede empezar). Máx. 1 subida activa por usuario.
- `hello`: U acepta la conexión aunque el `connect_in` del hub llegue unos instantes **después** (espera hasta 3 s al aviso).
  Un token solo sirve para una conexión.
- `sha256` solo se envía si el archivo está completo en caché (hash calculado al terminar de cachearlo).

### 6.3 Cómo se abre la conexión (D quiere bajar de U)

```
1. D → hub: connect{to:U}           hub → D: connect_info{tok, ip_U, port_U}
                                    hub → U: connect_in{tok, from:D, ip_D, port_D}
2. Directa: si port_U > 0, D abre TCP a ip_U:port_U (timeout 5 s) y manda hello{tok}.
3. Inversa: si falla, D → hub: reverse{tok}. hub → U: reverse_in{tok, from:D, ip_D, port_D}.
   U abre TCP a D y manda hello{user:U, tok}. D espera 8 s en su peer_listener a un hello con ese tok.
4. Relay: si falla, D → hub: relay{tok}. hub → D y U: relay_in{tok, host, port}.
   Ambos abren TCP al relay y mandan 4 bytes de longitud + {"tok":tok,"role":"D"|"U"}. El relay empareja por
   tok y copia bytes en ambos sentidos (límite configurable, p.ej. 300 KB/s por par y 20 pares).
   A partir de ahí, D manda hello y sigue el protocolo 6.2 como si fuera directa.
```
`connector.py` devuelve `(reader, writer, modo)` y oculta los tres casos al resto del código.

---

## 7. Componentes: detalles y trampas

### 7.1 `TelegramSource` (interfaz)

```python
# tgshare/client/telegram/source.py
from dataclasses import dataclass
from typing import AsyncIterator, Protocol, Callable, Awaitable

@dataclass
class TgChat:
    chat_id: int; title: str; kind: str; protected: bool; members: int | None

@dataclass
class TgFile:
    chat_id: int; msg_id: int; key: str; kind: str; name: str; size: int
    mime: str | None; date: str; duration: int | None; width: int | None; height: int | None
    performer: str | None; title: str | None

class TelegramSource(Protocol):
    async def connect(self) -> None: ...
    async def is_authorized(self) -> bool: ...
    async def send_code(self, phone: str) -> None: ...
    async def sign_in(self, phone: str, code: str) -> None: ...      # lanza NeedPassword
    async def sign_in_password(self, password: str) -> None: ...
    async def list_chats(self) -> list[TgChat]: ...
    def iter_files(self, chat_id: int, kind: str, min_id: int) -> AsyncIterator[TgFile]: ...  # orden ascendente
    async def open_stream(self, chat_id: int, msg_id: int, offset: int) -> AsyncIterator[bytes]: ...  # lanza FileGone
    def on_new_file(self, cb: Callable[[TgFile], Awaitable[None]]) -> None: ...
    def on_deleted(self, cb: Callable[[int | None, list[int]], Awaitable[None]]) -> None: ...  # (chat_id o None, msg_ids)
    async def disconnect(self) -> None: ...
```
Excepciones propias en `source.py`: `NeedPassword`, `BadCode`, `BadPassword`, `FileGone`, `TelegramUnavailable`,
`FloodWait(seconds)` (`iter_files` traduce `errors.FloodWaitError` a esta, para que el indexador no dependa de Telethon).

### 7.2 `TelethonSource`: puntos concretos

```python
from telethon import TelegramClient, events, errors, utils
from telethon.tl import types as T

client = TelegramClient(str(session_path), api_id, api_hash, flood_sleep_threshold=60)
```

- **Login sin consola** (no usar `client.start()`, que es interactivo):
  `await client.connect()`; `await client.is_user_authorized()`; `await client.send_code_request(phone)`;
  `await client.sign_in(phone=phone, code=code)` → si lanza `errors.SessionPasswordNeededError` →
  `NeedPassword`; luego `await client.sign_in(password=pw)`. Mapear `PhoneCodeInvalidError` → `BadCode`,
  `PasswordHashInvalidError` → `BadPassword`.
- **Caché de entidades:** después de conectar, llamar **una vez** a `await client.get_dialogs()`. Sin eso,
  `get_messages(chat_id_int, ...)` falla con "Could not find the input entity" en una sesión recién arrancada.
- **Listar chats:** `async for d in client.iter_dialogs():` quedarse con `d.is_group or d.is_channel`.
  `kind`: canal si `getattr(d.entity, "broadcast", False)`, supergrupo si `getattr(d.entity, "megagroup", False)`,
  si no `group`. `protected = bool(getattr(d.entity, "noforwards", False))`. `chat_id = d.id` (ya es id marcado).
- **Indexar por tipo** con filtros del servidor (mucho más rápido que recorrer todo en chats con mucho texto):
  ```python
  FILTERS = {"document": T.InputMessagesFilterDocument, "audio": T.InputMessagesFilterMusic,
             "video": T.InputMessagesFilterVideo, "photo": T.InputMessagesFilterPhotos}
  async for m in client.iter_messages(chat_id, filter=FILTERS[kind], min_id=min_id, reverse=True):
      f = to_tgfile(m)   # None si no interesa
  ```
  `reverse=True` = de más antiguo a más nuevo, así el punto de control `last_msg_id` avanza en orden y un
  corte se reanuda sin perder nada. Un mismo mensaje puede salir en dos filtros: el `UNIQUE(chat_id,msg_id)` +
  `INSERT OR IGNORE` lo resuelve.
- **`to_tgfile(m)`**: descartar `m.voice`, `m.video_note`, `m.sticker`, `m.gif`. `kind`: `audio` si `m.audio`,
  `video` si `m.video`, `photo` si `m.photo`, si no `document`. `key`: `f"tg-d{m.document.id}"` o
  `f"tg-p{m.photo.id}"`. Nombre: `m.file.name` o, si es `None`, `f"{kind}_{m.id}{m.file.ext or ''}"`; después,
  siempre `names.safe_filename()`. Tamaño `m.file.size`, `m.file.mime_type`, `m.file.duration`, `m.file.width`,
  `m.file.height`, `m.file.performer`, `m.file.title`, `m.date.isoformat()`.
- **Streaming con offset** (reanudación). MTProto exige bloques alineados, así que se pide desde un offset
  alineado y se descartan los bytes sobrantes:
  ```python
  REQ = 512 * 1024
  async def open_stream(self, chat_id, msg_id, offset):
      m = await self.client.get_messages(chat_id, ids=msg_id)   # SIEMPRE volver a pedir: file_reference caduca
      if m is None or m.media is None:
          raise FileGone
      aligned = offset - offset % REQ
      skip = offset - aligned
      async for chunk in self.client.iter_download(m.media, offset=aligned, request_size=REQ):
          if skip:
              chunk, skip = chunk[skip:], max(0, skip - len(chunk))
              if not chunk:
                  continue
          yield chunk
  ```
  Test unitario obligatorio de la lógica de `skip` con un generador falso (offsets 0, 1, REQ-1, REQ, REQ+7).
- **FloodWait:** con `flood_sleep_threshold=60` Telethon duerme solo las esperas cortas. Capturar
  `errors.FloodWaitError` (esperas largas) en el indexador: emitir evento `index_paused(seconds)`, dormir y seguir.
- **En vivo:** `client.add_event_handler(h, events.NewMessage())` y filtrar en `h` por los chats compartidos
  (conjunto en memoria que se actualiza al cambiar la selección; no volver a registrar el handler).
  `events.MessageDeleted`: en canales/supergrupos trae `chat_id`; en grupos básicos llega `None` → marcar borrado
  solo si `msg_id` coincide en grupos básicos compartidos. Además, si `open_stream` lanza `FileGone`, marcar el archivo como borrado.
- **Sesión:** `telegram.session` da acceso completo a la cuenta. Nunca registrarla en logs ni enviarla por red;
  el asistente lo avisa.

### 7.3 Indexador (`shares/indexer.py`)

- Por cada chat compartido y cada tipo de `chats.types`: leer `chat_sync.last_msg_id`, iterar con `min_id`,
  insertar en lotes de 500 en una transacción, actualizar `last_msg_id` en la misma transacción, emitir
  `index_progress(chat_id, kind, count)`. Al terminar, `done=1`.
- Máximo **1 chat indexándose a la vez** (para no provocar FloodWait).
- Dejar de compartir un chat **no borra** sus filas (volver a compartirlo es instantáneo). Solo se filtran por `chats.shared`.
- Al arrancar: `list_chats()`; los chats compartidos que ya no aparezcan → `available=0`.

### 7.4 Búsqueda local (`search_query.py`)

```python
def build_fts_query(text: str) -> str | None:
    inc, exc = [], []
    for raw in text.split():
        neg = raw.startswith("-")
        for term in re.findall(r"[^\W_]+", raw):   # la puntuación separa términos: "tema.mp3" -> tema, mp3
            if len(term) >= 2:
                (exc if neg else inc).append(f'"{term}"*')
    if not inc:
        return None                     # FTS5 no admite solo NOT → sin resultados
    q = " AND ".join(inc)
    for e in exc:
        q += f" NOT {e}"
    return q
```
Consulta: `SELECT f.* FROM files_fts JOIN files f ON f.id = files_fts.rowid JOIN chats c ON c.chat_id=f.chat_id
WHERE files_fts MATCH ? AND f.deleted=0 AND c.shared=1 AND c.available=1 LIMIT 100`.
*(Corregido en Fase 2: la versión original quitaba la puntuación dentro de la palabra, y `tema.mp3` se convertía en `"temamp3"*` y no encontraba nada.)* Tests: "cancion" encuentra "Canción_01.mp3"; `"foo` (comilla) no rompe; "-live" solo → nada.

### 7.5 Árbol virtual (`shares/tree.py`)

Ruta de cada archivo = `<alias o título saneado>/<Tipo>/<nombre>` con `Tipo` ∈ `Documentos|Audio|Vídeo|Fotos`.
Si en una misma carpeta coinciden dos nombres, añadir ` (msg_id)` antes de la extensión. La misma función
genera: el árbol de "Compartidos", el `browse_data` y el `path` de los resultados. Caché en memoria que se
invalida al cambiar índice o selección.

### 7.6 Nombres seguros (`common/names.py`)

Se usa al indexar **y**, sobre todo, al guardar descargas (los nombres remotos no son de fiar):
quitar `<>:"/\|?*` y caracteres de control, quitar puntos y espacios del final, renombrar nombres reservados
de Windows (`CON PRN AUX NUL COM1-9 LPT1-9`, también con extensión), rechazar `.` y `..`, máximo 150 caracteres
conservando la extensión. Destino de una descarga = `download_dir / safe(carpeta_remota) / safe(nombre)`
y **comprobar** que `resolved.is_relative_to(download_dir.resolve())`. Tests con `../../evil`, `CON.txt`, `a:b`.

### 7.7 Subidas (`transfers/uploads.py`)

- `max_uploads` global (por defecto 2) y máximo 1 subida simultánea por usuario. Cola FIFO.
- Para cada subida: si está entero en `cache/` → leer el archivo. Si no y `offset == 0` → `open_stream` y escribir
  a la vez en socket y en `cache/<key>.part` (al terminar: renombrar, calcular sha256 en `asyncio.to_thread`,
  guardarlo). Si `offset > 0` y no está en caché → solo streaming, sin caché.
- Si dos peers piden la misma `key` mientras se cachea, el segundo espera a la caché (o hace streaming
  propio: lo más simple para el MVP es streaming propio).
- **Límite diario de bajada desde Telegram** (por defecto 20 GB/día, configurable). Al superarlo → `denied: too_big`
  y aviso en la UI. Protege la cuenta del usuario (ver Riesgos).
- Límite de velocidad de subida opcional con token bucket.

### 7.8 Descargas (`transfers/downloads.py`)

- Persistentes en la tabla `downloads`; al arrancar vuelven a la cola las que estén en `queued_local`, `connecting`,
  `queued_remote` o `transferring` (las `paused` y `failed` esperan a que el usuario las reanude).
- Un corte de conexión a mitad **no** es un fallo: se conserva el `.part` y se reintenta desde ahí tras `retry_delay`
  (5 s); tras `max_attempts` (10) fallos seguidos de conexión/corte la descarga pasa a `failed`. `denied` sí es fallo
  inmediato (`error` = motivo). Si el `ready` trae otro tamaño que el listado, se descarta el `.part` y se reintenta con el nuevo.
- Destino = `download_dir / <cada componente de la ruta remota saneado>` (se conserva «Alias/Tipo/archivo»), confinado con
  `names.confine()`; si ya existe se usa « (2)», « (3)»…
- Escritura en `local_path + ".part"`, `offset = tamaño del .part`. Al acabar: comprobar tamaño (y sha256 si
  vino) → `os.replace`. Si el sha256 no coincide: borrar `.part`, `failed: integrity`.
- `queued_remote`: reintentar todo el flujo de conexión cada 60 s.
- Máximo de descargas simultáneas configurable (por defecto 3). Ignorar resultados de `ignored_users`.

### 7.9 Hub

- `websockets.serve(handler, host, port, max_size=4*2**20)`. Estado en memoria: `sessions: dict[user, Session]`,
  `searches: dict[tok, (user, expira)]`, `connects: dict[tok, (A, B, expira)]`.
- IP del cliente: `ws.remote_address[0]`; detrás de Caddy usar la cabecera `X-Forwarded-For` **solo** si la
  conexión viene de la IP del proxy (config `trusted_proxy`).
- Rate limit por usuario (token bucket): búsquedas 1/2 s, browse 1/5 s, connect 5/s, cualquier mensaje 50/s → si se pasa, `error` y, si insiste, desconectar.
- Relay: `asyncio.start_server` en otro puerto, empareja por `tok` (espera 15 s al segundo), copia en ambos
  sentidos con límite de velocidad; registra solo contadores.

### 7.10 Núcleo y UI

- `core.App` crea y conecta todo y expone métodos async: `login_telegram…`, `set_chat_shared(chat_id, bool, alias, types)`,
  `reindex()`, `search(q) -> tok`, `browse(user) -> tok`, `download(user, item)`, `pause/resume/cancel(id)`, `export(path, fmt)`.
- `EventBus` con eventos tipados (dataclasses): `HubStatus`, `IndexProgress`, `SearchResults`, `BrowseData`,
  `TransferUpdate`, `Error`… La UI se suscribe a través de `gui/bridge.py`: el núcleo corre en un hilo asyncio propio y cada evento llega a la GUI en el hilo principal (`GLib.idle_add`), así que los callbacks pueden tocar widgets directamente. No se usa `GLibEventLoopPolicy` (cambia entre versiones de PyGObject y de Python).
- Tablas grandes (resultados, compartidos con más de 10.000 filas): `Gtk.ColumnView` con `Gio.ListStore` (filas virtualizadas; `gui/widgets.py::Table`), nunca un widget por fila.
- Cerrar ventana → minimizar a la bandeja; "Salir" de verdad desde su menú. GTK4 no trae bandeja: se usa `pystray` (extra opcional `tray`); sin él, cerrar la ventana sale del programa.

---

## 8. Fases

### Fase 0 — Base del proyecto
- [x] **0.1** Estructura de carpetas de la sección 4 (archivos vacíos con docstring), `pyproject.toml`, `ruff`,
  `pytest`. Mover `send/recv` de `node.py` a `common/framing.py` añadiendo `MAX_FRAME` (si `len > MAX_FRAME`:
  lanzar `FrameTooLarge` y que el llamador cierre). *Acepta:* `pip install -e .[dev,gui,hub]` funciona; test de
  framing (ida y vuelta y una trama de 10 MiB rechazada sin colgarse).
- [x] **0.2** `config.py` (TOML en `user_data_dir`, valores por defecto, guardar con `tomli-w`), `logging` con
  `RotatingFileHandler` en `logs/` + consola, consola en UTF-8 (`sys.stdout.reconfigure(encoding="utf-8")`).
  *Acepta:* test que crea config en un tmp, la modifica y la vuelve a leer.
- [x] **0.3** `common/names.py` + tests de 7.6. `common/protocol.py` con `PROTOCOL_VERSION = 1` y una dataclass
  por mensaje de la sección 6 con `to_dict()` / `from_dict()` que valida tipos y lanza `ProtocolError`.
  *Acepta:* tests de ida y vuelta de todos los mensajes y de mensajes inválidos.

### Fase 1 — Telegram: login y chats
- [x] **1.1** `source.py` (interfaz + excepciones) y `fake_source.py` (chats y archivos en memoria, `open_stream`
  devuelve bytes deterministas `bytes((i*7+msg_id) % 256 ...)`, permite simular `FileGone` y mensajes nuevos).
- [x] **1.2** `telethon_source.py`: login, `list_chats`, caché de entidades (7.2).
- [x] **1.3** `db.py`: esquema 5.1, `meta.schema_version`, funciones `upsert_chats`, `set_shared`, etc.
- [ ] **1.4** CLI: `tgshare tg-login`, `tgshare chats` (tabla: id, tipo, protegido, compartido, título),
  `tgshare share <chat_id> [--alias X] [--types audio,video]`, `tgshare unshare <chat_id>`.
  *Estado:* código y tests con fake hechos; **falta la prueba con cuenta real** (abajo) para marcarla.
  *Acepta:* con cuenta real, login con 2FA y listado correcto (test `@pytest.mark.telegram` + prueba manual
  anotada en el registro); `share` en un chat protegido es rechazado.

### Fase 2 — Índice y lista de compartidos
- [x] **2.1** `indexer.py` (7.3) con puntos de control y progreso. *Acepta:* con `FakeTelegramSource` de 10.000
  archivos, cortar a mitad (cancelar la tarea) y relanzar → mismo número de filas, sin duplicados.
- [x] **2.2** FTS5 (5.1) + `search_query.py` (7.4). *Acepta:* tests de 7.4.
- [x] **2.3** `live_sync.py`: nuevo archivo en chat compartido → aparece en la búsqueda; borrado → desaparece;
  en chat no compartido → se ignora. *Acepta:* tests con el fake.
- [ ] **2.4** `tree.py` (7.5) + `export.py` (CSV y JSON con path, size, kind, dur). CLI: `tgshare index`,
  `tgshare tree`, `tgshare find "<texto>"`, `tgshare export lista.csv`. *Acepta:* con cuenta real, indexar un
  grupo de prueba propio y ver el árbol.
  *Estado:* código y tests con fake hechos; **falta la prueba con cuenta real** para marcarla.

### Fase 3 — Leer archivos de Telegram (streamer + caché)
- [x] **3.1** `open_stream` con alineado (7.2) + test de `skip`.
- [x] **3.2** `cache.py`: LRU por fecha de último acceso, tamaño máximo (por defecto 10 GB), limpieza al arrancar
  y tras cada archivo cacheado; nunca borrar un archivo que se está leyendo.
- [ ] **3.3** `streamer.py`: `async def read(file_row, offset) -> AsyncIterator[bytes]` que decide entre caché y
  Telegram y cachea si `offset == 0`. CLI `tgshare fetch <files.id> <dest>`. *Acepta:* con cuenta real, bajar
  un archivo de más de 50 MB, cortar a la mitad, reanudar y comprobar que el tamaño y el sha256 coinciden con una
  descarga normal desde Telegram Desktop.
  *Estado:* código y tests con fake hechos (incluida la reanudación desde `.part`); **falta la prueba con cuenta real**.

### Fase 4 — Hub
- [x] **4.1** `users.py` (registro/login con argon2, validación de nombre), `server.py` con login, sesión única,
  ping, `status`.
- [x] **4.2** Búsqueda: `search` → `search_in` a todos → `results` → `results_in` solo para tokens vivos; rate limit.
- [x] **4.3** Browse (`browse` / `browse_data`), límite de 4 MB.
- [x] **4.4** `connect` / `reverse` / `relay` + `relay.py`.
- [x] **4.5** `hub_client.py` en el cliente: conectar, login, reconexión con espera exponencial (1, 2, 4… máx. 60 s),
  responder a `search_in` buscando en local y a `browse_in` con el árbol. *Acepta (todo con hub en proceso y 3
  clientes con fake):* A busca y recibe resultados de B y C, pero no los suyos; B explora a C; un cuarto login
  con la contraseña mal es rechazado; una búsqueda por segundo es limitada.

### Fase 5 — Transferencias
- [x] **5.1** `peer_listener.py` + `connector.py` (6.3) con los tres modos. *Acepta:* test de cada modo forzándolo
  (directa; inversa con el puerto de U "cerrado"; relay con ambos "cerrados", simulado con `port=0`).
- [x] **5.2** `uploads.py` (6.2, 7.7): validar id, cola, huecos, límite diario. *Acepta:* con `max_uploads=1`, dos
  descargadores → uno `queued pos=1` que termina después.
- [x] **5.3** `downloads.py` (7.8): persistencia, reanudación, verificación, reintento en cola. *Acepta:* test de
  extremo a extremo hub + 2 clientes con fake: buscar → descargar 5 MB → cortar la conexión al 40 % → reanudar →
  bytes idénticos; petición de un id de un chat no compartido → `denied`.
- [x] **5.4** `upnp.py`: al arrancar intentar abrir `peer_port` TCP con `async-upnp-client` (IGD); si falla, seguir
  (quedan la inversa y el relay) y mostrar el estado "Puerto abierto: sí/no/UPnP". Cerrar el mapeo al salir.
- [x] **5.5** Borrar el prototipo (`index.py`, `node.py`, `tg.py`, `test_local.py`) cuando todo lo anterior pase.

### Fase 6 — GUI (GTK4 + libadwaita)
- [ ] **6.1** `gui/app.py`: `Adw.Application` + `AsyncBridge` (hilo asyncio), arrancar `App`, cierre limpio (desconectar
  Telegram, hub, UPnP).
- [ ] **6.2** `wizard.py`: api_id/hash → teléfono → código → 2FA → cuenta tgshare (registro/login). Errores en
  línea (código incorrecto, nombre en uso).
- [ ] **6.3** `chat_selector.py`: tabla con checkbox, título, tipo, protegido (deshabilitado con tooltip), alias
  editable, tipos de archivo; filtro por texto; botón "Guardar e indexar". Aviso la primera vez que se marca un
  grupo **privado**: "su contenido será visible para cualquier usuario de tgshare".
- [ ] **6.4** `shared_tab.py`: árbol (7.5) con totales, progreso de indexado, botones "Elegir chats",
  "Reindexar", "Exportar lista".
- [ ] **6.5** `search_tab.py`: pestañas por búsqueda, tabla (usuario, carpeta, archivo, tamaño, duración, huecos,
  cola), filtros (tamaño mínimo, tipo), doble clic o menú contextual: descargar / explorar usuario / ignorar usuario.
- [ ] **6.6** `browse_tab.py`: árbol del usuario remoto; descargar archivo o carpeta entera.
- [ ] **6.7** `transfers_tab.py`: descargas y subidas (estado, %, velocidad, peer); pausar/reanudar/cancelar/abrir carpeta.
- [ ] **6.8** `settings_dialog.py`: carpeta de descargas, puerto, UPnP, huecos de subida, límites de velocidad, límite
  diario de Telegram, tamaño de caché, hub, usuarios ignorados. Barra de estado: hub conectado, Telegram conectado,
  puerto abierto, n.º de archivos compartidos. Bandeja del sistema.
  *Acepta de la fase:* prueba manual con 2 PCs (o 2 instancias con distinto `--data-dir`) contra un hub local:
  elegir chats, ver la lista, buscar desde el otro, descargar. Anotar el resultado en el registro.

### Fase 7 — Robustez
- [x] **7.1** Opción de arranque `--data-dir` para varias instancias. Reconexiones de Telegram (`TelegramUnavailable`
  → reintento), de hub y del listener.
- [x] **7.2** Telegram migra un grupo a supergrupo (cambia el id): detectar `migrated_to` en `list_chats` y mover
  `shared/alias/types` al nuevo chat, reindexando.
- [x] **7.3** Pruebas de carga del hub: 500 clientes simulados haciendo búsquedas (script en `tests/load/`, no en el
  CI). Medir latencia; si una búsqueda tarda más de 2 s, documentarlo aquí.

### Fase 8 — Distribución
- [ ] **8.1** Empaquetado con GTK: Windows → bundle de MSYS2/gvsbuild (+ PyInstaller o `gvsbuild`), Linux → Flatpak/AppImage; icono y runtime de GTK incluidos, probado en un Windows sin Python.
- [ ] **8.2** `deploy/Dockerfile.hub` + `deploy/Caddyfile` (WSS en 443 → hub 8765; puerto del relay expuesto).
  README con instalación de cliente y hub.

### Fase 9 — Opcional (pedida por el usuario el 2026-12-17)
- [x] **9.1** Carpetas locales compartidas (como Soulseek): `shares/local_indexer.py`; se guardan como «chats» de
  tipo `folder` (`chats.path`, ids desde `LOCAL_BASE`), conservan sus subcarpetas, se reescanean (nuevos / cambiados
  / borrados) y se leen del disco sin Telegram ni caché ni límite diario. Migración de BD v2.
- [x] **9.2** Descarga desde varias fuentes: el mismo archivo (misma `key` y tamaño) en varios resultados queda como
  fuente de reserva (`downloads.alts`); si la fuente está desconectada, lo niega o ya no lo tiene, se pasa a la
  siguiente **conservando el `.part`**. *Es conmutación por error, no descarga en paralelo de trozos.* Solo coinciden
  las `key` de archivos de Telegram (`tg-d…`); los de carpetas locales llevan una `key` propia de cada usuario.
- [x] **9.3** Mensajes privados y salas de chat (`pm`, `join`, `leave`, `say`, `list_rooms` en `protocol.py`; el hub
  solo reenvía, sin historial ni nada en disco; límites: 10 salas por usuario, 1000 por sala, 500 caracteres,
  cubo `chat` 1/s con ráfaga de 5; los usuarios ignorados no se ven).
- [x] **9.4** Lista de deseos: búsquedas automáticas cada `wish_interval_min` (mín. 5) que avisan solo de lo nuevo
  (`wishes`, `wish_seen`, evento `WishHit`).
- [ ] **9.5** *Modo transferencia por Telegram* — **NO implementado, a propósito.** Obliga a revelar la cuenta de
  Telegram de cada usuario al otro (contradice la casilla 1 de la sección 9: el teléfono/@usuario no salen del PC),
  depende del antispam de Telegram (`PEER_FLOOD` puede bloquear la cuenta) y no se puede probar sin dos cuentas
  reales. Solo tendría sentido como opción *explícita* por usuario, con aviso de riesgo. Pendiente de decisión.

### Fase 10 — Cifrado entre usuarios (pedida por el usuario el 2026-12-17)
- [x] **10.1** `common/secure.py`: canal X25519 efímero + HKDF-SHA256 (con el token de conexión como sal) +
  ChaCha20-Poly1305 en registros de ≤ 16 KiB con contador como nonce (detecta alteración, repetición y reordenado).
  `SecureReader`/`SecureWriter` imitan `StreamReader`/`StreamWriter`, así que `framing`, `uploads` y `downloads`
  no cambian.
- [x] **10.2** Integrado antes del `hello` en los tres modos (`connector._secure`, `PeerListener.handle_connection`):
  el aceptador elige el token por su `tokid` (hash, no el token), el `hello` viaja ya cifrado y un token solo se
  consume si el `hello` descifra y cuadra. Sin vuelta atrás: no hay modo en claro. El hub genera tokens de 128 bits.
- [x] **10.3** Pruebas (`tests/test_secure.py`): ida y vuelta (1 MB), alteración, repetición/reordenado, token
  equivocado sin consumir el verdadero, cliente antiguo y basura cortados, clave de orden bajo, y transferencia real
  en directo / inverso / relé sin contenido en claro en la red.
- [x] **10.4** Identidad por usuario: cada instalación tiene una clave Ed25519 (`identity.key`, permisos 600) y
  firma un resumen del canal cifrado (claves efímeras + token + nombre + papel) dentro del `hello` (abridor) y de
  `auth` (aceptador), en los dos sentidos. La clave del otro se **fija en el primer contacto** (`peer_keys`, BD v3,
  como SSH); si cambia, la conexión se corta, la descarga falla con «posible suplantación», se avisa en pantalla
  (`KeyChanged`) y el usuario decide en Ajustes → Usuarios («Olvidar»). Ajustes también muestra tu huella (80 bits,
  `a1b2 c3d4 …`) para compararla de viva voz. Un token sin firma válida no se gasta.
  **Límite honesto:** la protección empieza *después* del primer contacto; si el hub miente justo la primera vez que
  habláis, se fijaría la clave falsa (comparar huellas lo detecta). Tampoco protege si pierdes `identity.key`.

### Fase 11 — Red Soulseek (pedida por el usuario el 2026-12-17; ver D10)

**Objetivo:** como Nicotine+: el usuario pone nombre y contraseña de Soulseek y ya busca, explora, descarga y
comparte en la red Soulseek, **sin servidor propio**. Comparte sus carpetas locales **y** los canales/grupos de
Telegram que eligió. La red tgshare (hub) sigue igual y puede usarse a la vez.

**Plan escrito por Opus para que lo implemente Sonnet.** Antes de cada tarea, leer el código de aioslsk instalado
(`.venv/Lib/site-packages/aioslsk/`): las firmas citadas abajo se comprobaron en **aioslsk 1.7.3**; si algo no
cuadra, mandan el código de la librería y este plan (corregir aquí y anotarlo en el registro de cambios).
Documentación: <https://aioslsk.readthedocs.io>, protocolo: <https://nicotine-plus.org/doc/SLSKPROTOCOL.html>.

**Hechos de aioslsk 1.7.3 ya comprobados (no hace falta redescubrirlos):**
- `SoulSeekClient(settings, shares_cache=None, transfer_cache=None, executor_factory=None, event_bus=None)`;
  `await client.start()`, `await client.login()`, `await client.stop()`. Los gestores se crean con métodos
  sobrescribibles: `create_shares_manager(...)` y `create_transfer_manager(cache)` (`client.py` ≈ línea 319 y 331).
- `Settings` (pydantic): `credentials.username/password`, `network.server.hostname/port`
  (por defecto `server.slsknet.org:2416`), `network.listening.port` (por defecto 60000) y `obfuscated_port`,
  `network.peer.obfuscate`, `network.upnp.enabled`, `network.limits.upload_speed_kbps/download_speed_kbps`,
  `transfers.limits.upload_slots`, `searches.receive.max_results` (100), `shares.download` (carpeta de descargas).
- El servidor manda «frases excluidas» y `SharesManager.query(...)` ya las filtra (`search/manager.py`
  `_on_excluded_search_phrases`). **No** reimplementarlo: llamar a `super().query`.
- `SharesManager` guarda todo en memoria: `_shared_directories` (lista de `SharedDirectory`, cada uno con
  `items: set[SharedItem]`) y un `_term_map` para buscar (`rebuild_term_map()`). Ruta remota de un archivo:
  `@@<alias>\<subdir>\<filename>` (`SharedItem.get_remote_path`).
- **Subidas:** al llegar la petición de un peer (`_on_peer_transfer_queue` → `_add_upload`) se llama a
  `await shares.get_shared_item(remote_path, username)` (la base comprueba que exista en disco),
  `transfer.local_path = item.get_absolute_path()` y `transfer.filesize = await shares.get_filesize(item)`.
  El archivo se abre más tarde en `TransferManager._upload_file(transfer, connection)` con
  `aiofiles.open(local_path, 'rb')` + `seek(transfer.bytes_transfered)` y se envía con
  `connection.send_file(handle, transfer._transfer_progress_callback)`. **`send_file` solo llama a
  `await handle.read(n)` hasta recibir `b""`**, así que acepta cualquier objeto con ese método. **Consecuencia:**
  los archivos de Telegram no se bajan dentro de `get_shared_item` (el peer esperaría la respuesta) sino que se
  **suben a la vez que se bajan de Telegram**, por trozos, en `_upload_file` (tarea 11.3).
- Búsqueda: `await client.searches.search(query) -> SearchRequest` (tiene `ticket`); los resultados llegan como
  `SearchResultEvent(query, result)`. Explorar: `UserSharesReplyEvent(user, directories, locked_directories, …)`;
  carpeta: `UserDirectoryEvent`. Transferencias: `await client.transfers.download(username, filename)`,
  `abort(transfer)`, `queue(transfer)`, `remove(transfer)`; eventos `TransferAddedEvent`, `TransferRemovedEvent`,
  `TransferProgressEvent(updates=[(transfer, prev, cur), …])`. Chat: `PrivateMessageEvent`, `RoomMessageEvent`,
  `RoomJoinedEvent`, `RoomLeftEvent`, `RoomListEvent`. Estado: `SessionInitializedEvent`, `SessionDestroyedEvent`,
  `KickedEvent`, `ConnectionStateChangedEvent`. Los comandos (enviar PM, entrar en sala, pedir listado de un
  usuario…) están en `aioslsk/commands.py` y se ejecutan con `await client.execute(Comando(...))`: comprobar
  allí los nombres exactos.
- Persistencia de descargas: `aioslsk/transfer/cache.py` (`TransferShelveCache(data_dir)`).
- Dependencias que arrastra: `aiofiles`, `async-upnp-client <0.50` (ya tenemos 0.49.2), `multidict`, `mutagen`,
  `pydantic>=2.12`, `pydantic-settings`, `types-aiofiles`. Python ≥ 3.11, < 3.16.
- `CLIENT_VERSION = 175`, `MINOR_VERSION = 1` (`client.py`); `client.login(minor_version=…)` permite cambiarlo.

- [x] **11.0 Licencia y dependencia.** `LICENSE` con el texto completo de la GPL-3.0; `pyproject.toml`:
  `license = "GPL-3.0-or-later"` y dependencia `aioslsk>=1.7.3,<1.8` (fijada porque 11.3 copia un método interno); `pip install -e .[dev,gui,hub]` y comprobar
  que los 480 tests siguen pasando. Añadir aioslsk y sus dependencias al venv de MSYS2 (`E:\tmp\gtkvenv`), a
  `packaging/windows/tgshare.spec` (si PyInstaller no las encuentra solas: `hiddenimports` de `aioslsk`,
  `pydantic`, `mutagen`, `aiofiles`) y a la lista de pip de `packaging/linux/io.github.tgshare.yaml`.
  **Aceptación:** `python -c "import aioslsk"` en los dos venvs; tests verdes.

- [x] **11.1 Configuración.** En `Config`: `slsk_enabled: bool = False`, `slsk_username: str = ""`,
  `slsk_port: int = 0` (0 = elegir uno libre al arrancar **y guardarlo**, porque Soulseek anuncia el puerto al
  servidor; no reutilizar `peer_port`), `slsk_server: str = "server.slsknet.org:2416"` (solo en `config.toml`, no en
  la GUI). La contraseña **no** se guarda (igual que la de tgshare: se pide al arrancar). Comprobar que
  `common/logfilter.py` oculta la contraseña de Soulseek en los logs y que el logger `aioslsk` no baja de INFO
  aunque se pida DEBUG (igual que se hizo con websockets/telethon; aioslsk puede volcar el mensaje de login).
  **Aceptación:** test de ida y vuelta de la config y test de que `password` no aparece en el log.

- [x] **11.2 `slsk/shares.py` — `DbSharesManager(SharesManager)`.** Los compartidos de Soulseek salen de **nuestra
  BD**, no de escanear el disco (una sola fuente de verdad; así respeta `chats.types`, chats protegidos y borrados):
  - `async rebuild()`: `items = await tree.items()` (las mismas rutas que «Explorar») → un `SharedDirectory` por
    carpeta de primer nivel (alias = primer componente de `item["path"]`, saneado: sin `\`, sin `@@`, único; si dos
    coinciden, sufijo ` (2)`). Para cada archivo, `subdir` = resto de la ruta con `\`, `filename` = nombre (cambiar
    `\` por `_`). Archivos locales → `SharedItem` normal con la ruta real (`files.path`; ver `db.get_file`).
    Telegram → subclase `TgSharedItem(SharedItem)` con `file_id`, `key` y `size`; su `get_absolute_path()`
    devuelve una ruta virtual `tg://<file_id>` (no existe en disco; solo sirve para que `_add_upload` rellene
    `transfer.local_path` y la tarea 11.3 sepa que es de Telegram). Después `rebuild_term_map()` y
    `await report_shares()`. *(Comprobado en 1.7.3: fuera de `_upload_file`, aioslsk solo toca `local_path` de
    **descargas** —`state._remove_local_file` sale si no es descarga—, así que `tg://` es seguro; como
    `TransferShelveCache` guarda las subidas con esa ruta, tras reiniciar siguen funcionando.)*
  - Sobrescribir: `load_from_settings`, `scan`, `read_cache`, `write_cache` (no escanean nada: `scan` = `rebuild`);
    `get_shared_item` (para `TgSharedItem` **no** comprobar que exista en disco); `get_filesize` (para
    `TgSharedItem` devolver `size` de la BD); `query` (descartar si `username` está en `db.list_ignored()`; luego
    `super().query`).
  - Reconstruir al recibir `SharesChanged` con un retardo de 2 s que agrupe ráfagas (el indexado emite muchos).
  - Memoria: aioslsk guarda los items en memoria; medir con 200 000 archivos (reutilizar
    `tests/load/local_scale.py`) y anotar aquí el resultado.
  - **Aceptación (tests sin red):** con `FakeTelegramSource` + una carpeta local: `query("tema")` devuelve los dos
    tipos con rutas `@@alias\…`; frases excluidas filtran; un tipo desmarcado en `chats.types` no aparece; un chat
    dejado de compartir desaparece tras `SharesChanged`; `get_shared_item` de un archivo de Telegram no falla
    aunque no esté en disco y `get_filesize` da el tamaño de la BD; `create_shares_reply(...)` lista ambos.

- [x] **11.3 `slsk/transfers.py` — subir archivos de Telegram mientras se bajan («poco a poco»).**
  *(Idea del usuario: Telegram entrega los archivos por trozos, así que se van reenviando al que descarga según
  llegan, sin esperar a tener el archivo entero. Es lo mismo que ya hace la red tgshare, D4.)*
  - Adaptador `StreamReaderFile(streamer, row, offset)` con un único método `async read(n) -> bytes`: por dentro
    consume `Streamer.read(row, offset)` (generador asíncrono que ya resuelve caché → Telegram, el alineado de
    offsets de MTProto y la escritura en caché cuando `offset == 0`), guarda en un búfer lo que sobra de cada
    trozo y devuelve como mucho `n` bytes; `b""` al terminar. `aclose()` cierra el generador (usarlo con
    `contextlib.aclosing` / `try…finally`, nota (a) de la Fase 3).
  - `TgTransferManager(TransferManager)` sobrescribe `_upload_file(transfer, connection)`: si
    `transfer.local_path` empieza por `tg://`, hace lo mismo que el original pero, en lugar de
    `aiofiles.open(...)` + `seek(transfer.bytes_transfered)`, crea `StreamReaderFile(streamer, row,
    transfer.bytes_transfered)` (con `row = await db.get_file(file_id)`) y se lo pasa a `connection.send_file`. Si no
    empieza por `tg://`, llamar a `super()._upload_file`. **Hay que copiar el cuerpo del original** (GPL, compatible)
    porque el `open` está en medio de su manejo de errores: copiarlo tal cual, cambiar solo esas dos líneas y
    traducir los errores nuevos: `FileGone` → `FailReason.FILE_NOT_SHARED` (el streamer ya marca el archivo como
    borrado y emite `SharesChanged`); `TelegramUnavailable` / `FloodWait` → `FailReason.FILE_READ_ERROR`.
    Fijar la dependencia a `aioslsk>=1.7.3,<1.8` y añadir un test que compare el hash de
    `inspect.getsource(TransferManager._upload_file)` con el de 1.7.3: si alguien actualiza aioslsk, el test avisa
    de que hay que revisar la copia.
  - Reanudación: si el que descarga ya tenía una parte, aioslsk recibe su offset en `transfer.bytes_transfered`;
    el streamer empieza ahí (offset > 0 = solo streaming, sin caché). Archivos populares que ya están en
    `FileCache` salen del disco sin gastar Telegram.
  - Límite diario de Telegram: los bytes se cuentan con `streamer.on_telegram_bytes`
    (`UploadManager._count_bytes`, compartido con la red tgshare). Comprobarlo **antes** de empezar (si ya se superó,
    fallar sin abrir nada) y también por trozo dentro del adaptador (al superarse a mitad, cortar con error). En
    ambos casos emitir `DailyLimitReached`.
  - Velocidad: el que descarga recibe al ritmo que llega de Telegram (más el límite de subida de aioslsk). Si
    Telegram se para más de `TRANSFER_TIMEOUT` de aioslsk, la subida falla y el otro la reintentará: aceptado.
  - Huecos: `transfers.limits.upload_slots = cfg.max_uploads`; son **independientes** de los de la red tgshare
    (documentarlo en Ajustes).
  - **Aceptación (sin red):** con `FakeTelegramSource` y una conexión falsa cuyo `send_data` guarda los bytes:
    (1) el primer byte se envía **antes** de que Telegram haya entregado el archivo entero (el fake entrega por
    trozos y espera entre trozos); (2) bytes y sha256 idénticos al original; (3) con `bytes_transfered = 1 MB + 7`
    se envía solo el resto y coincide; (4) segunda subida del mismo archivo sale de la caché sin pedir a Telegram;
    (5) límite diario superado a mitad → fallo + `DailyLimitReached`; (6) `FileGone` → `FILE_NOT_SHARED`;
    (7) un archivo local sigue usando el camino original; (8) test del hash de `_upload_file`.

- [x] **11.4 `slsk/mapping.py` y `slsk/net.py` — `SlskNet`.**
  - `mapping.py` (funciones puras, fáciles de probar):
    - Resultado → item: `{"net": "slsk", "id": <ruta remota tal cual>, "path": <ruta con "/">, "size",
      "kind": <por extensión>, "dur": <atributo duración (id 1) o None>, "key": ""}`. Los resultados
      «bloqueados» (locked) se descartan.
    - Listado (`DirectoryData`) → la misma lista de items para «Explorar».
    - Estado de `Transfer` → nuestros estados: QUEUED→`queued`, INITIALIZING→`connecting`,
      DOWNLOADING/UPLOADING→`transferring`, COMPLETE→`done`, FAILED/INCOMPLETE→`failed`, ABORTED→`cancelled`,
      PAUSED→`paused`. Comprobar los nombres en `aioslsk/transfer/state.py`.
  - `SlskNet(paths, cfg, db, tree, bus, streamer, uploads)`: `start(username, password)` crea `Settings` y una
    subclase de `SoulSeekClient` que usa `DbSharesManager` y `TgTransferManager`, con `TransferShelveCache` en
    `<data_dir>/slsk/`, `shares.download = download_dir`, puerto `cfg.slsk_port`, UPnP = `cfg.upnp`,
    `peer.obfuscate = False`; `start()` + `login()`. Si el login falla, lanzar nuestro `LoginRejected(reason)`
    (motivos en `aioslsk/exceptions.py` y `protocol/primitives.py`). **En Soulseek el primer login con un nombre
    libre crea la cuenta**: el asistente debe decirlo. Reconexión automática: `network.server.reconnect.auto = True`.
  - Puente de eventos aioslsk → nuestro `EventBus`: `SearchResults(tok=f"slsk:{ticket}", user, items, slots, queue)`,
    `BrowseResult(tok=f"slsk:b:{user}", …)`, `TransferUpdate` (id = `SLSK_ID_BASE + n`, con
    `SLSK_ID_BASE = 1_000_000_000` para no chocar con `downloads.id`; guardar `n -> Transfer`), `PmReceived`,
    `RoomMessage`, `RoomUsersEvent`, `RoomPresenceEvent`, `RoomListEvent`, y uno nuevo `SlskStatus(connected,
    user, reason)`.
  - **Campo `net`:** añadir `net: str = "tgshare"` al final de `SearchResults`, `BrowseResult`, `TransferUpdate`,
    `PmReceived`, `RoomMessage`, `RoomUsersEvent`, `RoomPresenceEvent` y `RoomListEvent` (el nombre «ana» de
    Soulseek y «ana» de tgshare son personas distintas). Las descargas de Soulseek las gestiona aioslsk (no nuestro
    `DownloadManager`); comprobar que su ruta de destino queda dentro de `download_dir` (si no, sobrescribir
    `calculate_download_path` con `names.confine`/`safe_filename`).
  - Métodos: `search(q) -> tok`, `browse(user) -> tok`, `download(user, item) -> id`, `pause/resume/cancel(id)`,
    `send_pm`, `join_room`, `leave_room`, `say`, `list_rooms`, `stop()`.
  - **Aceptación (sin red):** tests de `mapping.py`; `SlskNet` con un `SoulSeekClient` falso inyectado (fábrica en
    el constructor) comprueba el puente de eventos y los ids. **Prueba de integración opcional:** el repositorio
    de aioslsk (GPL, compatible) trae un servidor Soulseek falso en `tests/e2e/` (no viene en el wheel): si es
    fácil, copiarlo a `tests/slsk_mock/` con su licencia y probar login + búsqueda + descarga entre dos clientes en
    proceso; si no, dejarlo anotado.

- [x] **11.5 Integración en `core.App`.** `self.slsk: SlskNet | None`; `connect_slsk(username, password)` /
  `disconnect_slsk()`; `stop()` lo cierra. Rutas por red:
  - `search(q)` pasa a devolver **`list[str]`** (un tok por cada red conectada); ajustar `search_tab`, la lista de
    deseos (`run_wishes`: guardar cada tok; en Soulseek no buscar más de 1 vez cada 10 s y respetar
    `wish_interval_min`) y los tests que usan `search`.
  - `browse(user, net="tgshare")`, `send_pm/join_room/leave_room/say(…, net="tgshare")`.
  - `download(user, item, alts)`: si `item.get("net") == "slsk"` → `self.slsk.download`; `pause/resume/cancel(did)`:
    `did >= SLSK_ID_BASE` → Soulseek.
  - `status()` añade `"slsk": bool`; `apply_settings` pide reinicio si cambian `slsk_port` o `slsk_enabled`.
  - Se puede usar una red sin la otra (sin hub y solo Soulseek debe funcionar: hoy `connect_hub` crea
    `DownloadManager`; no depender de él para Soulseek).
  - **Aceptación:** `tests/test_core.py` con `SlskNet` falso: buscar devuelve toks de las dos redes; descargar un
    item `slsk` va a Soulseek y uno normal al hub; sin hub, Soulseek funciona.

- [x] **11.6 GUI.**
  - Asistente: el paso de la red pasa a tener dos interruptores: «Red privada tgshare (hub)» y «Red Soulseek» (con
    usuario y contraseña). Al activar Soulseek, aviso que hay que aceptar una vez (guardar en `meta`):
    *«Todo lo que compartas —también los canales y grupos de Telegram que elijas— lo podrá ver y descargar
    cualquier usuario de Soulseek. Las transferencias en Soulseek no van cifradas. Si el nombre está libre, se crea
    la cuenta automáticamente.»*
  - Cabecera: tercera píldora «Soulseek» (`StatusPill`). Ajustes: página «Soulseek» (activar, usuario, puerto,
    nota de que sus huecos de subida son aparte).
  - Columna o etiqueta «Red» en Buscar, Transferencias y Explorar; en Explorar y Chat, elegir la red al escribir un
    usuario o sala; las conversaciones del modelo de chat se indexan por `(net, nombre)`.
  - `tests/gui_smoke.py` con `SlskNet` falso: la píldora cambia, un resultado `slsk` aparece con su red y descargarlo
    llama a la red correcta. Capturas nuevas en `docs/ui/` y actualizar `docs/UI_WINDOWS.md`.

- [ ] **11.7 Seguridad, documentación y prueba real.**
  - Sección 9: añadir y revisar «nada de Telegram (teléfono, id, @usuario, ids de chat) sale por Soulseek»:
    ampliar `tests/test_security.py` para espiar lo que `DbSharesManager` publica (rutas, alias, listados) y lo que
    se manda en el login de Soulseek.
  - README: modo Soulseek, que es público y sin cifrar, licencia GPL, y el riesgo 6.
  - Versión de cliente: el protocolo pide que cada cliente use su propia versión menor (lo dice Soulseek.NET).
    Por ahora se usa la de aioslsk; **tarea manual del usuario:** pedir una propia al administrador de Soulseek y
    ponerla en `login(minor_version=…)`.
  - **Prueba manual con la red real** (marcador `slsk`, excluido por defecto como `telegram`): cuenta de prueba,
    buscar algo común y descargar un archivo pequeño; desde otro PC o con Nicotine+, explorar al usuario de
    tgshare, ver la carpeta de Telegram y descargar un archivo de ella (que se baje de Telegram y llegue entero).
    Anotar el resultado aquí.
  - Reconstruir el instalador de Windows (`packaging\windows\build.ps1`) y comprobar que arranca e inicia sesión en
    Soulseek.

---

## 9. Lista de comprobación de seguridad y privacidad
- [x] El teléfono, el id y el @usuario de Telegram nunca salen del PC (revisar todos los mensajes de la sección 6). — *Revisado 2026-12-17:* el protocolo solo lleva el nombre tgshare, títulos/alias de chat y `files.id` locales (`key` = id de documento, no personal); `tests/test_security.py::test_no_telegram_data_goes_over_the_network` espía todo el tráfico (WS y TCP) y comprueba que no salen teléfono, api_hash, 2FA ni ids de chat.
- [x] `telegram.session`, `api_hash` y contraseñas nunca en logs (filtro de logging que oculte esas claves). — *Revisado:* `common/logfilter.py` (compartido; ahora cubre JSON y valores con espacios) se aplica en cliente **y hub**; websockets/telethon no bajan de INFO/WARNING aunque se pida DEBUG (antes `tgshare-hub -v` volcaba el login con la contraseña). `config.toml` se guarda con permisos 600 (POSIX).
- [x] Peers solo piden por `files.id` validado contra chats compartidos (6.2). — *Revisado:* `uploads._handle_xfer` valida `files.id` contra `get_shared_file` (`test_uploads`).
- [x] Nombres remotos saneados y destino confinado a `download_dir` (7.6). — *Revisado:* `confine`/`safe_filename` (`test_names`, `test_downloads`). Añadido: la descarga falla con `disk_full` si el tamaño anunciado por el otro extremo no cabe en disco.
- [x] `MAX_FRAME` en peer, `max_size` en el hub, timeouts en todas las lecturas de red. — *Revisado:* añadido timeout al `drain()` del relé (un extremo que no lee dejaba el par colgado); el resto ya tenía timeout (HELLO, XFER, RESPONSE, READ, DRAIN, login del hub).
- [x] Tokens de conexión ligados a (A, B) y con caducidad; `hello` con token desconocido → cerrar. — *Revisado* (`test_peers`: un solo uso, caducado, hello desconocido).
- [x] Hub: argon2id, rate limits, sin guardar búsquedas ni IPs en disco. — *Revisado:* `test_security::test_hub_keeps_no_ips_or_searches_on_disk` (ni la BD ni los logs INFO contienen IP ni búsquedas); argon2id en `test_hub_login`; límites en `test_ratelimit`.
- [ ] La conexión con el hub va cifrada (WSS). *(Falta comprobarlo de extremo a extremo con Caddy y un dominio.)*
- [x] Las transferencias entre peers van cifradas (Fase 10): `common/secure.py`, comprobado en los tres modos de
  conexión (directo, inverso y relé) con un espía que verifica que el contenido del archivo no aparece en la red.

## 10. Riesgos (decírselo al usuario en el README y en el asistente)
1. **Cuenta de Telegram:** la app actúa como cliente no oficial (userbot) y descarga en nombre de desconocidos.
   Un uso intensivo puede provocar límites o el bloqueo de la cuenta. Mitigación: límite diario, respetar
   FloodWait, 1 indexado a la vez, recomendar una cuenta secundaria.
2. **Derechos de autor y privacidad:** compartir contenido de grupos privados con extraños puede violar la
   confianza de sus miembros y derechos de terceros. Cada usuario es responsable de lo que comparte. Los chats con
   contenido protegido se excluyen siempre.
3. **Quien opere el hub:** conoce el token de cada conexión (sal del canal cifrado). Desde 10.4 no puede
   suplantar a un usuario que ya conozcas (no tiene su clave de identidad); solo podría engañar en el *primer*
   contacto con alguien nuevo. El relay solo ve bytes cifrados. Mitigación: comparar huellas de viva voz.
4. **`api_id`:** cada usuario usa el suyo (lo pide el asistente). No incluir uno en el ejecutable.
5. **Escala (medida, Fase 9):** carpetas locales y chat probados con `tests/load/local_scale.py` y
   `tests/load/chat_load.py` (ver registro de cambios). Límites conocidos: «Explorar» muestra como máximo 500 000
   archivos por usuario (listado en varias partes; si hay más se avisa en pantalla) y una sala admite 1000 usuarios.
   Repartir búsquedas a todos los conectados vale para cientos o pocos miles de usuarios. Si se
   supera, hará falta otra arquitectura (supernodos o un índice distribuido): revisar con Opus.
6. **Red Soulseek (Fase 11):** lo compartido allí, **incluidos los canales y grupos de Telegram**, es público para
   cualquier usuario de Soulseek y viaja **sin cifrar**. La demanda de una red pública gasta más cuota de Telegram
   (límite diario y cuenta secundaria muy recomendados). El servidor de Soulseek no es nuestro: su administrador
   puede bloquear la cuenta o el cliente. Compartir contenido con derechos de autor sigue siendo responsabilidad de
   cada usuario.

## 11. Convenciones
- `asyncio` en todo; nada bloqueante en el loop (disco pesado o hash → `asyncio.to_thread`).
- Anotaciones de tipo, `ruff` limpio, `logging` (nunca `print` fuera de la CLI).
- Tests: puertos con `port=0`, carpetas con `tmp_path`, sin red externa. El hub y los clientes de prueba, en proceso.
- Mensajes de la UI en español.

## 12. Prototipo v0 (qué aprovechar)
*(Borrado en la tarea 5.5. Sigue recuperable con git: `git show c1a1bd0:node.py`, etc.)*
- `node.py`: `send/recv` → `common/framing.py`; la lógica de reanudación con `.part` de `download()` → `downloads.py`.
- `tg.py`: la idea de clave `tg-<document.id>` e indexar solo metadatos (se mantienen).
- `test_local.py`: el patrón de test con varios nodos en localhost → `tests/test_e2e.py`.
- La búsqueda por inundación y la tabla de peers **se abandonan** (D1). Plan antiguo: `docs/PLAN_v0.md`.

## Referencias
- Protocolo Soulseek (colas, conexiones indirectas): <https://nicotine-plus.org/doc/SLSKPROTOCOL.html>
- Telethon: <https://docs.telethon.dev/> · Descarga en MTProto (alineado de offsets): <https://core.telegram.org/api/files>
- PyGObject: <https://pygobject.gnome.org> · libadwaita: <https://gnome.pages.gitlab.gnome.org/libadwaita/doc/> · FTS5: <https://www.sqlite.org/fts5.html>

---

## Registro de cambios
- 2026-12-17 — Prototipo v0: índice SQLite, nodo P2P por inundación, indexador Telethon sin probar. `test_local.py` pasa.
- 2026-12-17 — Plan v1 (Opus): rediseño a hub + P2P + relay, GUI PySide6, selección de chats, índice virtual con FTS5. Plan anterior en `docs/PLAN_v0.md`.
- 2026-12-17 — Fase 0 completa (0.1–0.3). Estructura de `tgshare/` con docstrings, `pyproject.toml` (setuptools, `.venv` local), `framing.py` (`MAX_FRAME`, `FrameTooLarge`; recv comprueba la longitud antes de leer el cuerpo), `config.py` + `logs.py` (nuevo archivo no previsto en la sección 4; incluye `SecretFilter` para la lista de seguridad), `names.py` (+ `confine()` anti path traversal), `protocol.py` (dataclass por mensaje, `parse_hub`/`parse_peer`, `RelayHello` sin campo `t` según 6.3). `pip install -e .[dev,gui,hub]` OK en Python 3.14 (PySide6 6.12, Telethon 1.46, cryptg 0.6); 97 tests pasan, `ruff` limpio. El prototipo v0 (`index.py`, `node.py`, `tg.py`, `test_local.py`) sigue en la raíz, excluido de ruff y de pytest hasta la tarea 5.5.
- 2026-12-17 — Fase 1 (1.1–1.3 hechas; **1.4 pendiente solo de la prueba con cuenta real**). `source.py` (interfaz, excepciones, `KINDS`), `fake_source.py` (+ `make_file`, `fake_content`, `simulate_new_file/deleted`, `mark_gone`), `telethon_source.py` (login sin consola, caché de entidades con `get_dialogs()`, `iter_files` por filtro del servidor, `open_stream` con alineado ya implementado vía `drop_prefix`; la tarea 3.1 sigue pendiente de su test con los offsets 0, 1, REQ-1, REQ y REQ+7), `db.py` (esquema 5.1 completo con migraciones por `schema_version`, `upsert_chats`, `set_shared`, `shared_chat_ids`; `ProtectedChat`/`UnknownChat`), `cli.py` (`tg-login`, `chats`, `share`, `unshare`, `--data-dir`). 139 tests pasan, `ruff` limpio. Decisiones menores: (a) `TelethonSource` emite `on_new_file`/`on_deleted` de **todos** los chats; el filtrado por chats compartidos se hace en `live_sync` (2.3); (b) `upsert_chats` conserva shared/alias/types, pone `available=0` a los que ya no salen y des-comparte un chat que pasa a protegido; (c) `chats` refresca desde Telegram, `share`/`unshare` solo usan la BD local (el chat debe haber salido antes en `tgshare chats`). **Pendiente manual para cerrar 1.4:** `tgshare tg-login` con cuenta real (con 2FA), `tgshare chats`, comprobar el listado y que `share` rechaza un chat protegido; después `pytest -m telegram` y anotar aquí el resultado.
- 2026-12-17 — Fase 2 (2.1–2.3 hechas; **2.4 pendiente solo de la prueba con cuenta real**; sigue pendiente también la de 1.4, de la que depende). Nuevo: `events.py` (`EventBus`, `IndexProgress/IndexDone/IndexPaused/SharesChanged`), `search_query.py`, `shares/indexer.py` (lotes de 500 en una transacción con filas+FTS+punto de control, 1 chat a la vez, FloodWait → `IndexPaused` + espera + reanudar), `shares/live_sync.py`, `shares/tree.py` (`build_items`, `build_tree`, `totals`, `ShareTree` con caché invalidable por `SharesChanged`), `shares/export.py` (CSV con `utf-8-sig` y JSON), y en `db.py`: `transaction()` (lock + rollback en error/cancelación), `add_files`, `mark_deleted`, `search_files`, `shared_files`, `get_shared_file`, checkpoints. CLI: `index [chat_id]`, `tree`, `find`, `export [--format]`. 189 tests pasan, `ruff` limpio; el test de 10.000 archivos cancelado a mitad y relanzado da 10.000 filas sin duplicados y con FTS coherente. **Correcciones al plan:** (a) 7.4: la puntuación dentro de una palabra separa términos (si no, `tema.mp3` no se encontraba); (b) 7.1: nueva excepción `FloodWait`. **Decisiones:** (c) alias o título forman parte del texto indexado en FTS (`folder`), así que cambiarlos reindexa en FTS las filas del chat (la tabla es sin contenido y el borrado exige los mismos valores); (d) búsqueda y árbol solo muestran archivos cuyo tipo esté en `chats.types` (reducir tipos oculta, no borra); (e) duplicados de nombre: el que llegó después (menor `files.id` gana) recibe ` (msg_id)`, así añadir archivos nunca renombra los existentes; (f) `chat_id=None` en borrados solo afecta a chats `group` (grupos básicos). **Pendiente manual para cerrar 2.4:** con cuenta real, `tgshare share` + `tgshare index` en un grupo de prueba propio, `tgshare tree`, `tgshare find`, `tgshare export` y anotar el resultado aquí.
- 2026-12-17 — Fase 3 (3.1 y 3.2 hechas; **3.3 pendiente solo de la prueba con cuenta real**, igual que 1.4 y 2.4). 3.1: `tests/test_stream_alignment.py` prueba el `open_stream` real de `TelethonSource` con un cliente falso que exige offsets alineados (0, 1, REQ-1, REQ, REQ+7, …, tamaño), que se vuelve a pedir el mensaje en cada apertura y `FileGone`. 3.2: `transfers/cache.py` (`FileCache`: `<key>` completo + `<key>.sha256`, `<key>.part` mientras se escribe; LRU por mtime que se toca al leer; `Lease` impide expulsar lo que se está leyendo; un solo escritor por clave; no cachea archivos mayores que el límite; `cleanup()` al arrancar borra `.part` y hashes huérfanos; las claves se validan con `^tg-[dp]\d+$`). 3.3: `transfers/streamer.py` (`Streamer.read(row, offset)`: caché → disco; si no y offset 0 → Telegram + escritura a caché; offset>0 → solo streaming; el segundo lector simultáneo hace streaming propio; si Telegram entrega otro tamaño no se cachea; si falla la escritura en disco se sigue sirviendo; `FileGone` marca el archivo como borrado en la BD y emite `SharesChanged`), `db.get_file()` y CLI `tgshare fetch <files.id> <destino>` (reanuda desde `dest.part`, imprime sha256). 232 tests pasan, `ruff` limpio. **Notas para fases siguientes:** (a) `Streamer.read` es un generador asíncrono: hay que consumirlo con `contextlib.aclosing` (en 5.2 `uploads.py`), si no la descarga parcial a caché queda abierta hasta que lo cierre el GC; (b) el límite diario de bajada desde Telegram (7.7) **no** está en el streamer: se aplicará en `uploads.py` (5.2), que puede contar los bytes que salen de `open_stream` (las lecturas desde caché no cuentan); (c) la limpieza de la caché es síncrona (solo recorre un directorio) para evitar carreras con los lectores. **Pendiente manual para cerrar 3.3:** con cuenta real, `tgshare fetch <id> <destino>` de un archivo de más de 50 MB, Ctrl+C a la mitad, repetir el comando (debe decir «Reanudando…»), y comparar tamaño y sha256 con la descarga de Telegram Desktop; después, `tgshare fetch` otra vez a otro destino debe servirse de la caché (instantáneo). Anotar el resultado aquí.
- 2026-12-17 — Fase 4 completa (4.1–4.5). Hub: `hub/config.py` (nuevo, `HubConfig`), `users.py` (argon2id en `to_thread`, nombre `[A-Za-z0-9_.-]{3,24}`, usuario inexistente iguala tiempos con un hash ficticio), `ratelimit.py` (token bucket; búsquedas 1/2 s, browse 1/5 s, connect 5/s, general 50/s, reincidencia → desconexión), `server.py` (sesión única, cola de salida por sesión, watchdog de inactividad, tokens de search/browse/connect con caducidad de 60 s, IP real vía `X-Forwarded-For` solo si la conexión viene de `trusted_proxy`, usando el último elemento), `relay.py` (empareja por `tok` y rol D/U, el hub autoriza el token al enviar `relay_in` y vale para un solo par, límite de bytes/s compartido por par, máx. de pares, espera de 15 s al segundo extremo, corte por inactividad de 300 s, solo contadores), `main.py` (`tgshare-hub`, flags + TOML). Cliente: `net/hub_client.py` (`HubClient`: login, reconexión con espera 1, 2, 4… máx. 60 s —no reintenta si el login es rechazado—, ping cada 30 s y corte tras 90 s sin oír nada, responde `search_in` con el índice local usando las mismas rutas que el árbol y `browse_in` con el listado empaquetado —recortado si pasa de 4 MiB—, valida y descomprime con tope los listados ajenos, ignora usuarios de `ignored_users`, envía `status` al conectar y al cambiar el índice, `on_message()` para que el conector de la fase 5 reciba `connect_info`/`reverse_in`/`relay_in`), eventos `HubStatus/HubError/SearchResults/BrowseResult`, `ShareTree.item_by_id`, `db.list_ignored/set_ignored`. Protocolo: `tok` 1–64 y nombres ≤24 validados en `protocol.py`; búsqueda vacía rechazada. 312 tests pasan (hub y clientes en proceso, `ruff` limpio); los 4 criterios de 4.5 están en `test_hub_client.py::test_acceptance_search_browse_login_ratelimit` y `test_wrong_password_is_rejected`. **Correcciones/decisiones:** (a) `max_size` del WebSocket = 4 MiB + 64 KiB, no 4 MiB exactos, para que quepa un `data` de 4 MiB con su JSON; (b) `reverse`/`relay` solo los acepta el que hizo `connect`; (c) el hub añade los `error` `bad_token`, `bad_target`, `no_listener`, `protocol`; (d) al desconectar a un cliente maleducado el hub descarta su cola y corta a los 2 s aunque no lea (esperar el cierre limpio colgaba la sesión); (e) hay `ping`/`pong` en ambos sentidos a nivel de aplicación y se desactivan los de WebSocket (`ping_interval=None`). **Pendiente para producción:** TLS lo termina Caddy (Fase 8.2); aún no hay comando para banear usuarios fuera de `UserStore.set_banned`.
- 2026-12-17 — **Decisión del usuario sobre la GUI:** la Fase 6 se hará con **GTK4 + libadwaita (PyGObject)** para Linux y Windows, no con PySide6 (D5 reescrita arriba). Afecta a las tareas 6.x, a 8.1 (empaquetado) y al grupo `gui` de `pyproject.toml` (hoy aún lista PySide6 y qasync; cambiarlo al empezar la Fase 6, y valorar cómo se instala GTK en Windows: MSYS2/gvsbuild, no `pip`). El núcleo no cambia.
- 2026-12-17 — Fase 5 completa (5.1–5.5). **5.1** `net/peer_listener.py` (`PeerListener`: registro de avisos del hub con caducidad de 60 s, `handle_connection` valida `hello` —versión, token y usuario— y entrega la conexión a la capa de subidas o, en modo inverso, a la descarga que esperaba; sirve igual para el listener TCP y para conexiones abiertas hacia el relay) y `net/connector.py` (`Connector.connect(user, modes)` → `PeerConn(reader, writer, mode)`: directa si el puerto anunciado es >0, inversa si nosotros escuchamos, relay; atiende `connect_in`/`reverse_in`/`relay_in`; falla rápido si el relay está desactivado). **5.2** `transfers/uploads.py` (`UploadManager.serve`: ignorados, validación de id contra lo visible, cola FIFO con huecos globales y 1 por usuario, expiración a los 180 s, límite diario persistido en `meta` como `tg_bytes:<fecha UTC>` y contado con el nuevo `Streamer.on_telegram_bytes` —lo servido desde caché no gasta cuota—, límite de velocidad, `slots_free()`/`queue_len()` para el hub, eventos `TransferUpdate` y `DailyLimitReached`) y `transfers/throttle.py`. **5.3** `transfers/downloads.py` (`DownloadManager`: enqueue con ruta confinada y nombre único, hueco local solo mientras se conecta/transfiere, `queued_remote` con reintento, reanudación desde el tamaño real del `.part`, verificación de tamaño y sha256, pausa/reanudar/cancelar, persistencia en `downloads`, `wait()` para tests/CLI) y en `db.py`: `add/get/list/update_download`, `find_active_download`, `local_path_taken`. **5.4** `net/upnp.py` (`UpnpMapper`: descubre IGD con `async-upnp-client`, concesión de 1 h con caída a permanente, renovación a mitad de concesión, cierra el mapeo al salir, nunca lanza; estados `upnp|failed|disabled|no_listener`; **no** afirma «puerto abierto: sí» porque no es verificable desde dentro). **5.5** borrados `index.py`, `node.py`, `tg.py`, `test_local.py` y su exclusión de ruff. 363 tests pasan, `ruff` limpio. Aceptación: modos directa/inversa/relay en `test_peers.py` (inversa = U anuncia un puerto sin nadie; relay = ambos con `port=0`); `max_uploads=1` con dos descargadores en `test_uploads.py::test_one_slot…` y `test_downloads.py::test_second_downloader…` (queued pos=1 y termina después); extremo a extremo hub + 2 clientes con fake en `test_downloads.py::test_acceptance_search_download_cut_at_40_percent_resume` (buscar → 5 MB → corte al 40 % → reanuda desde el offset → bytes y sha256 idénticos) y `test_request_for_an_id_of_an_unshared_chat_is_denied`. **Cambios y decisiones:** (a) el hub envía `connect_in` a U **antes** que `connect_info` a D y U tolera hasta 3 s de retraso del aviso; (b) un usuario con una subida activa que pide otra queda en cola (1 por usuario); (c) tras `denied` la descarga falla de inmediato, pero un corte de red se reintenta solo (`max_attempts`); (d) `tests/nodeutil.py` monta un nodo completo en proceso: **no existe todavía `client/core.py` (`App`)**: lo necesitará la GUI y debe hacer ese mismo montaje (listener → hub client con `peer_port` → conector → subidas/descargas → UPnP con ese puerto); (e) aviso para `App`: llamar a `UploadManager.load_usage()` al arrancar y a `FileCache.cleanup()`. **Pendiente manual (necesita red real):** UPnP contra un router de verdad, y las pruebas con cuenta de Telegram de 1.4, 2.4 y 3.3.
- 2026-12-17 — **Fase 6 escrita, SIN verificar en pantalla** (6.1–6.8 quedan sin marcar). En esta máquina (Windows 11, Python 3.14) no hay GTK4/libadwaita/PyGObject y `pip` no puede construirlo, así que la GUI solo se ha comprobado con `compileall` y ruff; el arranque sin GTK imprime cómo instalarlo (exit 2). Hecho y **probado** (377 tests, ruff limpio): `core.App` (`client/core.py`, mismo cableado que `tests/nodeutil.py` + login de Telegram, UPnP, ajustes en caliente, `connect_hub`/`disconnect_hub`; `tests/test_core.py`: 2 instancias contra un hub en proceso eligen chats, indexan, buscan y descargan), eventos nuevos `TelegramStatus` y `PortStatus`, y la lógica de la GUI sin GTK (`gui/models.py`, `bridge.py`, `context.py`; `tests/test_gui_models.py`). Escrito y **sin ejecutar**: `gui/{app,main_window,wizard,chat_selector,shared_tab,search_tab,browse_tab,transfers_tab,settings_dialog,widgets,tray}.py` (GTK ≥ 4.10, libadwaita ≥ 1.4; `Adw.MessageDialog`/`PreferencesWindow` están deprecados en libadwaita 1.6 pero funcionan). Decisiones: el núcleo va en un hilo asyncio y la GUI recibe los eventos por `GLib.idle_add` (en vez de `GLibEventLoopPolicy`); la contraseña de la cuenta tgshare no se guarda, así que en cada arranque se pide en el asistente (pendiente: guardarla en el llavero del sistema con `keyring`); aviso de grupo privado = primera vez que se marca un grupo/supergrupo, recordado en `meta.private_warning_seen`; `pyproject.toml`: `gui = PyGObject`, nuevo extra `tray` (pystray + Pillow), E501 ignorado en `gui/`. **Pendiente para cerrar la fase:** instalar GTK (Linux: paquetes `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1`; Windows: MSYS2 UCRT64 o gvsbuild), ejecutar `tgshare-gui --data-dir A` y `--data-dir B` contra un hub local y la prueba de aceptación de la fase; es probable que haya errores de la API de GTK que solo salgan al ejecutar.
- 2026-12-17 — **GTK instalado y GUI ejecutada por primera vez.** MSYS2 (`winget install MSYS2.MSYS2`) + `pacman -S mingw-w64-ucrt-x86_64-{gtk4,libadwaita,python,python-gobject,python-pip,python-aiosqlite,python-cryptography,python-platformdirs,python-tomli-w,python-websockets}` (GTK 4.24, libadwaita 1.10); venv `python -m venv --system-site-packages` con el Python de `C:\msys64\ucrt64` y `pip install telethon async-upnp-client pyaes rsa`. Nuevo `tests/gui_smoke.py` (manual): hub local + núcleo «alicia» + GUI de «bruno»: buscar, descargar (llega a `done` y el archivo está en disco), explorar y abrir selector/ajustes/asistente → 7/7 correctas. Error real encontrado y corregido: en las tablas-árbol las columnas que no son la primera recibían un `TreeListRow` (`widgets.py`). **Fase 6 sigue sin marcar:** falta la revisión visual y las partes interactivas (asistente con Telegram real, clics, bandeja `pystray`), que no se pueden comprobar desde aquí.
- 2026-12-17 — Fase 7 (7.1–7.3). **7.1** `--data-dir` ya existía en CLI y GUI; `core.App` reintenta la conexión con Telegram con espera creciente (5 s → 120 s, `tg_retry`) cuando está `offline`, y al conectar hace un reindexado incremental; el hub ya se reconectaba (`HubClient`, Fase 4) y el listener es un `asyncio.Server` local que no se cae solo (no se añadió supervisor: si hiciera falta, reiniciar la app). **7.2** `TgChat.migrated_to` (Telethon: `utils.get_peer_id(PeerChannel(e.migrated_to.channel_id))`), `Database.migrate_chat` e `Indexer.refresh_chats`: el supergrupo hereda shared/alias/types y el grupo viejo deja de compartirse (su índice se conserva; el nuevo se indexa desde cero porque el historial viejo sigue en el id antiguo). Cubierto con el fake; **sin comprobar con Telegram real** (qué dialogs devuelve Telethon para un grupo migrado). **7.3** `tests/load/hub_load.py` (500 clientes, 1 búsqueda cada uno repartida en 20 s, 10 % responde): la primera medición dio **p95 ≈ 22 s** porque el hub serializaba cada `search_in` una vez por destinatario; ahora se serializa una vez y se difunde el JSON (`Session.send` acepta `str`) → **p95 ≈ 1,9 s al primer resultado y ≈ 2,4 s al último** (máx. 2,7 s). Ojo: generador y hub comparten proceso y hilo, así que es una cota pesimista; con argon2 real el registro de 500 usuarios tarda bastante más (`--real-argon2`). 380 tests, ruff limpio.
- 2026-12-17 — Fase 8 escrita; **8.1 y 8.2 sin marcar** porque falta verificar la mitad. **Windows (verificado):** `packaging/windows/build.ps1` + `tgshare.spec` (PyInstaller con el Python de MSYS2 UCRT64) + `tgshare.iss` (Inno Setup) → `dist/tgshare-0.1.0-win64.zip` (57 MB) y `tgshare-setup-0.1.0.exe` (43 MB). Comprobado: el instalador se instala sin administrador, `tgshare.exe` arranca con `PATH` reducido a `System32` (sin MSYS ni Python), muestra la ventana y el asistente con libadwaita, y desinstala. Los hooks de PyInstaller no incluían `Gtk-4.0`, así que el spec añade a mano typelibs, DLL, iconos Adwaita y cargadores de imágenes. **No** se probó en un Windows realmente limpio (esta máquina tiene Python y MSYS2) ni se firma el ejecutable (SmartScreen avisará). **Linux (sin verificar, no hay Linux/WSL aquí):** `packaging/linux/io.github.tgshare.{yaml,desktop,metainfo.xml}` — Flatpak sobre el runtime GNOME 48; solo se validó que el YAML y el XML parsean. Sin bandeja en el Flatpak. **Hub (8.2, sin construir, no hay Docker aquí):** `deploy/Dockerfile.hub` (solo `common/` y `hub/` + websockets, aiosqlite, argon2-cffi; se comprobó que el hub arranca con una copia reducida del paquete y los mismos argumentos), `Caddyfile`, `docker-compose.yml` (Caddy en 172.28.0.10 = `--trusted-proxy`, relé en 8766) y `.env.example`. `README.md` nuevo: riesgos de la sección 10, aviso de P2P en claro, instalación de cliente y hub. `app.py` ahora imprime el error real cuando falla `import gi`. Casilla de seguridad «WSS + avisar de P2P en claro»: el aviso está en el README; WSS depende del despliegue con Caddy (sin probar).
- 2026-12-17 — Revisión de la lista de seguridad (sección 9): 7 de 8 casillas marcadas, con 407 tests y `ruff` limpio. Huecos reales encontrados y corregidos: (1) el filtro de secretos solo existía en el cliente y no entendía JSON → ahora `common/logfilter.py` en cliente y hub, y `tgshare-hub -v` ya no vuelca contraseñas; (2) `drain()` del relé sin timeout; (3) sin comprobar el espacio en disco ante un `ready.size` malicioso (`disk_full`); (4) el cliente aceptaba `ws://` hacia un hub remoto, enviando la contraseña en claro → `core.check_hub_url` exige `wss://` salvo localhost/red local (`InsecureHubUrl`); (5) `config.toml` (api_hash) con permisos 600. **Sigue sin marcar:** WSS de extremo a extremo (el cliente ya lo exige, pero el despliegue con Caddy no se ha probado). Pendiente además: el archivo de sesión de Telethon queda con los permisos por defecto (contiene acceso a la cuenta) y la contraseña de tgshare vive en memoria mientras la app está abierta.
- 2026-12-17 — **Fase 9 (9.1–9.4)**, 450 tests y `ruff` limpio; GUI comprobada con `tests/gui_smoke.py` (9/9: Telegram + carpeta local, descarga, árbol, sala + mensaje privado, lista de deseos). Cambios de esquema (migración 2): `chats.path`, `files.path/subdir/mtime`, `downloads.key/alts`, tablas `wishes` y `wish_seen`. Nueva interfaz: pestañas «Deseos» y «Chat»; «Elegir chats» gana «Añadir carpeta…/Quitar carpeta»; menú de resultados con «Mensaje privado» y fuentes de reserva automáticas. Cambios de producto pedidos por el usuario: *«quiero que funcione como SoulseekQt»* → los usuarios **no montan servidor**; el hub es la «centralita» de la red (como el servidor de Soulseek) y el cliente trae `DEFAULT_HUB_URL` (hoy vacía: el asistente pide la dirección, en «Avanzado» cuando haya una por defecto); README reescrito en ese sentido; `ws://` también admitido hacia direcciones de Tailscale (100.64.0.0/10). Se descartó (decisión del usuario) una red sin servidor (DHT/gossip). Corregido de paso: darse de baja de un evento dos veces fallaba. Sin probar: carpetas locales con volúmenes de decenas de miles de archivos (el escaneo va en un hilo, pero `sync_local_files` es una sola transacción), y el chat con muchos usuarios.
- 2026-12-17 — **Rediseño visual «papel» importado** (`docs/tgshare/tgshare`): `gui/style.py` genera el CSS de GTK desde los tokens (claro/oscuro según `Adw.StyleManager`) y lo carga en `activate()`; indicadores de Hub y Telegram como píldoras con punto de color en la cabecera (`StatusPill`); el pie solo conserva puerto y archivos. Corregido además que la barra de estado salía «desconectado» si los eventos llegaban antes de crear la ventana (`MainWindow._sync_initial`). Pendiente del diseño: filas de transferencia con icono por estado, burbujas de chat, asistente «Paso N de 5». Sin cambios de comportamiento; 450 tests y smoke 9/9.
- 2026-12-17 — **Rediseño visual completado**: Transferencias con icono + color + texto por estado y barra de progreso con porcentaje (`models.STATE_STYLE`); chat con burbujas (propias a la derecha en `accent-soft`, ajenas a la izquierda, líneas del sistema centradas, avatar con inicial y hora; `Conversation.msgs` además de `lines`); asistente con «Paso N de 5». Capturas regeneradas; smoke 9/9.
- 2026-12-17 — **Fase 10 (10.1–10.3): cifrado entre usuarios.** `common/secure.py` (X25519 + HKDF + ChaCha20-Poly1305, dependencia nueva `cryptography>=42`); el canal se abre antes del `hello` en directo, inverso y relé; el hub pasa a tokens de 128 bits; 464 tests y `ruff` limpio. **Incompatible con versiones anteriores** (a propósito, sin modo en claro). Límite: el operador del hub conoce el token (10.4 pendiente: claves de identidad). Los **paquetes** (PyInstaller/Flatpak) deben incluir `cryptography`: en MSYS2 ya está (`mingw-w64-ucrt-x86_64-python-cryptography`); en el Flatpak hay que añadirlo al manifiesto — **sin probar aquí**.
- 2026-12-17 — **Tarea 10.4: identidad por usuario.** `client/identity.py` (Ed25519), `client/net/peer_auth.py` (firma/verificación con el `binding` del canal, TOFU en `peer_keys`, BD v3), mensaje `auth` y campos `id`/`sig` en `hello`; el listener verifica antes de gastar el token y el conector verifica al aceptador; descargas fallan con «posible suplantación» y la GUI muestra aviso + huellas en Ajustes → Usuarios. 473 tests (9 nuevos, incluido extremo a extremo con cambio de clave) y `ruff` limpio. Sigue sin proteger el primer contacto (comparar huellas) ni la pérdida de `identity.key`. Hace falta que los dos extremos tengan esta versión.
- 2026-12-17 — **Pruebas a escala** (Windows 11, SSD, hub y clientes en el mismo proceso, cifras pesimistas). **Carpeta local, 50 000 archivos:** 1.er indexado 13 s, reindexado sin cambios 4 s, con 1 % de cambios 8 s, búsqueda FTS 2 ms (p95 6 ms), árbol 0,1 s, listado de «Explorar» 1,6 MiB (cabe), BD 31 MiB, pico 184 MiB. **200 000 archivos:** 72 s / 18 s / 29 s, búsqueda 9 ms (p95 25 ms), árbol 0,6 s, BD 123 MiB, pico 562 MiB. **Hallazgo 1:** a partir de ~125 000 archivos «Explorar» recortaba el listado a la mitad *en silencio* (tope de 4 MB) → ahora `browse_data` lleva `total` y la pestaña avisa «solo se muestran N de M». Sigue sin existir paginación (límite documentado). **Chat, 1000 usuarios entrando a la vez en una sala:** el hub se quedaba **47 s** sin atender (335 000+ avisos de presencia sueltos, N²) y otros 45 s al salir todos → las salas con más de 25 miembros agrupan entradas/salidas en un mensaje `room_delta` cada 0,3 s (en las pequeñas todo sigue instantáneo): ahora **1,8 s** al entrar y **0,2 s** al salir; 40 mensajes a 1000 miembros = 40 000 entregas correctas con latencia mediana 0,26 s. Nuevos: `room_delta`, `BrowseData.total`, tests de ambos, scripts de carga; 478 tests y `ruff` limpio. **Sin probar:** disco de red/HDD lento (el escaneo es lo que más cuesta), varias salas grandes a la vez y chat con clientes reales por WSS.
- 2026-12-17 — **«Explorar» paginado.** `browse_data`/`browse_data_in` llevan `part`/`parts` (≤ 8 partes de ≤ 4 MB; por defecto 0/1, compatible con lo anterior); el hub acepta las partes **en orden** y gasta el token con la última; el cliente las acumula (`_browse_acc`) y emite un único `BrowseResult`. `pack_listing_parts` reparte los items sin perder ninguno hasta 500 000 (medido: 200 000 → 2 partes, 0,5 s para empaquetar y 1,6 s para recibir; 700 000 → se envían 500 000 y se avisa del recorte). 480 tests y `ruff` limpio; smoke de la GUI 9/9.
- 2026-12-17 — **Empaquetado de Windows reconstruido tras las fases 10 y 10.4** (`dist\tgshare-0.1.0-win64.zip` 62 MB, `tgshare-setup-0.1.0.exe` 47 MB): incluye `cryptography` 51.0.1; el ejecutable arranca con `PATH` solo de System32, crea `identity.key` y la BD v3 (es decir, el cifrado y la identidad funcionan dentro del paquete). El Flatpak sigue **sin probar** (no hay Linux aquí; el manifiesto ya instala `cryptography`).
- 2026-12-17 — **Decisión del usuario: red Soulseek además del hub** (D10, Fase 11 y riesgo 6). Las dos redes
  conviven; el usuario acepta que lo compartido en Soulseek (también Telegram) sea público y sin cifrar, y que
  tgshare pase a GPL-3.0. Se usará **aioslsk 1.7.3** (revisado su código: permite meter nuestro propio gestor de
  compartidos y de transferencias, y ya filtra las frases excluidas del servidor). Fase escrita por Opus con
  detalle para que la implemente Sonnet; **sin código todavía**. A propuesta del usuario, los archivos de Telegram se
  suben a Soulseek **a la vez que se bajan** de Telegram, por trozos (11.3: adaptador sobre `Streamer` en lugar de
  bajar el archivo entero antes).
- 2026-12-17 — **Tarea 11.0: licencia y dependencia.** `LICENSE` (GPL-3.0 completo), `pyproject.toml` con `license = "GPL-3.0-or-later"` y `aioslsk>=1.7.3,<1.8`; añadida a `tgshare.spec` (`collect_submodules("aioslsk")` + pydantic/mutagen/aiofiles), al manifiesto Flatpak y a `build.ps1`. `.venv`: 480 tests verdes. **Nota para MSYS2 (`E:\tmp\gtkvenv`, Python 3.14):** `pip install aioslsk` falla porque `pydantic-core` no tiene wheel y exige Rust; se resuelve con `pacman -S mingw-w64-ucrt-x86_64-python-pydantic{,-settings} -python-aiofiles -python-mutagen` y luego `pip install --no-deps aioslsk`. `build.ps1` ya hace lo mismo (pacman + `--no-deps`; sin probar la reconstrucción completa, se hará en 11.7).
- 2026-12-17 — **Tarea 11.1: configuración de Soulseek.** `Config` con `slsk_enabled`, `slsk_username`, `slsk_port` (0 = libre; lo elige y guarda `SlskNet` en 11.4), `slsk_server`; la contraseña no se guarda. `logfilter`: `md5hash` pasa a ser clave secreta y el logger `aioslsk` no baja de INFO. Tests en `test_config.py`.
- 2026-12-17 — **Tarea 11.2: `slsk/shares.py` (`DbSharesManager`).** Hecho según el plan, con tres desviaciones: (1) `TgSharedItem` y los items locales heredan de `DbSharedItem` (lleva `file_id`, `key`, `size` y `local_path`; para los locales `get_absolute_path()` es la ruta real de `files.path`, porque `build_items` puede renombrar duplicados y la ruta del árbol ya no coincidiría con la del disco); (2) **aioslsk 1.7.3 calcula el tamaño de cada resultado y de cada listado con `os.path.getsize` y descarta el item si falla** (le pasaría a todos los de Telegram), así que `slsk/shares.py` sustituye `aioslsk.shares.utils.convert_item_to_file_data` por una versión que usa el tamaño de la BD para `TgSharedItem` (idempotente, delega en la original para los locales; **revisar si se sube de versión**); (3) `get_shared_item_cache` usa un diccionario `ruta remota → item` (la versión de aioslsk recorre todos los items en cada petición). La duración sale como atributo 1. `refresh_ignored()` carga los usuarios ignorados (se llama en cada `rebuild`; 11.5 debe llamarlo también al ignorar/dejar de ignorar). **Medido con 200 000 archivos** (`tests/load/slsk_shares_scale.py`, Windows 11): reconstrucción 8,7 s (bloquea el bucle de eventos ese tiempo), pico 680 MiB (79 antes), búsqueda 144 ms, listado completo 2,8 s. 9 tests nuevos en `tests/test_slsk_shares.py`; 491 en total, `ruff` limpio.
- 2026-12-17 — **Tarea 11.3: `slsk/transfers.py`.** `StreamReaderFile` (adaptador `read(n)` sobre `Streamer.read`) y `TgTransferManager._upload_file` (copia de la de aioslsk 1.7.3 con la apertura cambiada; los archivos locales van por `super()`). Errores: `FileGone`/archivo borrado → `FILE_NOT_SHARED` (+ `PeerUploadFailed`); `TelegramUnavailable`/`FloodWait`/`OSError`/límite diario → `FILE_READ_ERROR` (el límite emite `DailyLimitReached`). El límite se comprueba antes (si no está en caché) y por trozo, y **solo cuenta si el trozo salió de Telegram** (uno de la caché nunca corta). `UploadManager` gana `used_now()` y `flush_usage()` (se guarda el contador al terminar cada subida). El constructor es `TgTransferManager(*args_de_aioslsk, db, streamer, uploads, bus)`; lo cablea 11.4. El hash de la copia está en `UPSTREAM_UPLOAD_FILE_SHA256` (test `test_upload_file_copy_matches_upstream`). Pendiente de 11.6: documentar en Ajustes que los huecos de subida de Soulseek (`transfers.limits.upload_slots`) son independientes de los de tgshare. 8 tests en `tests/test_slsk_transfers.py`: el primer byte sale antes de que Telegram entregue el archivo entero, bytes/sha256 idénticos, reanudación con offset 1 MiB+7, 2.ª subida desde caché, límite a mitad, `FileGone`, camino local, adaptador y hash.
- 2026-12-17 — **Login de Telegram por código QR** (pedido por el usuario, como en ChiquiGram). `TelegramSource.qr_login()` (generador asíncrono: emite `tg://login?token=…`, renueva el token al caducar y termina al escanear; `NeedPassword` si hay 2FA); Telethon con `client.qr_login()`; `FakeTelegramSource.qr_refreshes/qr_delay`; `App.qr_login()`. **CLI:** `tgshare tg-login` usa el QR por defecto (dibujado en el terminal con `segno`) y `--phone` mantiene teléfono + código. **GUI:** el asistente gana el paso «qr» (imagen con `segno` → PNG → `Gdk.Texture`), con «Prefiero usar mi teléfono» y «Volver al código QR»; se cancela al salir. Dependencia nueva `segno` (Python puro; añadida a `pyproject`, spec, Flatpak y `build.ps1`). 506 tests y `ruff` limpio; asistente comprobado con GTK real en MSYS2 (el QR se muestra y con 2FA pasa a la contraseña). **Notas:** `tests/gui_smoke.py` completo no se pudo ejecutar porque falta `argon2` en el venv de MSYS2 (no hay paquete pacman ni wheel; ya fallaba antes de este cambio). De ChiquiGram se revisó el listado de archivos: usa `searchChatMessages` con filtro, igual que `iter_messages(filter=…)` aquí, y en foros con temas Telethon ya recorre todos los temas. Ideas sin hacer: mostrar los temas de un foro como subcarpetas, y clasificar como «vídeo» los documentos con mime `video/*` (ChiquiGram detecta vídeos enviados como archivo por mime o extensión; aquí quedan como «documento»).
- 2026-12-17 — **Tarea 11.4: `slsk/mapping.py` y `slsk/net.py` (`SlskNet`).** `mapping.py` (funciones puras): resultado/listado → items `{"net":"slsk","id":<ruta remota>,"path":<con "/" y sin «@@»>,"size","kind","dur","key":""}` (los bloqueados no llegan), y estados de `Transfer` → `queued`/`queued_remote` (si el otro ya nos tiene en cola)/`connecting`/`transferring`/`done`/`failed`/`cancelled`/`paused`. `SlskNet(paths, cfg, db, tree, bus, streamer, uploads, client_factory=None)`: `start(user, password)` (crea los `Settings`; si `slsk_port == 0` elige un puerto libre y lo guarda en `config.toml`; reconexión automática; sin ofuscación; `scan_on_start=False`; huecos de subida = `max_uploads`), `LoginRejected(reason)` si el servidor rechaza el acceso (el cliente se cierra), `stop()`, `search/browse/download/pause/resume/cancel/send_pm/join_room/leave_room/say/list_rooms`. `TgSoulSeekClient` es el `SoulSeekClient` con `DbSharesManager` y `TgTransferManager`; las descargas se guardan en `<data_dir>/slsk/` (`TransferShelveCache`). Puente de eventos con ids `SLSK_ID_BASE + n` y `tok` `slsk:<ticket>` / `slsk:b:<usuario>`; **`net` añadido a 8 eventos** (por defecto `"tgshare"`) y evento nuevo `SlskStatus`. **Hallazgos:** (1) aioslsk guarda los oyentes con **referencia débil**, por eso el puente usa métodos de `SlskNet` y no lambdas; (2) la ruta de descarga la decide el otro extremo, así que `DbSharesManager.calculate_download_path` la sanea (`safe_filename`) y la confina en `download_dir` (probado con `..\..\evil.exe`, `CON`, `a:b*?`); (3) lo que muestra la tabla de descargas de Soulseek (aioslsk) es lo que informa su `TransferProgressEvent`, que solo se emite al cambiar de estado o progresar; la eliminación se notifica como `cancelled`. **Servidor falso de aioslsk (`tests/e2e/`): no probado** (no viene en el wheel; habría que traerlo del repositorio): queda como prueba opcional, junto con la de integración login + búsqueda + descarga entre dos clientes. 12 tests en `tests/test_slsk_net.py`; 518 en total, `ruff` limpio.
- 2026-12-17 — **Tarea 11.5: integración en `core.App`.** `App.slsk`, `connect_slsk(usuario, contraseña)` (guarda `slsk_enabled` y `slsk_username`, nunca la contraseña, y arranca la lista de deseos) y `disconnect_slsk()` (también lo llama `stop()`). `search(q)` devuelve **`list[str]`** (un `tok` por red conectada; falla solo si ninguna responde, así que con el hub caído sigue buscando en Soulseek); `browse`, `send_pm`, `join_room`, `leave_room`, `say` y `list_rooms` aceptan `net="tgshare"|"slsk"`; `download` manda a Soulseek los items con `net == "slsk"` (y comprueba usuarios ignorados), `pause/resume/cancel` enrutan por `did >= SLSK_ID_BASE`; las fuentes alternativas (misma `key`) solo se mezclan entre items de tgshare. **Funciona sin hub** (probado). Lista de deseos: busca en ambas redes, con **≥ 10 s entre búsquedas de Soulseek** (`App.slsk_wish_gap`), y en Soulseek lo «ya visto» se identifica por `slsk:usuario:ruta` (no hay `key`). `status()` añade `"slsk"`; `apply_settings` pide reiniciar si cambian `slsk_port` o `slsk_enabled`, y aplica en caliente huecos/velocidad/carpeta de descargas (`SlskNet.apply_cfg`); `set_ignored` refresca los ignorados de los compartidos de Soulseek (`SlskNet.refresh_ignored`). El `Streamer` real nace al conectar Telegram, después que `SlskNet`, así que se le da un `_LiveStreamer` que lo resuelve al usarlo. `search_tab` acepta la lista de toks (todos a la misma pestaña). **Sin hacer (11.6):** elegir la red en la GUI al explorar/chatear; hoy la GUI solo usa tgshare salvo en la búsqueda. Tests: 4 en `test_core.py` y 1 en `test_wishlist.py` con un `SlskNet` falso; 523 en total, `ruff` limpio.
- 2026-12-17 — **Decisión del usuario: la aplicación se llama ChiquiSeek y su icono es la imagen que aportó** (cabeza con alas y aviones de papel). Cambio **solo de nombre visible**: títulos, asistente, bandeja, instalador de Windows (`ChiquiSeek-setup-*.exe`, accesos directos), `.desktop`/metainfo de Linux y README. **Se conserva** el nombre interno `tgshare` (paquete Python, id de aplicación `io.github.tgshare`, carpeta de datos `%LOCALAPPDATA%\tgshare`, `tgshare.exe`) para no romper sesiones ni instalaciones existentes; se añaden los comandos alias `chiquiseek` y `chiquiseek-gui`. En la GUI, la red del hub se muestra como «ChiquiSeek» (id interno `tgshare`) y la otra como «Soulseek». Iconos: `packaging/icon-source.png` (1024 px) → `make_icons.py` → `icon.png`, `icon.ico`, `icon.svg` (incrusta el PNG) y `tgshare/client/gui/icon_data.py` (bandeja). **Sin hacer:** renombrar de verdad el ejecutable/carpeta de datos (haría falta una migración), y reconstruir/probar el instalador con el icono nuevo.
- 2026-12-17 — **Tarea 11.6: GUI de Soulseek.** Columna «Red» en búsquedas y transferencias; selector de red en Explorar y Chat (salas/privados de Soulseek con clave `slsk:…`); píldora «Soulseek: …» en la cabecera (`SlskStatus`); errores de login traducidos; aviso de riesgos una sola vez (`ask_slsk_warning`, meta `slsk_warning_seen`). Ajustes gana la página «Soulseek» (interruptor, usuario, puerto, contraseña no guardada, Conectar/Desconectar, nota de huecos de subida independientes). El asistente termina en «Tus redes»: hub y/o Soulseek (al menos una). Verificado: 524 tests, `ruff` limpio, y MainWindow/SettingsDialog/Wizard construidos con GTK real. **Sin hacer:** `tests/gui_smoke_slsk.py`, capturas en `docs/ui/` y `docs/UI_WINDOWS.md` (el smoke completo no corre en gtkvenv por falta de `argon2`).
- 2026-12-17 — **Tarea 11.7 (parte automática).** `tests/test_slsk_security.py` (3 tests): lo que `DbSharesManager` publica (rutas remotas y `FileData`, con y sin ruta completa) no contiene ids de chat, `tg://`, teléfono ni nombres de sesión/api_hash; la ruta remota no revela la carpeta local; los ajustes de login de Soulseek solo llevan usuario y contraseña. README: sección «Modo Soulseek» (público, sin cifrar, riesgo legal, GPL). **Pendiente, manual del usuario:** versión menor propia de cliente (pedirla al administrador de Soulseek y ponerla en `login(minor_version=…)`), prueba con la red real y reconstruir el instalador (`packaging\windows\build.ps1`, que también recoge el icono nuevo).
- 2026-12-17 — **Credenciales de Telegram incluidas en el build (como ChiquiGram).** `packaging/make_api_blob.py [local.properties]` (o `TGSHARE_API_ID`/`TGSHARE_API_HASH`) genera `tgshare/client/_api_blob.py` (en `.gitignore`, ofuscado con XOR; un api_hash en un cliente nunca es realmente secreto) y `build.ps1 -ApiFrom <fichero>` lo invoca. `load_config` rellena `api_id/api_hash` con él solo si faltan, así que el asistente salta el paso de credenciales y empieza en el QR; las credenciales propias del usuario mandan; sin blob, todo como antes. Contrapartida: todas las instalaciones comparten el `api_id` (Telegram lo limita por aplicación). 3 tests en `tests/test_builtin_api.py`.
