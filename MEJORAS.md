# ChiquiSeek: tareas de mejora

Revisión del 21-12-2026 sobre `main` (`507ef42`, v0.1.5). Cada tarea es una ficha que se puede hacer sola, pensada para que un agente (Sonnet) la ejecute sin tener que tomar decisiones de diseño. Las decisiones ya están tomadas aquí.

## Cómo usar este archivo

Prompt sugerido para cada sesión:

> Lee `MEJORAS.md` (sección «Reglas para el agente» y la ficha **TNN**) y haz solo esa tarea. Cuando termine, marca su casilla en la tabla de estado.

### Reglas para el agente
1. **Una ficha = un commit.** No arregles nada fuera de su «Alcance», aunque lo veas. Si encuentras algo, apúntalo en «Notas» al final de la ficha.
2. Los números de línea son orientativos (pueden haberse movido por otras fichas). **Localiza el código por el nombre de la función o la clase.**
3. Antes de terminar, ejecuta y deja pasando:
   - `.venv/Scripts/python -m pytest -q` (hoy: 263 tests en verde)
   - `.venv/Scripts/python -m ruff check .` (no añadas avisos nuevos)
4. Comentarios, docstrings y mensajes de log **en español**, con el mismo estilo del archivo que tocas (comentarios cortos que explican el porqué).
5. **No** actualices dependencias. **No** toques `pyproject.toml` salvo que la ficha lo diga. aioslsk está fijada a 1.7.x a propósito.
6. Si un test existente falla por un cambio que la ficha pide explícitamente, actualízalo y explícalo en el mensaje del commit. Si falla por otra razón, para y pregunta.
7. Si la ficha no cubre un caso, elige la opción más conservadora (la que cambia menos comportamiento) y apúntalo en «Notas».
8. Mensaje de commit: `fix|perf|refactor|chore|ci|docs: TNN <resumen>`.

### Estado

| ✔ | Ficha | Prioridad | Título | Depende de |
|---|---|---|---|---|
| [x] | T01 | P0 | Logging DEBUG y trazado solo bajo demanda | — |
| [x] | T02 | P0 | El trazado no registra bytes ni valores devueltos | — |
| [x] | T03 | P0 | `application_id` estable con `--data-dir` | — |
| [x] | T04 | P0 | Helper `spawn()`: tareas con referencia y errores registrados | — |
| [x] | T05 | P0 | `SlskNet.stop()` espera a la tarea de sondeo | — |
| [x] | T06 | P0 | FloodWait y FileReferenceExpired durante el streaming | — |
| [x] | T07 | P0 | Red de seguridad en `TgTransferManager._upload_file` | — |
| [x] | T08 | P0 | Errores de conexión o sesión de Telegram no tumban la app | — |
| [x] | T09 | P0 | Las credenciales incluidas en el build no se guardan en `config.toml` | — |
| [x] | T10 | P1 | Silenciar el ruido conocido de aioslsk en `errores.log` | T01 |
| [x] | T11 | P1 | Validar `config.toml` al cargarlo | T09 |
| [x] | T12 | P1 | CI de tests y lint, y arreglar los avisos de ruff | — |
| [x] | T13 | P1 | Escrituras en la BD por lotes (`executemany`) | — |
| [x] | T14 | P1 | `DbSharesManager.rebuild()` sin doble consulta ni bloqueo largo | — |
| [x] | T15 | P1 | Caché: tamaño en memoria y expulsión fuera del bucle | — |
| [x] | T16 | P1 | GUI: agrupar los `TransferUpdate` en el puente | — |
| [x] | T17 | P2 | Limpieza de `App` y `UploadManager` | T04 |
| [x] | T18 | P2 | `db.add_folder` sin carrera | — |
| [x] | T19 | P2 | Concentrar los parches de aioslsk en `slsk/_compat.py` | T07 |
| [x] | T20 | P2 | Higiene del repositorio | — |
| [x] | T21 | P2 | Documentación: separar `PLAN.md` | — |
| [x] | T22 | P3 | Un solo flujo de Telegram por archivo (lector compartido) | T15 |
| [x] | T23 | P2 | Multi-idioma (es/en): infraestructura `i18n` | T11 |
| [x] | T24 | P2 | Multi-idioma: traducir la GUI | T23 |
| [x] | T25 | P2 | Multi-idioma: CLI, mensajes del núcleo y selector de idioma | T23 |
| [x] | T26 | P3 | Multi-idioma: traducir el empaquetado (`.desktop`, `metainfo.xml`) | T25 |
| [x] | T27 | P3 | Multi-idioma: comprobaciones de calidad de los catálogos | T25 |

---

## T01 · Logging DEBUG y trazado solo bajo demanda (P0)

**Problema.** `gui/app.py` → `main()` llama siempre a `setup_logging(..., level=logging.DEBUG)` y a `trace.trace_package("tgshare.client")`. En producción se generan unos 140 MB de logs en unas 6 horas, y se gasta CPU formateando `repr()` en la ruta caliente de las subidas.

**Alcance:** `tgshare/client/gui/app.py`, `tgshare/client/cli.py` (solo el parser), tests.

**Cambios**
1. En `gui/app.py:parse_args` añade `p.add_argument("--debug", action="store_true", help="registro detallado (logs por área y trazado de métodos)")`.
2. Calcula `debug = args.debug or os.environ.get("TGSHARE_DEBUG") == "1"`.
3. Llama a `setup_logging(paths.logs, level=logging.DEBUG if debug else logging.INFO, console=...)` (deja igual el argumento `console`).
4. Llama a `trace.trace_package(...)` **solo si `debug`**. `trace.install_excepthooks()` se ejecuta **siempre**.
5. En la línea `log.info("argv=%s ... métodos trazados=%d", ...)`, usa `n_traced = 0` cuando no se traza.
6. Busca el `--debug` equivalente en la CLI (`cli.py:build_parser`): añade `--debug` al parser principal. En `main()` usa `logging.DEBUG if args.debug else logging.WARNING`. La CLI no traza.

**Tests** (nuevo `tests/test_gui_args.py`, sin importar `gi`)
- `parse_args([])` da `debug=False`; `parse_args(["--debug"])` da `True`.
- `cli.build_parser().parse_args(["--debug", "chats"]).debug is True`.

**Aceptación:** arrancar la GUI sin flag no crea `transferencias.log` ni `interfaz.log` nuevos (los archivos por área solo existen con DEBUG, ya lo gestiona `setup_logging`).

**Fuera de alcance:** interruptor en Ajustes; cambiar `trace.py` (eso es T02).

---

## T02 · El trazado no registra bytes ni valores devueltos (P0)

**Problema.** Con el trazado activo, `StreamReaderFile.read` (en `slsk/transfers.py`) registra dos líneas por trozo de 256 KB y el valor devuelto, que son **los primeros bytes del archivo**. También se registran los valores devueltos por `App.pm_history` (texto de mensajes privados) o `list_chats`. Ejemplo real:
`← StreamReaderFile.read ok (1058 ms) → b'}(\xf6\x97$...'`

**Alcance:** `tgshare/client/trace.py`, `tests/`.

**Cambios**
1. En `_short(v)`: si `v` es `bytes | bytearray | memoryview`, devuelve `f"<{type(v).__name__} len={len(v)}>"`.
2. En `awrapper`, cambia la línea `logger.debug("← %s ok (%.0f ms) → %s", ..., _short(res))` para que **no incluya el valor**: `logger.debug("← %s ok (%.0f ms)", qual, ms)`. Haz lo mismo en el `wrapper` síncrono si registra el resultado (hoy no lo hace; compruébalo).
3. Amplía `_SKIP_NAMES` con: `"read"`, `"write"`, `"aclose"`, `"pm_history"`, `"load_pms"`, `"_log_pm"`, `"_emit_transfer"`, `"_on_progress"`, `"_id_of"`, `"_count_bytes"`, `"used_now"`.
4. Añade `"tgshare.client.transfers.cache"` a `_SKIP_MODULES` (`Lease`/`CacheWriter` se llaman por trozo).

