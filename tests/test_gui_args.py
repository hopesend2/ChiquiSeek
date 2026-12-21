"""Argumentos de arranque (GUI y CLI) e id de aplicación estable. No necesita GTK."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tgshare.client.cli import build_parser
from tgshare.client.gui.app import app_id_for, parse_args


def test_debug_en_la_gui():
    assert parse_args([]).debug is False
    assert parse_args(["--debug"]).debug is True


def test_debug_en_la_cli():
    assert build_parser().parse_args(["--debug", "chats"]).debug is True
    assert build_parser().parse_args(["chats"]).debug is False


def test_app_id_sin_data_dir():
    assert app_id_for(None) == "io.github.tgshare"


def test_app_id_estable_y_distinto_por_carpeta(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    assert app_id_for(a) == app_id_for(a)
    assert app_id_for(a) != app_id_for(b)
    seg = app_id_for(a).rsplit(".", 1)[-1]
    assert seg.startswith("i") and not seg[0].isdigit()


def test_app_id_igual_entre_procesos(tmp_path):
    """`hash()` cambia en cada proceso (PYTHONHASHSEED); el id no debe."""
    code = ("import sys; from pathlib import Path; from tgshare.client.gui.app import app_id_for; "
            "print(app_id_for(Path(sys.argv[1])))")
    root = Path(__file__).parent.parent
    out = {
        subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True,
                       check=True, env={**os.environ, "PYTHONHASHSEED": seed}, cwd=root).stdout.strip()
        for seed in ("1", "2")
    }
    assert len(out) == 1
