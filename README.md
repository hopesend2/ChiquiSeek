# ChiquiSeek

<img src="packaging/icon.png" width="96" align="right" alt="Icono de ChiquiSeek">

*(El paquete de Python, los comandos `tgshare`/`tgshare-gui` y la carpeta de datos conservan el nombre interno «tgshare»; `chiquiseek` y `chiquiseek-gui` son alias.)*

Aplicación de escritorio, al estilo de SoulseekQt, que comparte los archivos de **tus grupos y canales de
Telegram** con otros usuarios de la red tgshare. Solo se comparte un índice (nombres, tamaños, duraciones): los
archivos siguen en Telegram y se envían bajo demanda, directamente entre usuarios.

```
 tú ──(WSS)──► hub de la red ◄──(WSS)── otro usuario     búsquedas, lista de usuarios
 tú ◄════════ TCP directo / inverso / relé ════════► otro usuario        transferencias
```

Funciona en **Windows y Linux** (interfaz GTK4 + libadwaita).

Además de tus chats de Telegram puedes compartir **carpetas de tu disco**, descargar un mismo archivo desde
varios usuarios (si uno falla, sigue con otro), chatear en **salas** y por **mensaje privado**, y apuntar
búsquedas a tu **lista de deseos** para que se repitan solas.

## Léelo antes de usarlo

1. **Tu cuenta de Telegram.** tgshare actúa como cliente no oficial y descarga archivos en nombre de otros
   usuarios. Un uso intensivo puede provocar límites o el bloqueo de la cuenta. Usa una **cuenta secundaria**,
   mantén el límite diario (Ajustes → Transferencias) y no compartas `telegram.session`: da acceso completo a tu
   cuenta.
2. **Qué estás compartiendo.** Compartir un grupo privado hace su contenido visible a *cualquier* usuario de la
   red, no solo a sus miembros. Puede violar la confianza del grupo y derechos de terceros; eres responsable de
   lo que compartes. Los chats con contenido protegido nunca se comparten.
3. **Las transferencias entre usuarios van cifradas** (X25519 + ChaCha20-Poly1305, ligadas al token que reparte
   el hub): quien escuche la red, y el propio relé, solo ven bytes ilegibles. Además cada usuario tiene una
   **clave de identidad** (`identity.key`, no la pierdas ni la compartas) que se fija la primera vez que
   conectas con alguien, como en SSH: si luego cambia, la conexión se bloquea y se te avisa, así ni el hub puede
   hacerse pasar por un usuario que ya conoces. **Límite:** si el hub mintiera justo en el primer contacto con
   alguien, se fijaría una clave falsa; para estar seguro compara vuestras *huellas* (Ajustes → Usuarios) por
   otra vía. La versión anterior (sin cifrado) ya no es compatible: todos deben actualizar a la vez.
4. **Tu IP.** Para conectar directamente, los otros usuarios ven tu IP. La contraseña de tu cuenta tgshare no
   se guarda en el disco: se pide en cada arranque.
5. **`api_id` propio.** Cada usuario crea el suyo en <https://my.telegram.org> → «API development tools». El
   asistente de primer arranque lo pide; nunca va incluido en el programa.

## Modo Soulseek

Además de la red ChiquiSeek (hub), la aplicación puede conectarse a la **red pública de Soulseek**, sin servidor
propio: en el asistente o en *Ajustes → Soulseek* activas la red, escribes un usuario y una contraseña (si el
nombre está libre, la cuenta se crea sola) y desde ese momento buscas, exploras, chateas y descargas allí, y los
demás usuarios de Soulseek pueden ver y descargar lo que compartas.

- **Es público y no va cifrado.** Todo lo que compartas, también los canales y grupos de Telegram que elijas, lo
  verá cualquier usuario de Soulseek, y las transferencias viajan sin cifrar. La aplicación muestra este aviso la
  primera vez que activas la red.
- Lo que sale a Soulseek son solo nombres de archivo con el alias que elegiste (`@@Alias\Carpeta\archivo`).
  Tu teléfono, tu id, tu @usuario, los ids de chat y las rutas de tu disco **nunca** salen (hay tests que lo
  comprueban: `tests/test_slsk_security.py`).