**Tests** (nuevo `tests/test_trace.py`)
- Define una clase de prueba con `async def get(self): return b"\x00" * 10` y `def name(self): return "secreto"`. Aplica `trace.trace_class`, captura con `caplog.at_level(logging.DEBUG)`, llama a ambos métodos y comprueba que ningún `record.getMessage()` contiene `b'` ni `secreto`.
- `_short(b"abc") == "<bytes len=3>"`.

**Fuera de alcance:** cambiar cuándo se activa el trazado (T01).

---

## T03 · `application_id` estable con `--data-dir` (P0)

**Problema.** En `gui/app.py`, `Adw.Application(application_id="io.github.tgshare" + (f".i{abs(hash(str(paths.data_dir))) % 10**6}" ...))` usa `hash()`, que cambia en cada proceso (`PYTHONHASHSEED`). Por eso no funciona la instancia única por carpeta de datos.

**Alcance:** `tgshare/client/gui/app.py`, tests.

**Cambios**
1. Extrae una función pura en `gui/app.py`, fuera de `main`:
   ```python
   def app_id_for(data_dir: Path | None) -> str:
       """Id de GApplication: uno por carpeta de datos, estable entre ejecuciones."""
       if data_dir is None:
           return "io.github.tgshare"
       digest = hashlib.sha1(str(Path(data_dir).resolve()).encode("utf-8")).hexdigest()[:8]
       return f"io.github.tgshare.i{digest}"
   ```
   Los ids de GApplication no admiten un segmento que empiece por dígito, así que el prefijo `i` es necesario.
2. Usa `Adw.Application(application_id=app_id_for(args.data_dir))`.

**Tests:** `app_id_for(None) == "io.github.tgshare"`; dos llamadas con la misma ruta dan el mismo resultado; con rutas distintas, resultados distintos; ejecutar `subprocess` con `PYTHONHASHSEED` distintos da el mismo id (opcional).

---

## T04 · Helper `spawn()`: tareas con referencia y errores registrados (P0)

**Problema.** Hay tareas lanzadas sin guardar referencia (asyncio solo guarda referencias débiles y puede eliminarlas antes de que terminen) o cuyas excepciones nadie registra:
- `slsk/transfers.py` → `TgTransferManager._sweep_stuck_uploads`: `asyncio.ensure_future(t.state.fail())`
- `slsk/shares.py` → `DbSharesManager._fire_rebuild`: `task = asyncio.ensure_future(self.rebuild())` (la variable local se pierde)
- `events.py` → `EventBus.emit`: el `done_callback` solo hace `discard`, así que la excepción se pierde
- `core.py` → `App._spawn`, `_schedule_tg_retry`, `start_wishes`: guardan la tarea, pero no registran sus errores

**Alcance:** nuevo `tgshare/common/tasks.py` y los cuatro archivos anteriores.

**Cambios**
1. Crea `tgshare/common/tasks.py`:
   ```python
   """Tareas en segundo plano con referencia fuerte y errores al log."""
   from __future__ import annotations

   import asyncio
   import logging
   from collections.abc import Awaitable

   log = logging.getLogger(__name__)
   _live: set[asyncio.Future] = set()


   def spawn(aw: Awaitable, *, name: str | None = None, owner: set | None = None) -> asyncio.Future:
       """Lanza `aw` en el bucle actual. La tarea se guarda en `owner` (o en un conjunto global) hasta que
       termina, y si falla se registra con su traza. La cancelación no se registra."""
       task = asyncio.ensure_future(aw)
       if name and isinstance(task, asyncio.Task):
           task.set_name(name)
       bucket = _live if owner is None else owner
       bucket.add(task)

       def done(t: asyncio.Future) -> None:
           bucket.discard(t)
           if not t.cancelled() and (exc := t.exception()) is not None:
               log.error("fallo en la tarea %s", getattr(t, "get_name", lambda: "?")(), exc_info=exc)

       task.add_done_callback(done)
       return task
   ```
2. `EventBus.emit`: sustituye el bloque `task = asyncio.ensure_future(res); self._tasks.add(task); ...` por `spawn(res, name=f"evento {type(event).__name__}", owner=self._tasks)`.
3. `App._spawn(coro)`: `spawn(coro, owner=self._tasks)`. En `_schedule_tg_retry` y `start_wishes`: `self._retry_task = spawn(loop(), name="reintento Telegram", owner=self._tasks)` (y lo mismo para los deseos). Elimina los `add`/`add_done_callback` manuales.
4. `_sweep_stuck_uploads`: `spawn(t.state.fail(), name="fallo subida atascada")`.
5. `_fire_rebuild`: `spawn(self.rebuild(), name="reconstruir compartidos")` y elimina la lambda de `add_done_callback` (ahora registra `spawn`).

**Tests** (nuevo `tests/test_tasks.py`)
- Una corrutina que lanza `ValueError` pasada a `spawn`, tras `await asyncio.sleep(0)` dos veces: `caplog` contiene «fallo en la tarea» con `exc_info`.
- Una tarea cancelada no registra nada.
- Con `owner=s`: está en `s` mientras corre y desaparece al terminar.
- `EventBus` con un suscriptor `async` que falla: se registra el error (adapta o añade el test en `tests/test_core.py` o en un archivo nuevo).

---

## T05 · `SlskNet.stop()` espera a la tarea de sondeo (P0)

**Alcance:** `tgshare/client/slsk/net.py` → `SlskNet.stop`.

**Cambio:** después de `task.cancel()` añade `await asyncio.gather(task, return_exceptions=True)`, **antes** de `client.stop()`. Vacía también `self._dl_seen.clear()` junto a `_by_n.clear()`.

**Test** (en `tests/test_slsk_net.py`, con el patrón de cliente falso que ya usa ese archivo): tras `await net.stop()`, la tarea guardada antes en `net._queue_task` está `done()`.

---

## T06 · FloodWait y FileReferenceExpired durante el streaming (P0)

**Problema.** En `telegram/telethon_source.py`, `TelethonSource.open_stream` solo reintenta `TimeoutError, OSError, ConnectionError, TelegramUnavailable`. Si `iter_download` lanza `errors.FloodWaitError` o `errors.FileReferenceExpiredError`, la excepción sale sin traducir. `_prefetch` reenvía al consumidor la misma excepción que lanzó el productor.

**Alcance:** `telegram/telethon_source.py`, tests.

**Cambios**
1. Constante nueva: `SHORT_FLOOD = 30  # FloodWait hasta tanto: se espera y se reabre; más largo: se propaga`.
2. En `_stream_once`, envuelve **también** el bucle final:
   ```python
   try:
       async for chunk in _prefetch(drop_prefix(raw, offset - aligned), PREFETCH_CHUNKS, CHUNK_TIMEOUT):
           yield chunk
   except errors.FloodWaitError as e:
       raise FloodWait(e.seconds) from e
   ```
   Al `try` que rodea `get_messages`, añade `except errors.FloodWaitError as e: raise FloodWait(e.seconds) from e`.
3. En `open_stream`:
   - Añade `errors.FileReferenceExpiredError` a la tupla de excepciones reintentables (la reapertura ya vuelve a pedir el mensaje, que trae una referencia nueva).
   - Añade una rama nueva **antes** de la genérica:
     ```python
     except FloodWait as e:
         if e.seconds > SHORT_FLOOD:
             raise
         failures += 1
         if failures > MAX_REOPENS:
             raise
         log.warning("FloodWait de %s s leyendo de Telegram en %d; se espera y se reabre", e.seconds, pos)
         await asyncio.sleep(e.seconds + 1)
     ```
