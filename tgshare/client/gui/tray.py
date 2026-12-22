"""Icono de bandeja del sistema (opcional): GTK4 ya no incluye bandeja, se usa `pystray` si está instalado.

Sin `pystray`/`Pillow` la aplicación funciona igual, pero cerrar la ventana sale del programa.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from ...common.i18n import _

log = logging.getLogger(__name__)


def make_icon():
    import base64
    import io

    from PIL import Image

    from .icon_data import ICON_PNG_B64

    return Image.open(io.BytesIO(base64.b64decode(ICON_PNG_B64))).convert("RGBA")


class Tray:
    """`show` y `quit` se ejecutan en el hilo de la GUI (vía `post`)."""

    def __init__(self, post: Callable[[Callable[[], None]], None], show: Callable[[], None],
                 quit_: Callable[[], None]):
        import pystray

        self._icon = pystray.Icon(
            "chiquiseek", make_icon(), "ChiquiSeek",
            menu=pystray.Menu(
                pystray.MenuItem(_("Mostrar ChiquiSeek"), lambda *_: post(show), default=True),
                pystray.MenuItem(_("Salir"), lambda *_: post(quit_))))

    def start(self) -> None:
        self._icon.run_detached()

    def stop(self) -> None:
        try:
            self._icon.stop()
        except Exception:
            log.debug("al parar la bandeja", exc_info=True)


def try_make_tray(post, show, quit_) -> Tray | None:
    try:
        return Tray(post, show, quit_)
    except Exception as e:  # pystray/Pillow no instalados o sin servicio de bandeja
        log.info("sin bandeja del sistema: %s", e)
        return None
