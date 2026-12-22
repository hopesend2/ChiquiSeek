# Empaquetado

## Windows (`packaging/windows/`)

Se construye **en Windows** con el Python de MSYS2 (UCRT64), que es el que trae GTK4 + libadwaita + PyGObject.

```powershell
winget install MSYS2.MSYS2            # una sola vez
winget install JRSoftware.InnoSetup   # opcional: para el instalador
powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
```

Genera en `dist\`: `tgshare\` (portable, ejecutar `tgshare.exe`), `tgshare-<versión>-win64.zip` y
`tgshare-setup-<versión>.exe`. El script instala con `pacman` lo que falte, crea `build\venv`, genera los
iconos (`make_icons.py`), ejecuta PyInstaller (`tgshare.spec`) y empaqueta. El instalador no necesita
administrador (instala en el perfil del usuario) y al desinstalar **no** borra `%LOCALAPPDATA%\tgshare`
(sesión de Telegram, índice y descargas).

`tgshare.spec` añade a mano el runtime de GTK (typelibs, DLL, iconos Adwaita, cargadores de imágenes, esquemas)
porque los hooks de PyInstaller no incluyen `Gtk-4.0` de forma fiable. Si actualizas MSYS2 y aparece
`Namespace Gtk not available`, revisa la lista `TYPELIBS`/`DLLS` del spec.

No se firma el ejecutable: Windows SmartScreen avisará de «editor desconocido» hasta que se firme con un
certificado de código.

## Linux (`packaging/linux/`)

Flatpak (runtime GNOME, que ya incluye GTK4, libadwaita y PyGObject):

```sh
flatpak install --user flathub org.gnome.Platform//48 org.gnome.Sdk//48
flatpak-builder --user --install --force-clean build-flatpak packaging/linux/io.github.tgshare.yaml
flatpak run io.github.tgshare
```

Las dependencias de Python se descargan de PyPI al construir (vale para uso local; para Flathub habría que
fijarlas con `flatpak-pip-generator`). La bandeja del sistema (`pystray`) no se incluye en el Flatpak: al cerrar
la ventana la aplicación sale. Alternativa sin Flatpak: ver «Instalar el cliente» en el README principal.

## Traducciones del empaquetado

Los textos del `.desktop` y del `metainfo.xml` (`packaging/linux/`) se traducen a mano ahí: no pasan por
`tgshare/common/locales`. El español es el texto base y el inglés va en `[en]` / `xml:lang="en"`. Al añadir un
idioma hay que tocar esos dos ficheros (lo comprueba `tests/test_packaging.py`).