4. Comprueba que `TgTransferManager._upload_file` ya trata `FloodWait` (está en la tupla `(DailyLimitExceeded, TelegramUnavailable, FloodWait, OSError)`). No hace falta tocarlo.

**Tests** (en `tests/test_telethon_source.py`). Para no crear un `TelegramClient`, usa `src = TelethonSource.__new__(TelethonSource)` y sustituye `src._stream_once` por un generador asíncrono falso:
- Primera llamada: produce `b"ab"` y lanza `FloodWait(1)`. Segunda llamada (que debe recibir `offset=2`): produce `b"cd"`. Resultado de `open_stream(..., 0)`: `b"abcd"`. Parchea `asyncio.sleep` con `monkeypatch` para que no espere.
- `FloodWait(120)` se propaga sin reintentar.
- Un `errors.FileReferenceExpiredError(request=None)` se reintenta. Si el constructor exige otros argumentos, créalo con `FileReferenceExpiredError.__new__(FileReferenceExpiredError)` y `Exception.__init__(e, "x")`.

---

## T07 · Red de seguridad en `TgTransferManager._upload_file` (P0)

**Problema.** Si sale una excepción no prevista (por ejemplo, un `RPCError` de Telethon), no se marca el fallo ni se desconecta, y el slot queda ocupado hasta el barrido de 600 s.

**Alcance:** `tgshare/client/slsk/transfers.py` → `TgTransferManager._upload_file`. El método es una copia de aioslsk, pero el test de hash (`UPSTREAM_UPLOAD_FILE_SHA256`) comprueba el método **original** de aioslsk, no nuestra copia, así que se puede editar.

**Cambio:** añade, **después** del `except (FileGone, AioSlskException):` y **antes** del `else:`:
```python
except Exception:  # red de seguridad: nunca dejar el slot ocupado
    log.exception("subida: error inesperado | %s", _summary(transfer, handle, t_start, cached, size))
    await transfer.state.fail()
    await connection.disconnect(CloseReason.REQUESTED)
```
`CancelledError` hereda de `BaseException` y ya tiene su propia rama, así que no la captura.

**Test** (en `tests/test_slsk_transfers.py`, siguiendo el patrón de los tests de errores que ya hay allí): un streamer cuyo `read` lanza `RuntimeError` hace que `transfer.state.fail` se llame y la conexión se desconecte.

---

## T08 · Errores de conexión o sesión de Telegram no tumban la app (P0)

**Problema.** En `core.py`, `App.connect_telegram` solo captura `TelegramUnavailable`. Un `FloodWaitError` en `_warm_cache()` (`get_dialogs`), una sesión revocada desde el móvil o cualquier `RPCError`:
- en `App.start()` hacen que `bridge.run_sync(core.start())` falle y la GUI no se abra;
- dentro del bucle de `_schedule_tg_retry` terminan la tarea.

**Alcance:** `telegram/source.py`, `telegram/telethon_source.py`, `telegram/fake_source.py`, `core.py`, tests.

**Cambios**
1. En `telegram/source.py` añade:
   ```python
   class SessionInvalid(Exception):
       """La sesión guardada ya no vale (revocada, caducada, cuenta borrada): hay que volver a iniciar sesión."""
   ```
2. En `telethon_source.py`, añade un gestor de contexto privado y úsalo en `connect()` (alrededor de `is_user_authorized` y `_warm_cache`), en `is_authorized()` y en `list_chats()`:
   ```python
   _SESSION_ERRORS = (errors.AuthKeyUnregisteredError, errors.SessionRevokedError, errors.SessionExpiredError,
                      errors.UserDeactivatedError, errors.AuthKeyDuplicatedError)

   @contextlib.contextmanager
   def _translate():
       try:
           yield
       except _SESSION_ERRORS as e:
           raise SessionInvalid(type(e).__name__) from e
       except errors.FloodWaitError as e:
           raise FloodWait(e.seconds) from e
       except errors.RPCError as e:
           raise TelegramUnavailable(f"{type(e).__name__}: {e}") from e
   ```
   Respeta las traducciones de `OSError/ConnectionError` que ya existen.
3. En `fake_source.py` añade el atributo `self.connect_error: Exception | None = None`. En `connect()`, si no es `None`, lánzalo (después de comprobar `available`).
4. En `core.py` → `connect_telegram`, añade ramas tras `except TelegramUnavailable`:
   ```python
   except SessionInvalid as e:
       log.warning("sesión de Telegram no válida (%s): hay que volver a iniciar sesión", e)
       self._set_tg("need_login", "sesión caducada o revocada")
   except FloodWait as e:
       self._set_tg("offline", f"Telegram pide esperar {e.seconds} s")
       self._schedule_tg_retry(first_delay=e.seconds + 1)
   except Exception as e:
       log.exception("error inesperado al conectar con Telegram")
       self._set_tg("offline", f"{type(e).__name__}: {e}")
       self._schedule_tg_retry()
   ```
5. `_schedule_tg_retry(first_delay: float | None = None)`: si se pasa, el primer `sleep` usa ese valor. Dentro del `while`, rodea `await self.connect_telegram()` con `try/except Exception: log.exception(...)` (cinturón y tirantes).
6. `_tg_ready()` hace `refresh_chats()`: añade la misma rama `except SessionInvalid` (pasa a `need_login`) junto a la de `TelegramUnavailable`.

**Tests** (en `tests/test_core.py`, usando `make_app` y el fixture `apps`; pasa el `FakeTelegramSource` configurado):
- `src.connect_error = SessionInvalid("x")`: `await app.start()` no lanza y `app.tg_state == "need_login"`.
- `src.connect_error = RuntimeError("boom")`: `start()` no lanza, `tg_state == "offline"` y hay una tarea de reintento viva. Usa `tg_retry=(0.01, 0.02)` en `App(...)` y comprueba que, tras poner `connect_error = None`, el estado acaba en `"connected"` (espera con un bucle corto de `sleep`, como en otros tests).
- `FloodWait(1)` lleva a `offline` con un motivo que contiene «esperar».

**Fuera de alcance:** borrar o regenerar automáticamente el archivo `.session`. Apúntalo en «Notas» si hace falta para `AuthKeyDuplicatedError`.

---

## T09 · Las credenciales incluidas en el build no se guardan en `config.toml` (P0)

**Problema.** `config.py:load_config` rellena `cfg.api_id/api_hash` con `builtin_api()`, y cualquier `save_config` posterior (por ejemplo, al elegir `slsk_port`) las escribe en claro en `config.toml`.

**Alcance:** `tgshare/client/config.py`, tests.

**Cambios**
1. Añade un campo al final de `Config`: `api_builtin: bool = field(default=False, repr=False)` (importa `field`). Indica que `api_id/api_hash` vienen del blob del build.
2. En `load_config`, cuando se usan las credenciales del blob, pon `cfg.api_builtin = True`.
3. En `save_config`, construye `data` así: excluye siempre `api_builtin`, y si `cfg.api_builtin` es `True`, excluye también `api_id` y `api_hash`.
4. Si el usuario introduce credenciales propias (`App.set_api` en `core.py` y `cmd_tg_login` en `cli.py`), pon `cfg.api_builtin = False` antes de guardar.
5. Revisa que `gui/settings_dialog.py`, al construir el `Config` nuevo, conserve `api_builtin` (si usa `Config(**{**cfg.__dict__, ...})` o `dataclasses.replace`, ya lo hace). Si construye el `Config` campo a campo, añade `api_builtin=cfg.api_builtin`.

