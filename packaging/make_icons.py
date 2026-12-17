"""Genera los iconos de ChiquiSeek a partir de `icon-source.png` (la imagen del autor). Requiere Pillow.

Salidas: icon.png (256 px), icon.ico (16–256 px), icon.svg (vectorial que incrusta el PNG, para Linux) y
tgshare/client/gui/icon_data.py (64 px en base64, para el icono de la bandeja sin archivos sueltos).
"""
import base64
import io
from pathlib import Path

from PIL import Image

here = Path(__file__).parent
src = Image.open(here / "icon-source.png").convert("RGBA")
side = min(src.size)
src = src.crop(((src.width - side) // 2, (src.height - side) // 2,
                (src.width + side) // 2, (src.height + side) // 2))


def at(n: int) -> Image.Image:
    return src.resize((n, n), Image.LANCZOS)


at(256).save(here / "icon.png", optimize=True)
at(256).save(here / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def b64(n: int) -> str:
    buf = io.BytesIO()
    at(n).save(buf, "PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


(here / "icon.svg").write_text(
    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
    'width="256" height="256" viewBox="0 0 256 256">'
    f'<image width="256" height="256" xlink:href="data:image/png;base64,{b64(256)}"/></svg>\n',
    encoding="utf-8")
(here.parent / "tgshare/client/gui/icon_data.py").write_text(
    '"""Icono de ChiquiSeek (64 px, PNG en base64). Lo genera packaging/make_icons.py: no editar a mano."""\n'
    f'ICON_PNG_B64 = "{b64(64)}"\n', encoding="utf-8")
print("icon.png, icon.ico, icon.svg, icon_data.py")
