"""Genera los iconos de ChiquiSeek a partir de `icon-source.png` (la imagen del autor). Requiere Pillow.

Salidas: icon.png (256 px), icon.ico (16–256 px), icon.svg (vectorial que incrusta el PNG, para Linux) y
tgshare/client/gui/icon_data.py (64 px en base64, para el icono de la bandeja sin archivos sueltos).
"""
import base64
import io
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

here = Path(__file__).parent


def transparent(img: Image.Image) -> Image.Image:
    """Fondo transparente: usa el alfa si lo trae; si no, quita el gris desde los bordes."""
    if img.mode == "RGBA" and img.getchannel("A").getextrema()[0] == 0:  # ya viene con fondo transparente
        out = img
        box = img.getchannel("A").point(lambda v: 255 if v > 40 else 0).getbbox()
        out = out.crop(box)
        side = int(max(out.size) * 1.06)
        sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        sq.alpha_composite(out, ((side - out.width) // 2, (side - out.height) // 2))
        return sq
    rgb = img.convert("RGB")
    w, h = rgb.size
    work = rgb.copy()
    magenta = (255, 0, 255)
    for seed in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1), (0, h // 2),
                 (w - 1, h // 2)]:
        if work.getpixel(seed) != magenta:
            ImageDraw.floodfill(work, seed, magenta, thresh=38)
    r, g, b = work.split()
    bg = ImageChops.multiply(ImageChops.multiply(r.point(lambda v: 255 if v == 255 else 0),
                                                 g.point(lambda v: 255 if v == 0 else 0)),
                             b.point(lambda v: 255 if v == 255 else 0))
    alpha = ImageChops.invert(bg).filter(ImageFilter.MinFilter(5))  # se come el halo gris del contorno
    alpha = alpha.filter(ImageFilter.GaussianBlur(0.8))
    alpha.paste(0, (0, int(h * 0.84), w, h))  # motas de ruido de la esquina inferior
    out = rgb.convert("RGBA")
    out.putalpha(alpha)
    box = alpha.point(lambda v: 255 if v > 40 else 0).getbbox()
    out = out.crop(box)
    side = int(max(out.size) * 1.06)
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.alpha_composite(out, ((side - out.width) // 2, (side - out.height) // 2))
    return sq


src = transparent(Image.open(here / "icon-source.png"))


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