**Tests** (en `tests/test_config.py`, o en `tests/test_builtin_api.py`, que ya simula el blob; mira cómo lo hace y copia el patrón):
- Con el blob simulado y sin `config.toml`: `load_config` da `api_builtin=True`; tras `save_config`, el TOML no contiene `api_hash` ni `api_id`.
- Con credenciales en el TOML: `api_builtin=False` y se conservan al guardar.

---

## T10 · Silenciar el ruido conocido de aioslsk en `errores.log` (P1)

**Problema.** En unas pocas horas de logs reales hay 20.459 avisos «failed to deliver search results : PeerConnectionError…» (pares inalcanzables, algo normal en Soulseek) y unos 200 «attempted to make undefined state transition from COMPLETE to ABORTED» o «QUEUED to QUEUED». Los segundos son inofensivos: `SlskNet.remove` llama a `client.transfers.remove(t)` para quitar transferencias terminadas, y aioslsk intenta un `abort` antes de borrarlas, que falla y se ignora. Esos avisos esconden los errores reales.

**Alcance:** `tgshare/common/logfilter.py`, `tgshare/client/logs.py`, tests.

**Cambios**
1. En `logfilter.py` añade:
   ```python
   _BENIGN = re.compile(
       r"failed to deliver search results"
       r"|undefined state transition from (COMPLETE|FAILED|ABORTED|INCOMPLETE) to ABORTED"
       r"|undefined state transition from QUEUED to QUEUED"
   )

   class BenignToDebug(logging.Filter):
       """Avisos de aioslsk esperables en una red P2P: pasan a DEBUG (fuera de errores.log)."""
       def filter(self, record: logging.LogRecord) -> bool:
           if record.levelno == logging.WARNING and _BENIGN.search(record.getMessage()):
               record.levelno, record.levelname = logging.DEBUG, "DEBUG"
               return logging.getLogger().isEnabledFor(logging.DEBUG)
           return True
   ```
2. En `logs.setup_logging`, al final, registra el filtro **en los loggers** (no en los handlers) `aioslsk.search.manager` y `aioslsk.transfer.state`. Antes elimina las instancias previas de `BenignToDebug` de esos loggers para que siga siendo idempotente.

**Tests** (en `tests/test_logs.py`): con `setup_logging(tmp_path, level=logging.DEBUG)`, un `logging.getLogger("aioslsk.search.manager").warning("failed to deliver search results : X")` no aparece en `errores.log` pero sí en `tgshare.log` como DEBUG. Un warning distinto sí aparece en `errores.log`. Con `level=INFO` no aparece en ninguno.

---

## T11 · Validar `config.toml` al cargarlo (P1)

**Problema.** `load_config` copia los valores sin comprobarlos. Con `slsk_port = "2234"` o `cache_max_gb = -1` la app falla mucho después, con un error que no tiene nada que ver.

**Alcance:** `tgshare/client/config.py`, tests.

**Cambios**
1. Con `from __future__ import annotations`, los `field.type` son cadenas, así que **usa el tipo del valor por defecto**: `default = getattr(Config(), f.name)`.
   - Si `default` es `bool`: acepta solo `bool`.
   - Si es `int`: acepta `int` (no `bool`) o un `str` de solo dígitos, que se convierte.
   - Si es `str`: acepta `str`.
   - `ignored_users`: `None` o una lista de `str`.
   - Cualquier otro valor: se ignora y queda el valor por defecto, con `log.warning("config.toml: valor no válido para %s: %r (se usa %r)", ...)`.
2. Rangos (fuera de rango se recorta al límite y se registra un aviso):
   - `slsk_port`: 0 o entre 1024 y 65534
   - `max_uploads`: 1..50
   - `upload_speed_kbps` y `download_speed_kbps`: ≥ 0
   - `tg_daily_limit_gb`: 0..10000
   - `cache_max_gb`: 1..10000
   - `wish_interval_min`: 5..1440
3. Registra un `log.info` por cada clave desconocida del TOML, sin el valor.
4. Ignora `api_builtin` si aparece en el TOML (lo marca solo el código, ver T09).

**Tests:** un caso por regla (tipo erróneo, cadena numérica, recorte, clave desconocida), escribiendo el TOML a mano en `tmp_path`.

---

## T12 · CI de tests y lint, y arreglar los avisos de ruff (P1)

**Problema.** El único workflow (`linux-flatpak.yml`) solo se lanza con etiquetas; no hay CI que pase los tests. `ruff check` da 15 avisos.

**Alcance:** `.github/workflows/ci.yml` (nuevo), los archivos con avisos de ruff, `pyproject.toml` (solo para `ASYNC109`).

**Cambios**
1. Arregla los 14 `E501` partiendo las líneas, sin cambiar la lógica.
2. `ASYNC109` en `telethon_source._prefetch(..., timeout)`: renombra el parámetro a `chunk_timeout` y actualiza la única llamada.
3. Crea `.github/workflows/ci.yml`:
   ```yaml
   name: CI
   on:
     push:
       branches: [main]
     pull_request:
   jobs:
     test:
       strategy:
         fail-fast: false
         matrix:
           os: [ubuntu-latest, windows-latest]
           python: ["3.12", "3.14"]
       runs-on: ${{ matrix.os }}
       steps:
         - uses: actions/checkout@v4
         - uses: actions/setup-python@v5
           with:
             python-version: ${{ matrix.python }}
         - run: python -m pip install -e ".[dev]"
         - run: python -m ruff check .
         - run: python -m pytest -q
   ```
   Los tests no importan `gi`, así que no hace falta GTK en CI. Si `cryptg` no tiene wheel para 3.14 en Windows y falla la instalación, cambia la matriz a `["3.12", "3.13"]` y apúntalo en «Notas».

**Aceptación:** `ruff check .` sin avisos y `pytest` en verde en local.

---

## T13 · Escrituras en la BD por lotes (`executemany`) (P1)

**Problema.** En `db.py`, `add_files`, `sync_local_files`, `mark_deleted`, `_refresh_fts_folder` y `upsert_chats` hacen un `await conn.execute` por fila. En aiosqlite cada `await` es un salto entre hilos, así que un lote de 500 archivos son unos 1.000 saltos.

**Alcance:** solo `tgshare/client/db.py`. **La API pública y los valores devueltos no cambian.** Los tests de `test_db.py`, `test_indexer.py`, `test_local_folders.py` y `test_search_db.py` deben pasar sin tocarlos.

**Cambios**
1. **`add_files`:** inserta con `executemany` en `files`. Después necesitas saber cuáles eran nuevas para meterlas en FTS:
   - lee primero las claves existentes: `SELECT msg_id FROM files WHERE chat_id=? AND msg_id IN (…)` (agrupa por `chat_id`; en la práctica, todo el lote es del mismo chat);
   - filtra las nuevas (y quita los duplicados dentro del lote con `dict.fromkeys` sobre `(chat_id, msg_id)`);
   - haz `executemany` del `INSERT` solo de las nuevas y recupera sus `id` con `SELECT id, msg_id FROM files WHERE chat_id=? AND msg_id IN (…)`;
   - haz `executemany` del `INSERT INTO files_fts`.

   Devuelve el número de nuevas, como ahora. Para listas `IN` grandes, trocea de 500 en 500.
2. **`mark_deleted`:** después del `SELECT`, usa `executemany` para el borrado en FTS (`INSERT INTO files_fts(files_fts, rowid, ...) VALUES('delete', ...)`) y para `UPDATE files SET deleted=1 WHERE id=?`.
3. **`_refresh_fts_folder`:** dos `executemany` (el borrado con la carpeta vieja y el alta con la nueva).
4. **`sync_local_files`:** acumula listas de parámetros (altas, cambios, bajas y FTS) y ejecútalas con `executemany` al final, dentro de la misma transacción. Las altas necesitan `lastrowid` para FTS: inserta con `executemany` y luego recupera `SELECT id, path FROM files WHERE chat_id=? AND path IN (…)`.
5. **`upsert_chats`:** usa `executemany` para el `INSERT ... ON CONFLICT`. Para detectar el cambio de carpeta, vuelve a leer **una sola vez** `SELECT chat_id, alias, title FROM chats` después de insertar, en vez de llamar a `get_chat` por chat.

