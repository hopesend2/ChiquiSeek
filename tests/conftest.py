"""Fixtures compartidas."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_builtin_api(monkeypatch):
    """Un `_api_blob.py` generado en el árbol de desarrollo no debe colarse en las pruebas."""
    import sys

    monkeypatch.setitem(sys.modules, "tgshare.client._api_blob", None)
