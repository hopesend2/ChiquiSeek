# PyInstaller: se ejecuta con el Python de MSYS2 UCRT64 (el que tiene PyGObject). Ver packaging/windows/build.ps1
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parents[1]

hidden = collect_submodules("tgshare") + collect_submodules("telethon") + collect_submodules("aioslsk") + [
    "gi.repository.Gtk", "gi.repository.Adw", "gi.repository.Gio", "gi.repository.GLib",
    "gi.repository.GObject", "gi.repository.Gdk", "gi.repository.Pango",
    "pystray._win32", "PIL.Image", "PIL.ImageDraw", "aiosqlite", "websockets.asyncio.client",
    "async_upnp_client", "pyaes", "rsa", "segno", "pydantic", "pydantic_settings", "mutagen", "aiofiles",
]

# Runtime de GTK (MSYS2 UCRT64). Los hooks de PyInstaller no incluyen Gtk-4.0 de forma fiable, así que se
# añaden a mano los typelibs, las DLL (sus dependencias las resuelve PyInstaller), los iconos y los cargadores
# de imágenes.
pre = Path(sys.base_prefix)
TYPELIBS = ["Adw-1", "Gdk-4.0", "GdkPixbuf-2.0", "GdkWin32-4.0", "Gio-2.0", "GioWin32-2.0", "GLib-2.0",
            "GLibWin32-2.0", "GModule-2.0", "GObject-2.0", "Graphene-1.0", "Gsk-4.0", "Gtk-4.0", "HarfBuzz-0.0",
            "Pango-1.0", "PangoCairo-1.0", "cairo-1.0", "freetype2-2.0", "fontconfig-2.0", "win32-1.0"]
DLLS = ["libgtk-4-1.dll", "libadwaita-1-0.dll", "libgdk_pixbuf-2.0-0.dll", "libgraphene-1.0-0.dll",
        "libpangocairo-1.0-0.dll", "libpango-1.0-0.dll", "libgirepository-2.0-0.dll"]
extra_binaries = [(str(pre / "bin" / d), ".") for d in DLLS]
extra_binaries += [(str(f), "lib/gdk-pixbuf-2.0/2.10.0/loaders")
                   for f in (pre / "lib/gdk-pixbuf-2.0/2.10.0/loaders").glob("*.dll")]
extra_datas = [(str(pre / "lib/girepository-1.0" / f"{t}.typelib"), "gi_typelibs") for t in TYPELIBS]
extra_datas += [(str(pre / "share/icons" / n), f"share/icons/{n}") for n in ("Adwaita", "hicolor")]
extra_datas += [(str(pre / "share/glib-2.0/schemas"), "share/glib-2.0/schemas")]
cache = pre / "lib/gdk-pixbuf-2.0/2.10.0/loaders.cache"
if cache.exists():
    extra_datas.append((str(cache), "lib/gdk-pixbuf-2.0/2.10.0"))

a = Analysis(
    [str(root / "packaging" / "tgshare_gui.py")],
    pathex=[str(root)],
    binaries=extra_binaries,
    datas=extra_datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "ruff", "argon2"],  # argon2 solo lo usa el hub
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ChiquiSeek",
    console=False,
    icon=str(root / "packaging" / "icon.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="ChiquiSeek")
