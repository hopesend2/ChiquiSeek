"""Traducción de textos de la interfaz (español e inglés), solo con la biblioteca estándar.

La clave de cada texto es el propio texto en español (como el `msgid` de gettext): el español no necesita
catálogo y, si falta una traducción, se muestra el original. Los catálogos están en
`common/locales/<código>.py`.

    _("Ver archivos de {user}", user=nombre)
    tn("{n} archivo", "{n} archivos", n)

REGLA: no llames a `_()` ni a `tn()` a nivel de módulo ni de clase: se ejecutarían antes de `set_language`.
Las constantes con texto traducible se convierten en funciones o se traducen donde se usan. Tampoco uses `_`
como variable desechable en un módulo que lo importe (si lo necesitas, importa `_ as tr`).
"""
from __future__ import annotations

import importlib
import locale
import logging
import os

log = logging.getLogger(__name__)

SUPPORTED = ("es", "en")
SOURCE_LANGUAGE = "es"

_lang = SOURCE_LANGUAGE
_catalog: dict[str, str] = {}


def detect_system_language() -> str:
    """«es» si el idioma del sistema es español; «en» en cualquier otro caso."""
    candidates = [locale.getlocale()[0]]
    candidates += [os.environ.get(v) for v in ("LC_ALL", "LC_MESSAGES", "LANG")]
    for c in candidates:
        if c:
            return "es" if c.lower().startswith(("es", "spanish")) else "en"
    return "en"


def set_language(code: str) -> str:
    """Fija el idioma ("auto", "es" o "en") y devuelve el efectivo. Un código desconocido cae a «en»."""
    global _lang, _catalog
    if code == "auto":
        code = detect_system_language()
    if code not in SUPPORTED:
        log.warning("idioma no soportado: %r (se usa «en»)", code)
        code = "en"
    _lang = code
    module = None if code == SOURCE_LANGUAGE else importlib.import_module(f"{__package__}.locales.{code}")
    _catalog = module.CATALOG if module else {}
    return _lang


def resolve_language(cli: str | None, configured: str = "auto") -> str:
    """Idioma pedido: `--lang` > variable `TGSHARE_LANG` > ajuste guardado (`auto` = el del sistema)."""
    return cli or os.environ.get("TGSHARE_LANG") or configured


def current_language() -> str:
    return _lang


def _format(text: str, original: str, kw: dict) -> str:
    if not kw:
        return text
    try:
        return text.format(**kw)
    except (KeyError, IndexError, ValueError):
        log.warning("traducción con marcadores incorrectos: %r", original)
        return text


def _(msg: str, **kw) -> str:
    """Traduce `msg` y le aplica `.format(**kw)` si hay argumentos."""
    return _format(_catalog.get(msg, msg), msg, kw)


def tn(one: str, other: str, n: int, **kw) -> str:
    """Plural: usa `one` si n == 1 y `other` en el resto. Los marcadores reciben `n`."""
    key = f"{one}|{other}"
    pair = _catalog.get(key)
    if pair is not None and "|" in pair:
        t_one, t_other = pair.split("|", 1)
    else:
        t_one, t_other = one, other
    return _format(t_one if n == 1 else t_other, key, {"n": n, **kw})


def fmt_decimal(x: float, digits: int = 1) -> str:
    """Número con decimales según el idioma: coma en español, punto en inglés."""
    s = f"{x:.{digits}f}"
    return s.replace(".", ",") if _lang == "es" else s