**Tests nuevos** (en `tests/test_db.py`):
- `add_files` con 1.200 archivos (más de dos trozos de 500), algunos repetidos dentro del lote y otros ya existentes: el número de nuevos es correcto y `search_files` encuentra todos los nuevos.
- Rendimiento orientativo (sin assert estricto): imprime el tiempo de 5.000 archivos antes y después en el mensaje del commit.

---

## T14 · `DbSharesManager.rebuild()` sin doble consulta ni bloqueo largo (P1)

**Problema.** En `slsk/shares.py` → `rebuild()`, se hace `rows = {r["id"]: r for r in await self.db.shared_files()}` **y** `items = await self.tree.items()`, que vuelve a llamar a `shared_files()` porque `ShareTree` se invalida con el mismo `SharesChanged`. Con unos 55.000 archivos y un canal activo, esto se repite con cada archivo nuevo y ocupa el bucle de forma continua.

**Alcance:** `shares/tree.py`, `slsk/shares.py`, tests.

**Cambios**
1. En `tree.make_item`, añade al dict los campos `"local": row["path"] if "path" in row.keys() else None` y `"mtime": row["mtime"] if "mtime" in row.keys() else None`. Comprueba que `shares/export.py` no exporta claves desconocidas, o filtra allí las columnas.
2. En `rebuild()`, elimina la consulta `self.db.shared_files()` y usa solo `items` (`it["local"]`, `it["mtime"]`).
3. Construye los `SharedDirectory/SharedItem` en una función síncrona `_build(items) -> (dirs, by_remote)` y ejecútala con `await asyncio.to_thread(_build, items)`. Las clases de aioslsk son dataclasses puras, así que es seguro hacerlo en un hilo. `rebuild_term_map()` y lo que toca el estado del manager sigue en el bucle.
4. Sube `REBUILD_DELAY` de 2.0 a 5.0 s para agrupar mejor las ráfagas en vivo.

**Tests:** los de `tests/test_slsk_shares.py` siguen pasando. Añade uno que, con `ShareTree` y una BD con N archivos, cuente las llamadas a `db.shared_files` (con un envoltorio espía) durante un `rebuild()` y compruebe que es **1**.

---

## T15 · Caché: tamaño en memoria y expulsión fuera del bucle (P1)

**Problema.** En `transfers/cache.py`, `CacheWriter.finish()` llama a `evict()`, que llama a `total_size()`, que hace un `scandir` y un `stat` de todo el directorio de caché **en el hilo del bucle** cada vez que termina una descarga. `CacheWriter.__init__` abre el archivo de forma síncrona.

**Alcance:** `transfers/cache.py`, `transfers/streamer.py` (solo si cambia una firma), tests.

**Cambios**
1. `FileCache` lleva `self._total: int | None = None`. `total_size()` hace el `scandir` solo si `_total is None` y guarda el resultado. Mantenlo actualizado así:
   - `finish()`: suma el tamaño final más el del `.sha256`;
   - `_remove(key)`: resta lo que de verdad se ha borrado (haz el `stat` antes de `unlink`, y si falla no restes);
   - `cleanup()`: pon `_total = None` al principio.
   - Los `.part` cuentan: suma en `CacheWriter.write` y resta en `abort`. **Alternativa más simple, preferible:** excluye los `.part` del total y de `total_size()`, y documenta que el límite se aplica a las entradas completas.
2. Haz asíncrono `FileCache.evict_async(protect=())`, que ejecuta `await asyncio.to_thread(self.evict, protect)`. En `CacheWriter.finish()`, usa `await self._cache.evict_async(protect={self.key})` en lugar de `evict`. Mueve también `os.replace` y `write_text` a un único `asyncio.to_thread`.
3. **Cuidado con la concurrencia:** `evict` lee `self._leases` y `self._writing` desde el hilo. Haz una copia en el bucle antes de lanzarla (`frozenset(self._writing) | set(protect) | {k for k, n in self._leases.items() if n}`) y pásala como `protect`, para que el hilo no lea estructuras que el bucle modifica.
4. `begin_write` se queda síncrono (abrir un archivo es barato). Quita el `# noqa: ... ASYNC230` solo si ruff deja de quejarse.

**Tests** (en `tests/test_cache.py`): el total se mantiene correcto tras varias escrituras, expulsiones y un `discard`, comparándolo con un `scandir` real. Un lease activo protege su entrada aunque la expulsión corra en un hilo.

---

## T16 · GUI: agrupar los `TransferUpdate` en el puente (P1)

**Problema.** `gui/bridge.py` → `AsyncBridge.on()` hace un `post` (un `GLib.idle_add`) por cada evento. Con muchas transferencias activas, cada progreso genera uno, y la cola de GTK se satura.

**Alcance:** `gui/bridge.py`, `gui/context.py` (si es quien llama a `on`), tests en `tests/test_gui_models.py` (ya usa `AsyncBridge` con una cola propia).

**Cambios**
1. Añade a `AsyncBridge` el método `on_coalesced(bus, event_type, handler, key: Callable[[Any], Hashable], interval: float = 0.15)`:
   - en el hilo asyncio, guarda el último evento por `key(event)` en un dict `pending`;
   - si no hay un vaciado programado, programa con `self.loop.call_later(interval, flush)` un `flush` que hace **un solo** `post` con los valores de `pending` (y lo vacía);
   - en el hilo de la GUI, `deliver` llama a `handler(e)` para cada evento, en orden de llegada, con el mismo `try/except` que `on()`.
2. Los estados terminales no deben perderse ni quedar detrás de un progreso viejo. Como solo se guarda el **último** evento por clave, el terminal sustituye a los anteriores, así que esto ya se cumple.
3. Busca quién suscribe `TransferUpdate` (`grep -n TransferUpdate tgshare/client/gui`) y cámbialo para que use `on_coalesced(..., key=lambda e: (e.direction, e.id))`. Si pasa por `GuiContext.on`, añade allí un `on_coalesced` equivalente.

**Tests:** emite 100 `TransferUpdate` del mismo id y 1 de otro en menos de `interval`: el `handler` recibe 2 eventos y el del primer id es el último emitido.

---

## T17 · Limpieza de `App` y `UploadManager` (P2)

**Alcance:** `core.py`, `transfers/uploads.py`, `cli.py` (si usa algo renombrado), tests.

**Cambios**
1. `UploadManager`: renombra `_count_bytes` a `count_bytes` y `_save_usage` a `save_usage` (públicos). Actualiza todos los usos (`grep -rn "_count_bytes\|_save_usage" tgshare tests`).
2. Al cambiar de día en `count_bytes`, el valor viejo no se guarda y se pierde. Antes de reiniciar, guarda `(old_day, old_used)` en `self._pending_day`; `save_usage` escribe también esa entrada y la limpia.
3. En `UploadManager.load_usage`, borra las claves `meta` de tipo `tg_bytes:<fecha>` con más de 7 días: añade a `Database` un método `delete_meta_like(prefix: str, keep: set[str])` o, más simple, `prune_daily_usage(keep_days: int)`.
4. `App.apply_settings`: `cache_max_gb` deja de exigir reinicio. Aplica `self.cache.max_bytes = new.cache_max_gb * GB` y lanza la expulsión (`evict_async` si T15 ya está hecha; si no, `evict`). Quítalo de la condición `restart`.
5. `App.remove_transfer(did, direction)`: el parámetro `direction` no se usa. Déjalo, pero documenta en el docstring que los ids de Soulseek son únicos entre subidas y bajadas.
6. **No** toques `_NoStreamer/_LiveStreamer` (rediseñarlos tiene más riesgo que beneficio ahora).

