"""Genera icon.png (256 px) e icon.ico a partir del mismo dibujo que icon.svg. Requiere Pillow."""
from pathlib import Path

from PIL import Image, ImageDraw

here = Path(__file__).parent
S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
k = S / 64
d.ellipse((2 * k, 2 * k, 62 * k, 62 * k), fill=(53, 132, 228, 255))
d.polygon([(x * k, y * k) for x, y in [(18, 32), (46, 16), (38, 46), (30, 36)]], fill=(255, 255, 255, 255))
img.save(here / "icon.png")
img.save(here / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon.png, icon.ico")
