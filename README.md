# tgshare

Aplicación de escritorio, al estilo de SoulseekQt, que comparte los archivos de **tus grupos y canales de
Telegram** con otros usuarios de la red tgshare. Solo se comparte un índice (nombres, tamaños, duraciones): los
archivos siguen en Telegram y se envían bajo demanda, directamente entre usuarios.

```
 tú ──(WSS)──► hub  ◄──(WSS)── otro usuario        búsquedas, lista de usuarios
 tú ◄════════ TCP directo / inverso / relé ════════► otro usuario        transferencias
```

Funciona en **Windows y Linux** (interfaz GTK4 + libadwaita).

## Léelo antes de usarlo

1. **Tu cuenta de Telegram.** tgshare actúa como cliente no oficial y descarga archivos en nombre de otros
   usuarios. Un uso intensivo puede provocar límites o el bloqueo de la cuenta. Usa una **cuenta secundaria**,
   mantén el límite diario (Ajustes → Transferencias) y no compartas `telegram.session`: da acceso completo a tu
   cuenta.
2. **Qué estás compartiendo.** Compartir un grupo privado hace su contenido visible a *cualquier* usuario de la
   red, no solo a sus miembros. Puede violar la confianza del grupo y derechos de terceros; eres responsable de
   lo que compartes. Los chats con contenido protegido nunca se comparten.
3. **Las transferencias entre usuarios van sin cifrar.** La conexión con el hub sí va cifrada (WSS), pero los
   archivos viajan por TCP en claro entre los dos usuarios (o por el relé del hub, que además *los ve pasar*).
   Quien opere el hub puede desactivar el relé.
4. **Tu IP.** Para conectar directamente, los otros usuarios ven tu IP. La contraseña de tu cuenta tgshare no
   se guarda en el disco: se pide en cada arranque.
5. **`api_id` propio.** Cada usuario crea el suyo en <https://my.telegram.org> → «API development tools». El
   asistente de primer arranque lo pide; nunca va incluido en el programa.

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

El asistente pide, por orden: tu `api_id`/`api_hash` → teléfono → código de Telegram → contraseña de dos pasos
(si la tienes) → dirección del hub, nombre de usuario y contraseña de tgshare. Después, en la pestaña
**Compartidos**, «Elegir chats…» y «Guardar e indexar».

Varias instancias en el mismo PC: `tgshare-gui --data-dir /ruta/otra`. Los datos están en
`%LOCALAPPDATA%\tgshare` (Windows) o `~/.local/share/tgshare` (Linux). También hay una CLI sin interfaz
(`tgshare --help`).

**Puertos:** tgshare escucha en un puerto TCP (Ajustes → Red; 0 = automático) y lo abre con UPnP si el router lo
permite. Si no, las conexiones salen por modo inverso o por el relé del hub, más lentas.

## Instalar un hub

Cualquiera puede operar su propio hub; los clientes eligen a cuál conectarse (`--hub` o Ajustes). Necesitas un
servidor con Docker y un dominio.

```sh
cd deploy
cp .env.example .env        # editar HUB_DOMAIN (p. ej. hub.midominio.org) y RELAY_HOST
docker compose up -d --build
```

- Caddy obtiene el certificado y publica `wss://HUB_DOMAIN` (puertos 80 y 443).
- El relé TCP de respaldo queda en el puerto **8766** (ábrelo en el cortafuegos). Para desactivarlo, añade
  `--no-relay` en `docker-compose.yml`: los clientes sin puertos abiertos solo podrán conectar si uno de los dos
  tiene el puerto accesible.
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
