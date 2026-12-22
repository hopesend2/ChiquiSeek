# Arquitectura de ChiquiSeek (tgshare)

Estado actual del código. El plan original, con partes que ya no existen (hub, protocolo propio, cifrado entre
usuarios), está en [historico/PLAN-v1.md](historico/PLAN-v1.md).

ChiquiSeek comparte en la red **Soulseek** los archivos de tus chats de Telegram y de carpetas locales. Una subida
a otro usuario lee el archivo de Telegram (o de la caché) a la vez que lo envía.

## Piezas principales

- **`App`** (`client/core.py`) crea y conecta los servicios. No depende de ningún toolkit gráfico.
- **`EventBus`** (`client/events.py`): el núcleo emite eventos y la interfaz se suscribe.
- La **GUI** (GTK4 + libadwaita) vive en el hilo principal y el núcleo en un hilo asyncio propio; el puente
  (`gui/bridge.py`) pasa corrutinas y eventos de un hilo a otro. Los eventos de transferencias se agrupan.
- Todo es `asyncio`; el trabajo pesado de disco o de hash va a `asyncio.to_thread`. Las tareas en segundo plano
  se lanzan con `common/tasks.spawn()` (referencia fuerte y errores al log).

## Módulos de `tgshare/client`

| Módulo | Papel |
|---|---|
| `core.py` | `App`: arranque, estado de Telegram (`tg_state`), reintentos de conexión, ajustes en caliente |
| `config.py` | `config.toml` (validado al cargar) y rutas de datos (`Paths`) |
| `builtin_api.py` | credenciales de Telegram incluidas en el build (opcional); no se guardan en `config.toml` |
| `db.py` | esquema, migraciones y consultas (aiosqlite, FTS5) |
| `events.py` | `EventBus` y eventos |
| `search_query.py` | texto del usuario → consulta FTS5 segura |
| `logs.py`, `trace.py` | logging por áreas con filtro de secretos; trazado de métodos (solo con `--debug`) |
| `cli.py` | comandos sin GUI (`tg-login`, `chats`, `share`, `unshare`…) |
| `qr.py` | códigos QR para el inicio de sesión de Telegram |
| `telegram/` | `source.py` (interfaz `TelegramSource`, excepciones), `telethon_source.py` (real), `fake_source.py` (tests) |
| `shares/` | `indexer.py` (chats), `local_indexer.py` (carpetas locales), `live_sync.py` (altas y bajas en vivo), `tree.py` (árbol virtual), `export.py` |
| `transfers/` | `cache.py` (caché LRU en disco), `streamer.py` (caché o Telegram), `uploads.py` (límite diario de Telegram) |
| `slsk/` | red Soulseek sobre aioslsk: `net.py` (`SlskNet`), `shares.py` (compartidos desde la BD), `transfers.py` (subidas desde Telegram), `mapping.py`, `_compat.py` (parches de aioslsk) |
| `gui/` | `app.py`, `main_window.py`, pestañas (`search_tab`, `browse_tab`, `shared_tab`, `transfers_tab`, `chat_tab`, `wishlist_tab`), `wizard.py`, `settings_dialog.py`, `models.py` (lógica pura, sin GTK) |

`tgshare/common`: `names.py` (saneado de nombres), `logfilter.py` (oculta secretos y baja el ruido conocido),
`tasks.py` (`spawn`).

## Base de datos (`tgshare.db`, versión de esquema 5)

Migraciones en `db.py`; `files_fts` es una tabla FTS5 **sin contenido**: cada alta y baja debe llevar exactamente
los mismos valores (`FTS_INSERT`/`FTS_DELETE`).

| Versión | Cambio |
|---|---|
| 1 | `meta`, `chats`, `chat_sync`, `files`, `files_fts`, `ignored_users` (y `downloads`, eliminada en la 4) |
| 2 | carpetas locales (`chats.path`, `files.path/subdir/mtime`), lista de deseos (`wishes`, `wish_seen`) |
| 3 | `peer_keys` (eliminada en la 4) |
| 4 | se borran `downloads` y `peer_keys` (restos de la red propia) |
| 5 | `pm_log`: historial de mensajes privados de Soulseek |

Las carpetas locales son «chats» de tipo `folder` con ids negativos muy bajos (`LOCAL_BASE`). El contador diario
de Telegram se guarda en `meta` como `tg_bytes:<fecha UTC>` (se conservan 7 días).

## Flujo de una subida

1. Soulseek pide un archivo. `DbSharesManager` (`slsk/shares.py`) sirve los compartidos desde la BD; los de
   Telegram tienen la ruta interna `tg://<id>`.
2. `TgTransferManager._upload_file` (`slsk/transfers.py`) es una copia de un método de aioslsk (su hash se
   comprueba en los tests). Abre un `StreamReaderFile`, vigila los atascos y comprueba el límite diario.
3. `StreamReaderFile` lee a través de `Streamer.read` (`transfers/streamer.py`):
   - archivo de carpeta local → se lee del disco;
   - en caché → se lee del disco;
   - si no → streaming desde Telegram (`TelethonSource.open_stream`) escribiendo a la vez en la caché
     (solo si empieza en el offset 0). Los bytes que salen de Telegram suman al contador diario.
4. Al terminar, `CacheWriter.finish` publica la entrada y expulsa lo más antiguo si se supera el límite
   (en un hilo). Hoy, dos pares que piden a la vez el mismo archivo no cacheado abren dos flujos
   (pendiente en `MEJORAS.md`, T22).

## Parches sobre aioslsk

Fijada a 1.7.x a propósito. Los puntos que dependen de su código interno están en `slsk/_compat.py` y en
`TgTransferManager._upload_file`, con tests que fallan si cambian los métodos originales.

## Riesgos conocidos

1. **Cuenta de Telegram:** la app actúa como cliente no oficial y descarga en nombre de desconocidos. Un uso
   intensivo puede provocar límites o el bloqueo de la cuenta. Mitigación: límite diario, respetar FloodWait,
   un indexado a la vez, recomendar una cuenta secundaria.
2. **Derechos de autor y privacidad:** compartir contenido de grupos privados con extraños puede violar la
   confianza de sus miembros y derechos de terceros. Cada usuario es responsable de lo que comparte. Los chats
   con contenido protegido se excluyen siempre.
3. **`api_id`:** por defecto cada usuario usa el suyo (lo pide el asistente). Un build puede incluir uno
   (`builtin_api.py`); un `api_hash` dentro de un cliente nunca es realmente secreto.
4. **Red Soulseek:** lo compartido allí, incluidos los canales y grupos de Telegram, es público para cualquier
   usuario de Soulseek y viaja **sin cifrar**. La demanda de una red pública gasta más cuota de Telegram. El
   servidor de Soulseek no es nuestro: su administrador puede bloquear la cuenta o el cliente.
5. **Escala:** el listado de «Explorar» tiene un tope de 4 MB por el protocolo de Soulseek; si no cabe, la
   pestaña muestra solo una parte y lo avisa en pantalla.
6. **Dependencia de aioslsk:** ver la sección de parches.

## Convenciones

- `asyncio` en todo; nada bloqueante en el bucle.
- Anotaciones de tipo, `ruff` limpio, `logging` (nunca `print` fuera de la CLI).
- Tests: puertos con `port=0`, carpetas con `tmp_path`, sin red externa.
- Comentarios, logs y mensajes de la interfaz en español.
