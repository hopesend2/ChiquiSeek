# ChiquiSeek

<img src="packaging/icon.png" width="96" align="right" alt="Icono de ChiquiSeek">

*(El paquete de Python, los comandos `tgshare`/`tgshare-gui` y la carpeta de datos conservan el nombre interno «tgshare»; `chiquiseek` y `chiquiseek-gui` son alias.)*

Aplicación de escritorio, al estilo de SoulseekQt, que comparte los archivos de **tus grupos y canales de
Telegram** (y carpetas de tu disco) en la **red pública de Soulseek**. Solo se publica un índice (nombres,
tamaños, duraciones): los archivos siguen en Telegram y se envían bajo demanda a quien los pida.

```
 tú ◄──────── red Soulseek (servidor público + conexiones directas) ────────► otro usuario
```

Funciona en **Windows y Linux** (interfaz GTK4 + libadwaita).

Puedes buscar y explorar a otros usuarios, descargar, chatear en **salas** y por **mensaje privado**, y apuntar
búsquedas a tu **lista de deseos** para que se repitan solas.

## Léelo antes de usarlo

1. **Tu cuenta de Telegram.** tgshare actúa como cliente no oficial y descarga archivos en nombre de otros
   usuarios. Un uso intensivo puede provocar límites o el bloqueo de la cuenta. Usa una **cuenta secundaria**,
   mantén el límite diario (Ajustes → Transferencias) y no compartas `telegram.session`: da acceso completo a tu
   cuenta.
2. **Qué estás compartiendo.** Compartir un grupo privado hace su contenido visible a *cualquier* usuario de la
   red, no solo a sus miembros. Puede violar la confianza del grupo y derechos de terceros; eres responsable de
   lo que compartes. Los chats con contenido protegido nunca se comparten.
3. **Soulseek es público y no va cifrado.** Todo lo que compartas lo verá cualquier usuario de Soulseek y las
   transferencias viajan sin cifrar.
4. **Tu IP.** Para conectar directamente, los otros usuarios ven tu IP. La contraseña de Soulseek nunca se
   guarda en claro (ver «Soulseek»).
5. **`api_id` propio.** Cada usuario crea el suyo en <https://my.telegram.org> → «API development tools». El
   asistente de primer arranque lo pide; nunca va incluido en el programa.

## Soulseek

En el asistente o en *Ajustes → Soulseek* escribes un usuario y una contraseña (si el nombre está libre, la
cuenta se crea sola) y desde ese momento buscas, exploras, chateas y descargas allí, y los demás usuarios pueden
ver y descargar lo que compartas.

- La aplicación muestra un aviso sobre la publicidad de lo compartido la primera vez que activas la red.
- Lo que sale a Soulseek son solo nombres de archivo con el alias que elegiste (`@@Alias\Carpeta\archivo`).
  Tu teléfono, tu id, tu @usuario, los ids de chat y las rutas de tu disco **nunca** salen (hay tests que lo
  comprueban: `tests/test_slsk_security.py`).
- Los archivos de Telegram se suben a Soulseek mientras se descargan de Telegram; cuentan para tu límite diario.
- En Windows la contraseña de Soulseek se recuerda cifrada (DPAPI: solo tu usuario de Windows puede descifrarla) y la
  aplicación entra sola al abrirse; se desactiva en Ajustes → Soulseek. En Linux se pide en cada arranque.
- Compartir material con derechos de autor puede ser ilegal en tu país; el riesgo es tuyo.

La aplicación es software libre bajo **GPL-3.0-or-later** (ver `LICENSE`; la usa `aioslsk`, que es GPL).

## Instalar el cliente

### Windows

Descarga `tgshare-setup-<versión>.exe` (instalador) o `tgshare-<versión>-win64.zip` (portable: descomprimir y
ejecutar `tgshare.exe`). No hace falta instalar Python ni GTK. Para generar estos archivos, ver
[packaging/README.md](packaging/README.md).

### Linux

- **Flatpak** (recomendado): `flatpak-builder --user --install --force-clean build packaging/linux/io.github.tgshare.yaml`
  y después `flatpak run io.github.tgshare`.
- **Desde el código**, con los paquetes del sistema:
  ```sh
  sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 python3-venv     # Debian/Ubuntu
  # sudo dnf install python3-gobject gtk4 libadwaita                        # Fedora
  python3 -m venv --system-site-packages .venv && . .venv/bin/activate
  pip install .            # añade ".[tray]" para el icono de bandeja
  tgshare-gui
  ```

### Primer arranque

El asistente pide, por orden: tu `api_id`/`api_hash` → **código QR** (escanéalo en Telegram: Ajustes → Dispositivos → Vincular dispositivo; también hay opción de teléfono + código) → contraseña de dos pasos
(si la tienes) → usuario y contraseña de Soulseek. Después, en la pestaña
**Compartidos**, «Elegir chats…» y «Guardar e indexar».

Varias instancias en el mismo PC: `tgshare-gui --data-dir /ruta/otra`. Los datos están en
`%LOCALAPPDATA%\tgshare` (Windows) o `~/.local/share/tgshare` (Linux). También hay una CLI sin interfaz
(`tgshare --help`).

**Idioma:** español e inglés. Por defecto se usa el del sistema; se cambia en Ajustes → Red → Idioma (se aplica al
reiniciar), con `--lang es|en` o con la variable `TGSHARE_LANG`.

**Puerto:** Soulseek escucha en un puerto TCP (Ajustes → Soulseek; 0 = automático) y se abre con UPnP si el router
lo permite (Ajustes → Red).

## Desarrollo

```sh
python -m venv .venv && .venv/Scripts/activate        # Linux: . .venv/bin/activate
pip install -e ".[dev]"
pytest                    # sin red externa ni cuenta de Telegram; `pytest -m telegram` necesita una real
ruff check .
```

La interfaz necesita PyGObject (GTK 4.10+, libadwaita 1.4+). En Windows, instala
[MSYS2](https://www.msys2.org) y usa su Python de UCRT64 (ver [packaging/README.md](packaging/README.md)).
La arquitectura vigente está en [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md); el historial de versiones, en
[CHANGELOG.md](CHANGELOG.md). El plan original (histórico, incluye partes que ya no existen) está en
[docs/historico/PLAN-v1.md](docs/historico/PLAN-v1.md).
