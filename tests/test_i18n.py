"""Infraestructura de traducción (es/en) y test de cobertura de las claves usadas en el código."""
import ast
import logging
from pathlib import Path

import pytest

from tgshare.client.config import Config, Paths, load_config
from tgshare.common import i18n
from tgshare.common.i18n import _, fmt_decimal, set_language, tn
from tgshare.common.locales import en

ROOT = Path(i18n.__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _restore_language():
    yield
    set_language("es")


def test_translates_only_in_english():
    assert set_language("en") == "en"
    assert _("Cancelar") == "Cancel"
    assert _("sin traducción") == "sin traducción"
    set_language("es")
    assert _("Cancelar") == "Cancelar"


def test_format_and_missing_placeholder(caplog):
    set_language("en")
    assert _("Hola {user}", user="x") == "Hello x"
    with caplog.at_level(logging.WARNING):
        assert _("Falta {algo}", otro=1) == "Falta {algo}"  # no lanza
    assert "marcadores" in caplog.text


@pytest.mark.parametrize(("lang", "n", "expected"), [
    ("en", 1, "1 file"), ("en", 2, "2 files"), ("es", 1, "1 archivo"), ("es", 2, "2 archivos"),
])
def test_plurals(lang, n, expected):
    set_language(lang)
    assert tn("{n} archivo", "{n} archivos", n) == expected


@pytest.mark.parametrize(("lang_env", "expected"), [
    ("es_ES.UTF-8", "es"), ("en_US.UTF-8", "en"), ("fr_FR", "en"), ("", "en"),
])
def test_detect_system_language(monkeypatch, lang_env, expected):
    monkeypatch.setattr("locale.getlocale", lambda *a: (None, None))
    for v in ("LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("LANG", lang_env)
    assert i18n.detect_system_language() == expected
    assert set_language("auto") == expected


def test_unknown_language_falls_back_to_english():
    assert set_language("klingon") == "en"


def test_fmt_decimal():
    set_language("es")
    assert fmt_decimal(1.5) == "1,5"
    set_language("en")
    assert fmt_decimal(1.5) == "1.5"


def test_invalid_language_in_config_is_auto(tmp_path):
    paths = Paths(tmp_path)
    paths.config.write_text('language = "klingon"\n', encoding="utf-8")
    assert load_config(paths).language == "auto"
    assert Config().language == "auto"


def _used_keys() -> set[str]:
    keys: set[str] = set()
    for path in ROOT.rglob("*.py"):
        if path.name == "i18n.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args):
                continue
            lits = [a.value for a in node.args[:2]
                    if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if node.func.id in ("_", "tr") and lits:
                keys.add(lits[0])
            elif node.func.id == "tn" and len(lits) == 2:
                keys.add(f"{lits[0]}|{lits[1]}")
    return keys


def test_catalog_covers_used_keys_and_has_no_leftovers():
    used = _used_keys()
    missing = sorted(used - en.CATALOG.keys())
    assert not missing, f"faltan en locales/en.py: {missing}"
    leftovers = sorted(en.CATALOG.keys() - used - en.TEST_ONLY)
    assert not leftovers, f"claves de locales/en.py que no se usan en el código: {leftovers}"


def test_translations_keep_the_same_placeholders():
    import re

    names = re.compile(r"\{(\w+)\}")
    for key, value in en.CATALOG.items():
        assert set(names.findall(key)) == set(names.findall(value)), f"marcadores distintos en {key!r}"
        if "|" in key:
            assert "|" in value, f"falta el plural en {key!r}"