**Tests:** el cambio de día conserva los bytes del día anterior en `meta`; la limpieza de claves viejas funciona; `apply_settings` con otro `cache_max_gb` devuelve `False` y cambia `app.cache.max_bytes` (adapta `test_ajustes_en_caliente_y_persistencia` en `tests/test_core.py`).

---

## T18 · `db.add_folder` sin carrera (P2)

**Problema.** En `Database.add_folder`, el `SELECT ... WHERE kind='folder' AND path=?` se hace **fuera** de `transaction()`. Dos altas simultáneas de la misma ruta pueden crear dos filas.

**Alcance:** `db.py` → `add_folder`.

**Cambio:** mueve ese `SELECT` dentro del `async with self.transaction():`. Si encuentra la fila, guarda su id en una variable y sal del bloque sin insertar. El lock de `transaction()` serializa las llamadas. Sin migraciones de esquema.

**Test:** `await asyncio.gather(db.add_folder(p), db.add_folder(p))` devuelve el mismo id dos veces y hay una sola fila de tipo `folder` con esa ruta.

---

## T19 · Concentrar los parches de aioslsk en `slsk/_compat.py` (P2)

**Problema.** Hoy hay tres puntos frágiles repartidos por el código: `slsk/shares.py` sustituye **al importarse** la función global `aioslsk.shares.utils.convert_item_to_file_data`; `slsk/net.py:TgNetwork.on_message_received` reescribe un método interno; y `slsk/transfers.py` copia `_upload_file`.

**Alcance:** nuevo `slsk/_compat.py`, `slsk/shares.py`, `slsk/net.py`, tests. **Sin cambios de comportamiento.**

**Cambios**
1. Mueve a `_compat.py` el parche de `convert_item_to_file_data` como una función explícita `install()`, idempotente (con una bandera de módulo), y llámala desde `TgSoulSeekClient.__init__` en `net.py` en lugar de ejecutarlo al importar. `_convert_item_to_file_data` necesita `TgSharedItem`: impórtalo de forma diferida dentro de la función para evitar un ciclo de imports.
2. En `_compat.py`, guarda junto a cada parche el hash de la función original de aioslsk (`inspect.getsource`), igual que `UPSTREAM_UPLOAD_FILE_SHA256`. Calcula los hashes de `aioslsk.shares.utils.convert_item_to_file_data` y de `aioslsk.network.network.Network.on_message_received` con la versión instalada.
3. Añade `tests/test_slsk_compat.py` con un test por hash. El mensaje de fallo debe decir: «aioslsk cambió X: revisa el parche en slsk/_compat.py».
4. Deja `_upload_file` donde está (su test ya existe), pero añade en `_compat.py` un comentario que lo enlace.

**Fuera de alcance:** proponer los cambios upstream (apúntalo en «Notas» con los tres puntos).

---

## T20 · Higiene del repositorio (P2)

**Alcance:** `.gitignore`, carpetas de la raíz.

**Cambios**
1. En la raíz hay dos carpetas no versionadas creadas por error: `%SystemDrive%/` (contiene `ProgramData`) y `NVIDIA Corporation/` (contiene `umdlogs`). Alguna herramienta las crea con una variable de entorno sin expandir. **Pide confirmación al usuario antes de borrarlas** y añade a `.gitignore`:
   ```
   %SystemDrive%/
   NVIDIA Corporation/
   ```
2. Quita las líneas duplicadas `build/` y `dist/` de `.gitignore`.
3. Si `build_log.txt` existe en la raíz, ya está ignorado; no lo borres.

---

## T21 · Documentación: separar `PLAN.md` (P2)

**Problema.** `PLAN.md` (997 líneas) mezcla lo que existe con lo que se eliminó: el hub (§5.2, §6.1, §7.9), el protocolo peer-to-peer propio (§6.2, §6.3), `transfers/downloads.py` (§7.8) y el cifrado entre usuarios (Fase 10). SCHEMA_V4 borró las tablas correspondientes.

**Alcance:** solo documentación.

**Cambios**
1. Crea `docs/ARQUITECTURA.md` con **lo que existe hoy**: módulos de `tgshare/client` y su papel (léelos para confirmarlo, no lo copies del plan), el esquema actual (las migraciones de `db.py` hasta la versión 5), el flujo de una subida (`DbSharesManager` → `TgTransferManager._upload_file` → `StreamReaderFile` → `Streamer` → caché o `TelethonSource.open_stream`) y la lista de riesgos (§10 de `PLAN.md`).
2. Mueve el «Registro de cambios» de `PLAN.md` a `CHANGELOG.md` y complétalo con las versiones 0.1.2 a 0.1.5 a partir de `git log` y de `packaging/linux/io.github.tgshare.metainfo.xml`.
3. Renombra `PLAN.md` a `docs/historico/PLAN-v1.md` con una línea al principio: «Documento histórico; la arquitectura vigente está en docs/ARQUITECTURA.md».
4. Actualiza las referencias a `PLAN.md` en `README.md`. **No** cambies los comentarios `PLAN.md X.Y` del código (son muchos y siguen siendo válidos con el archivo histórico); apúntalo en «Notas».

---

## T22 · Un solo flujo de Telegram por archivo (lector compartido) (P3)

> Es la ficha más delicada (concurrencia). Hazla la última y con todos los tests en verde. Si algo no está claro, para y pregunta.

**Problema.** Si dos pares piden a la vez el mismo archivo que no está en caché, `Streamer.read` abre dos flujos desde Telegram: se gasta el doble del límite diario y aumenta el riesgo de FloodWait.

**Alcance:** `transfers/streamer.py`, `transfers/cache.py`, tests.

**Diseño**
1. En `Streamer`, añade `self._inflight: dict[str, _Inflight]`, donde `_Inflight` tiene el `CacheWriter`, `written: int`, `done: bool`, `error: BaseException | None` y `cond: asyncio.Condition`.
2. Lector con `offset == 0` sin caché y sin descarga en curso: hace lo de ahora y además registra el `_Inflight`. Tras cada `writer.write`, actualiza `written` y llama a `cond.notify_all()`. Al terminar (bien o mal), pone `done` o `error`, notifica y elimina la entrada de `_inflight`.
3. Lector con `key in self._inflight` y `offset <= written`: abre el `.part` en modo lectura (`writer.part`), lee hasta `written` y espera en `cond` a que llegue más. Si `error` está puesto, lanza la misma excepción. Si `done` y ha leído todo, termina. **No** llama a `on_telegram_bytes` (no son bytes nuevos de Telegram).
4. Lector con `offset > written`: sigue como ahora (flujo propio).
5. **Windows:** leer un archivo abierto para escritura funciona con `open(..., "rb")`. `os.replace` en `finish()` puede fallar si otro lector tiene el `.part` abierto. Por eso `finish()` debe esperar a que no queden lectores del `.part`: cuéntalos en `_Inflight.readers`. La alternativa es que los lectores secundarios reabran el archivo final cuando `done`.
6. Si el escritor principal se cancela (el par que descargaba se desconecta), los secundarios reciben `error`. Que su subida falle y aioslsk la reintente es aceptable en esta versión.

**Tests:** con `FakeTelegramSource.chunk_delay`, dos lectores simultáneos de la misma clave hacen que `src.stream_calls` tenga **una** entrada y que ambos reciban el contenido completo y correcto (`fake_content`). Si el principal se cancela a mitad, el secundario termina con excepción y no se queda colgado (usa `asyncio.wait_for`). El contador diario solo suma una vez el tamaño.

---

## T23 · Multi-idioma (es/en): infraestructura `i18n` (P2)

