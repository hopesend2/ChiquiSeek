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


def test_ruido_benigno_de_aioslsk_pasa_a_debug(tmp_path):
    setup_logging(tmp_path, level=logging.DEBUG, console=False)
    log = logging.getLogger("aioslsk.search.manager")
    log.warning("failed to deliver search results : PeerConnectionError")
    log.warning("otro aviso real")
    _flush()
    errores = (tmp_path / "errores.log").read_text(encoding="utf-8")
    todo = (tmp_path / "tgshare.log").read_text(encoding="utf-8")
    assert "failed to deliver" not in errores and "otro aviso real" in errores
    assert "DEBUG" in next(x for x in todo.splitlines() if "failed to deliver" in x)


def test_ruido_benigno_con_info_no_aparece(tmp_path):
    setup_logging(tmp_path, level=logging.INFO, console=False)
    logging.getLogger("aioslsk.transfer.state").warning(
        "attempted to make undefined state transition from COMPLETE to ABORTED")
    _flush()
    assert "undefined state" not in (tmp_path / "tgshare.log").read_text(encoding="utf-8")
    setup_logging(tmp_path, level=logging.INFO, console=False)  # idempotente
    filtros = logging.getLogger("aioslsk.transfer.state").filters
    assert len([f for f in filtros if type(f).__name__ == "BenignToDebug"]) == 1
