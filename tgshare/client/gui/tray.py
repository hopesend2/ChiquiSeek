"""Icono de bandeja del sistema (opcional): GTK4 ya no incluye bandeja, se usa `pystray` si está instalado.

Sin `pystray`/`Pillow` la aplicación funciona igual, pero cerrar la ventana sale del programa.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

log = logging.getLogger(__name__)


def make_icon():
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(53, 132, 228, 255))
    d.polygon([(18, 32), (46, 16), (38, 46), (30, 36)], fill=(255, 255, 255, 255))
    return img


class Tray:
    """`show` y `quit` se ejecutan en el hilo de la GUI (vía `post`)."""

    def __init__(self, post: Callable[[Callable[[], None]], None], show: Callable[[], None],
                 quit_: Callable[[], None]):
        import pystray

        self._icon = pystray.Icon(
            "tgshare", make_icon(), "tgshare",
            menu=pystray.Menu(
                pystray.MenuItem("Mostrar tgshare", lambda *_: post(show), default=True),
                pystray.MenuItem("Salir", lambda *_: post(quit_))))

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