> Las fichas T23–T25 forman un bloque. Hoy todo el texto visible está en español, escrito directamente en el código (unas 130 cadenas con acentos solo en `gui/`, más `cli.py` y los `reason` que emite `core.py`). Idiomas de partida: **español (por defecto del proyecto) e inglés**. Debe ser fácil añadir otro más tarde.

**Decisión de diseño (ya tomada).** No se usa `gettext` con `.po/.mo` (obliga a compilar con `msgfmt` y a empaquetar archivos extra en Flatpak y en el ejecutable de Windows). Se usa un módulo propio, solo con la biblioteca estándar, donde **la clave es el texto en español** (como el `msgid` de gettext) y los catálogos son diccionarios de Python dentro del paquete. Así el código sigue siendo legible y el español no necesita catálogo.

**Alcance:** nuevo `tgshare/common/i18n.py`, nuevo paquete `tgshare/common/locales/` (`__init__.py`, `en.py`), `tgshare/client/config.py` (un campo), tests. **Sin cambiar ninguna cadena existente todavía** (eso es T24 y T25).

**Cambios**
1. `tgshare/common/i18n.py`:
   ```python
   def set_language(code: str) -> str: ...   # "auto" | "es" | "en"; devuelve el idioma efectivo
   def current_language() -> str: ...
   def _(msg: str, **kw) -> str: ...         # traduce y aplica .format(**kw) solo si hay kw
   def tn(one: str, other: str, n: int, **kw) -> str: ...   # plural: usa `one` si n == 1; pasa n=n a format
   def detect_system_language() -> str: ...  # "es" si el idioma del sistema empieza por "es"; "en" en cualquier otro caso
   def fmt_decimal(x: float, digits: int = 1) -> str: ...   # coma en "es", punto en "en"
   ```
   - `set_language("auto")` usa `detect_system_language()`: `locale.getlocale()[0]`, y si es `None`, las variables `LC_ALL`, `LC_MESSAGES`, `LANG`. En Windows también vale `locale.getlocale()`; si no hay nada, `"en"`.
   - Un código desconocido (p. ej. `"fr"`) cae a `"en"` con un `log.warning`.
   - Si `msg` no está en el catálogo del idioma activo, se devuelve `msg` tal cual (el español nunca tiene catálogo). Un `KeyError` de `format` **no** debe tumbar la app: captúralo, registra un `log.warning` y devuelve el texto sin formatear.
   - Cada catálogo es un `dict[str, str]` en `locales/<código>.py` (`CATALOG`), y los plurales se guardan como clave `"uno|otros"`: p. ej. `tn("{n} archivo", "{n} archivos", n)` busca `"{n} archivo|{n} archivos"` y el catálogo inglés lo da como `"{n} file|{n} files"`. Separa por `|` y elige la mitad según `n == 1`.
2. `_` es el único nombre para la traducción: **no** lo uses como variable desechable (`for _ in ...`, `_e`, `_x = ...`) en los módulos que lo importen. Ya hay muchos `_e`/`_` en el código; si un módulo lo necesita para otra cosa, importa con otro alias: `from ...i18n import _ as tr`.
3. `Config`: nuevo campo `language: str = "auto"`. Valores válidos: `"auto"`, `"es"`, `"en"`; cualquier otro se trata como `"auto"` en `load_config` (añade la regla a la validación de T11, con su `log.warning`).
4. **Prohibido llamar a `_()` a nivel de módulo o de clase** (se ejecutaría antes de `set_language`). Las constantes con texto traducible se convierten en funciones o se traducen donde se usan. Documéntalo en la cabecera de `i18n.py`.

**Tests** (nuevo `tests/test_i18n.py`)
- `set_language("en")`: `_("Cancelar")` da `"Cancel"` (añade esa entrada de ejemplo en `en.py`); con `"es"` devuelve el original; una cadena sin traducción devuelve la original.
- `_("Hola {user}", user="x")` funciona; con un `{falta}` que no se pasa, no lanza excepción.
- `tn`: n=1 y n=2 en ambos idiomas.
- `detect_system_language` con `monkeypatch` de `LANG` (`es_ES.UTF-8` → `es`, `en_US.UTF-8` → `en`, `fr_FR` → `en`, vacío → `en`).
- `fmt_decimal(1.5)` da `"1,5"` en `es` y `"1.5"` en `en`.
- `Config`: `language = "klingon"` en el TOML se carga como `"auto"`.
- **Test de cobertura** (lo más importante, evita traducciones olvidadas o con la clave mal copiada): recorre con `ast` todos los `.py` de `tgshare/` y reúne los literales que son el primer argumento de `_(...)` y los dos primeros de `tn(...)`; comprueba que cada uno existe en `locales/en.py` (los de `tn` como `"uno|otros"`) y que **no hay claves en `en.py` que no se usen en el código** (aviso con `pytest.fail` y lista de las sobrantes). En esta ficha aún no hay usos, así que el test solo exige que no sobren claves salvo las de ejemplo marcadas con un comentario `# ejemplo de los tests`; las fichas T24 y T25 lo irán llenando.

---

## T24 · Multi-idioma: traducir la GUI (P2)

**Alcance:** `tgshare/client/gui/*.py` (todos), `tgshare/common/locales/en.py`, tests. **No** toques lógica, solo cadenas.

**Cambios**
1. En cada módulo de `gui/`, importa `from ...common.i18n import _, tn` y envuelve **todo texto visible**: títulos, etiquetas, botones, tooltips, entradas de menú, estados de transferencia, toasts y diálogos, y los `reason` que se muestren.
2. Cadenas con datos: pasa de `f"Ver archivos de {user}"` a `_("Ver archivos de {user}", user=user)`. **La clave es el texto con los marcadores `{nombre}`**, nunca el resultado ya formateado.
3. Plurales con `tn` (p. ej. «1 archivo» / «N archivos»). Busca los `f"{n} archivo{'s' if ...}"`.
4. Los tamaños y porcentajes con coma decimal (`.replace(".", ",")` en `gui/models.py` y `gui/widgets.py`, si existe) pasan a `fmt_decimal`.
5. **No traduzcas:** nombres de archivo, nombres de usuario, nombres de producto («ChiquiSeek», «Telegram», «Soulseek»), mensajes de log, claves de configuración ni identificadores de estado que se compararan con `==` (separa el identificador interno del texto mostrado: si hoy se compara un texto de la interfaz, cambia la comparación al identificador).
6. Textos largos con saltos de línea (asistente, diálogo de ajustes): una sola clave por párrafo.
7. Añade todas las claves a `locales/en.py`, **ordenadas por módulo** (comentario `# --- gui/wizard.py ---` y similares). Traducción natural al inglés, no literal. Usa «Soulseek», «Telegram», «share/shared», «upload/download» de forma coherente.
8. Las cadenas que se usan para **ordenar o filtrar** (por ejemplo, tipos de archivo mostrados en un filtro) deben seguir funcionando: filtra por el valor interno, no por el texto traducido.

**Tests**
- El test de cobertura de T23 debe pasar (todas las claves usadas existen y no sobran).
- `tests/test_gui_i18n.py`, **sin importar `gi`**: carga los módulos de `gui/` con `ast` (sin importarlos), y comprueba que ninguna llamada a un constructor de texto de GTK/Adw (`Gtk.Label`, `Gtk.Button`, `Adw.ActionRow`, `set_title`, `set_label`, `set_text`, `set_tooltip_text`, `set_subtitle`) recibe un **literal de cadena con letras** que no venga envuelto en `_()`/`tn()`. Lista de excepciones explícita al principio del test (cadenas vacías, símbolos, nombres de producto).
- No hay forma práctica de probar la GUI real: compruébalo a mano arrancando con `LANG=en_US.UTF-8` y con `LANG=es_ES.UTF-8` y apúntalo en «Notas» (qué pantallas has mirado).

