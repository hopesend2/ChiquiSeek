"""Trazado de depuración: registra (DEBUG) entrada, salida, duración y errores de los métodos del cliente.

También engancha al log los errores no capturados (Python, hilos, asyncio y GLib/GTK).

Los argumentos sensibles (contraseñas, api_hash, códigos, teléfono…) se sustituyen por `***` según el nombre del
parámetro; además todo pasa por `SecretFilter` en `logs.py`."""
from __future__ import annotations

import asyncio
import functools
import importlib
import inspect
import logging
import pkgutil
import sys
import threading
import time
from typing import Any

_SENSITIVE = {"password", "pw", "pass", "api_hash", "code", "phone", "secret", "token", "tok", "md5hash", "text"}
_MAXLEN = 160
_MARK = "_tgshare_traced"

# Módulos con llamadas por celda/fila o por fotograma: trazarlos inundaría el log.
_SKIP_MODULES = {"tgshare.client.gui.models", "tgshare.client.gui.widgets", "tgshare.client.gui.style",
                 "tgshare.client.gui.icon_data", "tgshare.client.trace", "tgshare.client.logs",
                 "tgshare.client.transfers.cache"}
_SKIP_NAMES = {"filter", "redact", "add", "_insert", "_drain", "_count", "query", "sorted_children",
               "_on_result", "_on_results", "_on_wish_results", "emit",
               # por trozo de archivo o con contenido privado (mensajes, chats)
               "read", "write", "aclose", "pm_history", "load_pms", "_log_pm", "_emit_transfer",
               "_on_progress", "_id_of", "_count_bytes", "used_now"}


def _short(v: Any) -> str:
    if isinstance(v, (bytes, bytearray, memoryview)):  # contenido de archivos: nunca al log, solo su tamaño
        return f"<{type(v).__name__} len={len(v)}>"
    try:
        s = repr(v)
    except Exception:  # noqa: BLE001
        s = f"<{type(v).__name__}>"
    return s if len(s) <= _MAXLEN else s[:_MAXLEN] + "…"


def _fmt_args(sig: inspect.Signature | None, args: tuple, kwargs: dict) -> str:
    parts: list[str] = []
    names = list(sig.parameters) if sig else []
    for i, a in enumerate(args):
        if i == 0 and names and names[0] in ("self", "cls"):
            continue
        n = names[i] if i < len(names) else f"arg{i}"
        parts.append(f"{n}={'***' if n in _SENSITIVE else _short(a)}")
    for k, v in kwargs.items():
        parts.append(f"{k}={'***' if k in _SENSITIVE else _short(v)}")
    return ", ".join(parts)


def _wrap(fn, logger: logging.Logger, qual: str):
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        sig = None

    if inspect.isasyncgenfunction(fn):
        @functools.wraps(fn)
        def agen(*a, **kw):
            logger.debug("→ %s(%s) [asyncgen]", qual, _fmt_args(sig, a, kw))
            return fn(*a, **kw)
        setattr(agen, _MARK, True)
        return agen

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def awrapper(*a, **kw):
            logger.debug("→ %s(%s)", qual, _fmt_args(sig, a, kw))
            t0 = time.perf_counter()
            try:
                res = await fn(*a, **kw)
            except asyncio.CancelledError:
                logger.debug("✗ %s cancelado (%.0f ms)", qual, (time.perf_counter() - t0) * 1000)
                raise
            except BaseException as e:  # noqa: BLE001
                logger.warning("✗ %s falló tras %.0f ms: %s: %s", qual, (time.perf_counter() - t0) * 1000,
                               type(e).__name__, _short(e))
                raise
            # sin el valor devuelto: puede ser contenido de archivos o mensajes privados
            logger.debug("← %s ok (%.0f ms)", qual, (time.perf_counter() - t0) * 1000)
            return res
        setattr(awrapper, _MARK, True)
        return awrapper

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        logger.debug("→ %s(%s)", qual, _fmt_args(sig, a, kw))
        try:
            res = fn(*a, **kw)
        except BaseException as e:  # noqa: BLE001
            logger.warning("✗ %s lanzó %s: %s", qual, type(e).__name__, _short(e))
            raise
        return res
    setattr(wrapper, _MARK, True)
    return wrapper


def trace_class(cls: type) -> int:
    logger = logging.getLogger(cls.__module__)
    n = 0
    for name, member in list(vars(cls).items()):
        if (name.startswith("__") or name.startswith("do_") or name in _SKIP_NAMES
                or not inspect.isfunction(member) or getattr(member, _MARK, False)):
            continue
        try:
            setattr(cls, name, _wrap(member, logger, f"{cls.__name__}.{name}"))
            n += 1
        except (TypeError, AttributeError):
            pass
    return n


def trace_package(package: str = "tgshare.client") -> int:
    """Importa todos los submódulos de `package` y traza sus clases. Devuelve cuántos métodos se han envuelto."""
    pkg = importlib.import_module(package)
    total = 0
    mods = [pkg]
    for info in pkgutil.walk_packages(pkg.__path__, package + "."):
        try:
            mods.append(importlib.import_module(info.name))
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).warning("trace: no se pudo importar %s: %r", info.name, e)
    for m in mods:
        if m.__name__ in _SKIP_MODULES:
            continue
        for _n, obj in list(vars(m).items()):
            if inspect.isclass(obj) and obj.__module__ == m.__name__:
                total += trace_class(obj)
    return total


def install_excepthooks() -> None:
    log = logging.getLogger("tgshare.crash")

    def hook(tp, val, tb):
        log.critical("excepción no capturada", exc_info=(tp, val, tb))

    def thread_hook(args):
        log.critical("excepción no capturada en el hilo %s", getattr(args.thread, "name", "?"),
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = hook
    threading.excepthook = thread_hook
    try:  # mensajes de GLib/GTK/Adwaita (críticos, advertencias…) al mismo log
        from gi.repository import GLib

        glog = logging.getLogger("glib")
        levels = {GLib.LogLevelFlags.LEVEL_ERROR: logging.CRITICAL, GLib.LogLevelFlags.LEVEL_CRITICAL: logging.ERROR,
                  GLib.LogLevelFlags.LEVEL_WARNING: logging.WARNING, GLib.LogLevelFlags.LEVEL_MESSAGE: logging.INFO,
                  GLib.LogLevelFlags.LEVEL_INFO: logging.INFO, GLib.LogLevelFlags.LEVEL_DEBUG: logging.DEBUG}

        def glib_handler(domain, level, message, _data=None):
            lvl = logging.INFO
            for flag, py in levels.items():
                if level & flag:
                    lvl = py
                    break
            glog.log(lvl, "[%s] %s", domain, message)

        for dom in (None, "Gtk", "Adw", "GLib", "Gdk", "GLib-GObject", "Gio", "Pango", "GdkPixbuf"):
            GLib.log_set_handler(dom, GLib.LogLevelFlags.LEVEL_MASK | GLib.LogLevelFlags.FLAG_FATAL
                                 | GLib.LogLevelFlags.FLAG_RECURSION, glib_handler, None)
    except Exception:  # noqa: BLE001
        log.exception("no se pudo enganchar el log de GLib")


def asyncio_exception_handler(loop, context) -> None:
    logging.getLogger("tgshare.asyncio").error("excepción en asyncio: %s", context.get("message"),
                                               exc_info=context.get("exception"))
