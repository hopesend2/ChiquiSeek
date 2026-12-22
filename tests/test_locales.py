"""Calidad de los catálogos de traducción: errores típicos que el test de cobertura no ve."""
import importlib
import re

from tgshare.common import i18n
from tgshare.common.locales import en

# Valores que pueden ser idénticos a la clave (nombres propios, unidades, símbolos).
SAME_AS_KEY: set[str] = {
    "Alias", "Audio", "Bitrate", "Chat", "General", "Soulseek", "Soulseek: {user}",  # iguales en inglés
    "Error: {error}", "OK: {dest} ({size}) sha256={digest}",  # solo cambian los marcadores
    "no",  # «no» también es inglés (valor de texto de un campo)
}
# Valores en inglés que pueden llevar letras propias del español.
ACCENT_EXCEPTIONS: set[str] = {"Español"}

ACCENTS = re.compile("[áéíóúñ¿¡ÁÉÍÓÚÑ]")
PUNCT = ".…:?!"


def _forms(text: str) -> list[str]:
    return text.split("|")


def test_no_empty_values():
    assert not [k for k, v in en.CATALOG.items() if not v.strip()]


def test_no_value_identical_to_key():
    same = sorted(k for k, v in en.CATALOG.items() if k == v and k not in SAME_AS_KEY)
    assert not same, f"traducciones sin traducir: {same}"


def test_edge_whitespace_and_final_punctuation_match():
    bad = []
    for key, value in en.CATALOG.items():
        if key[:len(key) - len(key.lstrip())] != value[:len(value) - len(value.lstrip())]:
            bad.append((key, "espacios al principio"))
        if key[len(key.rstrip()):] != value[len(value.rstrip()):]:
            bad.append((key, "espacios o saltos al final"))
        if key.rstrip()[-1:] in PUNCT or value.rstrip()[-1:] in PUNCT:
            if key.rstrip()[-1:] != value.rstrip()[-1:]:
                bad.append((key, "puntuación final"))
    assert not bad, bad


def test_plural_keys_have_two_forms_with_same_placeholders():
    names = re.compile(r"\{(\w+)\}")
    for key, value in en.CATALOG.items():
        if "|" not in key:
            continue
        k, v = _forms(key), _forms(value)
        assert len(k) == len(v) == 2, f"plural mal formado: {key!r}"
        for a, b in zip(k, v, strict=True):
            assert set(names.findall(a)) == set(names.findall(b)), f"marcadores distintos en {key!r}"


def test_no_spanish_letters_left_in_values():
    left = sorted(k for k, v in en.CATALOG.items()
                  if ACCENTS.search(v) and v not in ACCENT_EXCEPTIONS)
    assert not left, f"posibles traducciones a medio hacer: {left}"


def test_every_supported_language_has_a_catalog():
    for code in i18n.SUPPORTED:
        if code == i18n.SOURCE_LANGUAGE:
            continue
        module = importlib.import_module(f"tgshare.common.locales.{code}")
        assert module.CATALOG, f"catálogo vacío: {code}"