---

## T25 · Multi-idioma: CLI, mensajes del núcleo y selector de idioma (P2)

**Alcance:** `tgshare/client/cli.py`, `tgshare/client/core.py` (solo los textos que llegan al usuario), `tgshare/client/gui/app.py`, `gui/settings_dialog.py`, `locales/en.py`, tests.

**Cambios**
1. **Arranque:** en `gui/app.py:main()` y en `cli.py:main()`, justo después de `load_config`, llama a `set_language(cfg.language)`. Añade `--lang es|en` a los dos parsers; si se pasa, tiene prioridad sobre el TOML y **no** se guarda. Variable de entorno `TGSHARE_LANG` con la misma prioridad que `--lang`.
2. **CLI:** envuelve con `_()`/`tn()` las salidas de `print`, los mensajes de `CliError` y las ayudas de `argparse` (`help=`, `description=`). Los mensajes de log siguen en español.
3. **Núcleo:** `core.py` emite `reason` en español (p. ej. «sesión caducada o revocada», «Telegram pide esperar N s»). Esos textos se muestran en la GUI: tradúcelos **en el punto donde se crean** con `_()` (el idioma ya está fijado en el arranque). Revisa también los de `slsk/net.py` y `telegram/` que acaben en un evento con texto para el usuario. **No** traduzcas excepciones internas ni logs.
4. **Selector de idioma** en `gui/settings_dialog.py`: un `Adw.ComboRow` «Idioma» con «Automático», «Español», «English» (los nombres de idioma van **siempre en su propio idioma**, sin `_()`, salvo «Automático»). Guarda en `cfg.language`. Muestra un aviso «El cambio se aplica al reiniciar la aplicación» (con `_()`); no intentes recargar la interfaz en caliente.
5. Comprueba que `settings_dialog.py` conserva `language` al hacer `replace(cfg, ...)`.
6. `README.md`: añade una línea sobre el idioma (`--lang`, `TGSHARE_LANG`, ajuste en Preferencias). Ficheros de empaquetado (`.desktop`, `metainfo.xml`): **no los toques**; apunta en «Notas» que traducirlos queda para otra ficha.

**Tests**
- `tests/test_cli.py`: con `--lang en`, la ayuda de un subcomando y un `CliError` conocido salen en inglés; con `--lang es`, en español. `TGSHARE_LANG=en` equivale a `--lang en`; `--lang` gana a la variable.
- Test de `core`: con `set_language("en")`, el `reason` de una sesión inválida (ver T08) sale en inglés (usa `FakeTelegramSource.connect_error`).
- El test de cobertura de T23 sigue en verde con las claves nuevas.

---

## T26 · Multi-idioma: traducir el empaquetado (`.desktop` y `metainfo.xml`) (P3)

**Alcance:** `packaging/linux/io.github.tgshare.desktop`, `packaging/linux/io.github.tgshare.metainfo.xml`, `packaging/README.md`, un test nuevo. No toques código de `tgshare/`.

**Cambios**
1. En el `.desktop`, añade las claves localizadas de inglés **junto a** las de español (que son las base, sin sufijo): `GenericName[en]`, `Comment[en]` y `Keywords[en]`. Texto sugerido: «Share your Telegram files», «Share the files from your Telegram groups and channels on Soulseek». Los `Keywords` terminan en `;` y no mezclan idiomas.
2. En el `metainfo.xml`, añade `<summary xml:lang="en">` y `<description xml:lang="en">` (con sus `<p>`/`<li>`) además de los de español. Respeta el orden y la estructura que ya existen; no cambies `id`, `releases` ni las URLs.
3. `packaging/README.md`: una línea que explique que los textos del empaquetado se traducen a mano aquí y no pasan por `tgshare/common/locales`, y que al añadir un idioma hay que tocar estos dos ficheros.

**Tests** (`tests/test_packaging.py`, solo biblioteca estándar)
- El `.desktop` se lee con `configparser` (`interpolation=None`, `optionxform=str`): cada clave localizable (`GenericName`, `Comment`, `Keywords`) tiene variante `[en]`; los `Keywords` acaban en `;`.
- El `metainfo.xml` se parsea con `xml.etree.ElementTree`: es XML bien formado, y `summary` y `description` existen con y sin `xml:lang="en"`.

**Aceptación:** `pytest` y `ruff` en verde. Si está `desktop-file-validate` o `appstreamcli validate` en la máquina, pásalos y apunta el resultado en «Notas»; si no están, dilo.

---

## T27 · Multi-idioma: comprobaciones de calidad de los catálogos (P3)

**Alcance:** `tests/test_i18n.py` (o `tests/test_locales.py` nuevo) y, si hace falta, correcciones **solo de valores** en `tgshare/common/locales/en.py`. No cambies claves: son el texto en español que usa el código.

El test de cobertura de T23 ya comprueba que las claves usadas existen, que no sobran y que los marcadores `{x}` coinciden. Faltan estas comprobaciones, que cazan errores típicos de traducción:

**Tests**
- Ningún valor de `CATALOG` está vacío ni es solo espacios.
- Ningún valor es idéntico a su clave, salvo una lista explícita al principio del test (nombres propios como «Soulseek», «Telegram», unidades, símbolos).
- Cada valor conserva los **espacios o saltos de línea** de principio y final de su clave, y la **puntuación final** (`.`, `…`, `:`, `?`, `!`) coincide; una clave con `…` no puede traducirse sin él.
- Las claves de plural (`"uno|otros"`) tienen exactamente dos formas en el valor y los mismos marcadores en cada una.
- Ningún valor contiene letras con acento propias del español (`áéíóúñ¿¡`) salvo en una lista explícita de excepciones (p. ej. nombres de idioma como «Español»); detecta traducciones a medio hacer.
- Un test que recorre `LANGUAGES` de `i18n` y comprueba que existe un catálogo por cada idioma distinto de `es`, para que añadir un tercer idioma no deje uno cojo.

**Aceptación:** `pytest` y `ruff` en verde. Si algún test falla con el catálogo actual, corrige el valor en `en.py` y apúntalo en «Notas» (cuántos y de qué tipo); si es una excepción legítima, va a la lista del test con un comentario.

---

## Notas del agente

<!-- Apunta aquí, por ficha, lo que encuentres fuera de alcance o las decisiones que hayas tenido que tomar. -->

**T24.** Pantallas de la GUI sin comprobar a mano con `LANG=en_US.UTF-8` y `LANG=es_ES.UTF-8` (no hay GTK en la máquina de desarrollo): hay que revisarlas antes de publicar. `pyproject.toml`: se añadió `E501` a `tgshare/common/locales/*` para las claves largas.

**T26.** `desktop-file-validate` y `appstreamcli` no están en la máquina de desarrollo (Windows): sin validar con ellas, solo con `tests/test_packaging.py`. Se mantiene el español como texto base y el inglés como variante, como pedía la ficha (AppStream suele usar el inglés como base; si se publica en Flathub habrá que invertirlo).

**T25.** Pendiente en T26: traducir `.desktop` y `metainfo.xml` (empaquetado). `format_size` y los porcentajes ya usan `fmt_decimal`. El motivo de `SlskStatus` se traduce en `gui/main_window.py` (`slsk_reason`), no en el núcleo, porque son códigos internos.

**T19.** Propuestas para aioslsk (upstream), pendientes de enviar: (1) que `convert_item_to_file_data` no descarte items cuyo tamaño no se puede leer con `os.path.getsize` o que admita un proveedor de tamaño; (2) que `Network.on_message_received` compruebe `expected.done()` antes de `set_result`; (3) que `TransferManager._upload_file` permita inyectar el origen de datos (hoy hay que copiar el método entero).