- Los archivos de Telegram se suben a Soulseek mientras se descargan de Telegram; cuentan para tu límite diario.
- La contraseña de Soulseek no se guarda en el disco: se pide al arrancar.
- Los huecos de subida de Soulseek son independientes de los de la red ChiquiSeek.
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
(si la tienes) → nombre de usuario y contraseña de tgshare (el hub de la red va por defecto). Después, en la pestaña
**Compartidos**, «Elegir chats…» y «Guardar e indexar».

Varias instancias en el mismo PC: `tgshare-gui --data-dir /ruta/otra`. Los datos están en
`%LOCALAPPDATA%\tgshare` (Windows) o `~/.local/share/tgshare` (Linux). También hay una CLI sin interfaz
(`tgshare --help`).

**Puertos:** tgshare escucha en un puerto TCP (Ajustes → Red; 0 = automático) y lo abre con UPnP si el router lo
permite. Si no, las conexiones salen por modo inverso o por el relé del hub, más lentas.

## La red y el hub (solo para quien la opere)

Como en SoulseekQt, **los usuarios no montan ningún servidor**: instalan el cliente, eligen un nombre y ya están
en la red. El *hub* es el equivalente al servidor de Soulseek: lo opera quien mantiene la red (una sola vez) y por
él pasan los logins, las búsquedas y la presentación entre usuarios. **Nunca pasan archivos por él**, salvo el relé
opcional de último recurso.

El cliente trae una dirección de hub por defecto (`DEFAULT_HUB_URL` en `tgshare/client/config.py`; vacía hasta que
se publique uno, y entonces el asistente la pide). Quien quiera otra red usa «Avanzado» en el asistente o
`--hub wss://…`.

Para operar un hub hay tres niveles, de menos a más trabajo:

1. **Probar o jugar en tu red local:** `tgshare-hub` en cualquier PC (sin Docker ni dominio) y los clientes con
   `--hub ws://IP-DEL-PC:8765`. El cliente solo admite `ws://` sin cifrar en la red local.
2. **Amigos fuera de tu red, sin servidor de pago:** el mismo `tgshare-hub` en tu PC, expuesto con un túnel
   (Tailscale, Cloudflare Tunnel…) que te da una dirección `wss://`.
3. **Red pública:** un servidor pequeño con dominio. Con Docker:

```sh
cd deploy
cp .env.example .env        # editar HUB_DOMAIN (p. ej. hub.midominio.org) y RELAY_HOST
docker compose up -d --build
```

- Caddy obtiene el certificado y publica `wss://HUB_DOMAIN` (puertos 80 y 443).
- El relé TCP de respaldo queda en el puerto **8766** (ábrelo en el cortafuegos). Para desactivarlo, añade
  `--no-relay` en `docker-compose.yml`: los usuarios sin puertos abiertos solo podrán conectar si el otro tiene
  el suyo accesible.
- Los datos (usuarios con contraseña argon2id) están en el volumen `hub-data`. El hub **no guarda búsquedas ni
  IPs** en disco.
- Sin Docker: `pip install ".[hub]"` y `tgshare-hub --host 0.0.0.0 --port 8765 --db hub.db` (pon un proxy TLS
  delante: la contraseña viaja por esa conexión).
- Pensado para cientos o pocos miles de usuarios conectados: cada búsqueda se reparte a todos. En la prueba de
  carga (500 clientes, `tests/load/hub_load.py`) la búsqueda completa tarda ≈ 2,4 s (p95).

## Desarrollo

```sh
python -m venv .venv && .venv/Scripts/activate        # Linux: . .venv/bin/activate
pip install -e ".[dev,hub]"
pytest                    # sin red externa ni cuenta de Telegram; `pytest -m telegram` necesita una real
ruff check .
```

La interfaz necesita PyGObject (GTK 4.10+, libadwaita 1.4+). En Windows, instala
[MSYS2](https://www.msys2.org) y usa su Python de UCRT64 (ver [packaging/README.md](packaging/README.md)).
`tests/gui_smoke.py` es una prueba de humo manual de la interfaz. La arquitectura y las decisiones están en
[PLAN.md](PLAN.md).
