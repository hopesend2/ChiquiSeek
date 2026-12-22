"""Fixtures compartidas."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _spanish(monkeypatch):
    """Los tests esperan los textos en español, sea cual sea el idioma del equipo."""
    from tgshare.common import i18n

    monkeypatch.setenv("TGSHARE_LANG", "es")
    i18n.set_language("es")
    yield
    i18n.set_language("es")


@pytest.fixture(autouse=True)
def _no_builtin_api(monkeypatch):
    """Un `_api_blob.py` generado en el árbol de desarrollo no debe colarse en las pruebas."""
    import sys

    monkeypatch.setitem(sys.modules, "tgshare.client._api_blob", None)
