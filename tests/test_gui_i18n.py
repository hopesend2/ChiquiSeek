"""Ningún texto visible de la GUI queda sin traducir (se analiza el código con `ast`, sin importar `gi`)."""
import ast
from pathlib import Path

import pytest

GUI = Path(__file__).resolve().parents[1] / "tgshare" / "client" / "gui"

# argumentos con nombre que son texto mostrado
TEXT_KWARGS = {"label", "title", "placeholder_text", "tooltip_text", "subtitle", "description", "heading",
               "body", "text"}
# métodos cuyo argumento en esa posición es texto mostrado
TEXT_METHODS = {"set_title": 0, "set_label": 0, "set_text": 0, "set_tooltip_text": 0, "set_subtitle": 0,
                "add_response": 1, "text_col": 0, "widget_col": 0, "append": 0, "toast": 0, "notify": 0}
# textos que no se traducen: nombres de producto, identificadores y símbolos
EXCEPTIONS = {"", "api_id", "api_hash", "ChiquiSeek", "≥ 1 MB", "≥ 10 MB", "≥ 100 MB", "≥ 1 GB",
              "compartidos.csv",
              "ChiquiSeek: comparte los archivos de tus chats."}  # ayuda de argparse: se traduce en T25
TRANSLATORS = {"_", "tr", "tn"}


def _has_letters(s: str) -> bool:
    return any(c.isalpha() for c in s)


def _literal(node: ast.AST) -> str | None:
    """Texto literal (también f-strings sin traducir) o None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(p.value if isinstance(p, ast.Constant) else "{}" for p in node.values)
    return None


def _offenders(path: Path) -> list[str]:
    bad: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        candidates: list[ast.AST] = [k.value for k in node.keywords if k.arg in TEXT_KWARGS]
        func = node.func
        pos = TEXT_METHODS.get(func.attr) if isinstance(func, ast.Attribute) else None
        if pos is not None and len(node.args) > pos:
            candidates.append(node.args[pos])
        for c in candidates:
            text = _literal(c)
            if text is not None and _has_letters(text) and text not in EXCEPTIONS:
                bad.append(f"{path.name}:{c.lineno}: {text!r}")
    return bad


@pytest.mark.parametrize("path", sorted(GUI.glob("*.py")), ids=lambda p: p.name)
def test_visible_texts_are_translated(path):
    assert not _offenders(path), "texto visible sin envolver en _() / tn()"
