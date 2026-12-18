import logging

from tgshare.client.logs import setup_logging


def _flush():
    for h in logging.getLogger().handlers:
        h.flush()


def test_logs_por_area(tmp_path):
    setup_logging(tmp_path, level=logging.DEBUG, console=False)
    logging.getLogger("tgshare.client.slsk.transfers").debug("subida: inicio")
    logging.getLogger("tgshare.client.gui.search_tab").debug("busqueda x")
    logging.getLogger("aioslsk.network.network").info("conexion")
    logging.getLogger("tgshare.client.core").error("fallo")
    _flush()
    leer = lambda n: (tmp_path / n).read_text(encoding="utf-8")  # noqa: E731
    assert "subida: inicio" in leer("transferencias.log") and "busqueda x" not in leer("transferencias.log")
    assert "busqueda x" in leer("busquedas.log") and "busqueda x" in leer("interfaz.log")
    assert "conexion" in leer("red.log")
    assert "fallo" in leer("errores.log") and "subida" not in leer("errores.log")
    assert all(x in leer("tgshare.log") for x in ("subida: inicio", "busqueda x", "conexion", "fallo"))
    setup_logging(tmp_path, level=logging.INFO, console=False)  # idempotente y sin archivos por área
