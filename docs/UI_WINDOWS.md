# tgshare — Sistema de ventanas (base para el rediseño)

> **Nota (2026-12-18):** el hub propio de ChiquiSeek (red «tgshare», `tgshare/hub`, relé, cifrado entre peers,
> huellas de identidad, descargas multi-fuente) se ha **eliminado**. La aplicación funciona solo sobre Soulseek.
> Las secciones de este documento que hablan del hub son históricas.


Inventario de todas las ventanas, pestañas y diálogos de la GUI actual, con sus datos, acciones, estados y
restricciones técnicas, para poder rediseñarlos con otra identidad visual **sin cambiar el comportamiento**.

- Estado: el rediseño «papel» (docs/tgshare/tgshare) ya está aplicado vía `gui/style.py` (CSS de GTK generado desde los tokens, tema claro/oscuro automático). Las secciones sobre «estilo actual» describen el punto de partida original. Todo el texto está en español.
- Capturas reales en [`docs/ui/`](ui/) (generadas con `python tests/gui_smoke.py --shots docs/ui`; ver §11).
- Código: `tgshare/client/gui/`. La lógica sin GTK está en `gui/models.py` (testeada) y no hay que tocarla
  para un cambio visual.

---

## 1. Mapa general

```
Aplicación (1 proceso, 1 ventana principal)
├── MainWindow  1100×700  (redimensionable)
│   ├── HeaderBar: [ViewSwitcher con 6 páginas] ........ [menú ☰]
│   ├── Páginas:  Buscar · Compartidos · Explorar · Transferencias · Deseos · Chat
│   ├── Barra de estado inferior (4 textos)
│   └── Toasts (avisos efímeros de 5 s)
├── Diálogos modales sobre MainWindow
│   ├── Wizard (asistente de alta)            460×560   5 pasos
│   ├── ChatSelector (qué compartir)          860×600
│   ├── SettingsDialog (Ajustes)              560×640   3 páginas
│   ├── Confirmaciones (MessageDialog)        tamaño automático
│   ├── Salas públicas (MessageDialog + lista)
│   └── Selectores de archivo/carpeta (nativos del sistema)
└── Icono de bandeja (menú: Mostrar tgshare / Salir)
```

Flujo de primera ejecución: `Wizard` (api → teléfono → código → [2FA] → cuenta) → `MainWindow` →
`ChatSelector` desde Compartidos. El asistente también se reabre desde el menú ☰ → «Cuenta y Telegram…».

## 2. Ventana principal (`main_window.py`)

| Zona | Contenido |
|---|---|
| Cabecera | `ViewSwitcher` (política ancha: icono + texto) como título; a la derecha botón de menú ☰ con **Ajustes**, **Cuenta y Telegram…**, **Salir** |
| Cuerpo | `ViewStack` con 6 páginas (tabla siguiente) |
| Pie | 4 etiquetas tenues en fila: `Hub: …` · `Telegram: …` · `Puerto: …` · `N archivos compartidos` |
| Superpuesto | `ToastOverlay`: mensajes de 5 s (errores de descarga, «Buscando 1 deseo(s)…», etc.) |

| Página (id) | Título | Icono | Captura |
|---|---|---|---|
| `search` | Buscar | `system-search-symbolic` | [main-search](ui/main-search.png) |
| `shared` | Compartidos | `folder-symbolic` | [main-shared](ui/main-shared.png) |
| `browse` | Explorar | `avatar-default-symbolic` | [main-browse](ui/main-browse.png) |
| `transfers` | Transferencias | `folder-download-symbolic` | [main-transfers](ui/main-transfers.png) |
| `wishes` | Deseos | `starred-symbolic` | [main-wishes](ui/main-wishes.png) |
| `chat` | Chat | `user-available-symbolic` | [main-chat](ui/main-chat.png) |

Textos de la barra de estado (estados posibles):

- Hub: `conectado como X` · `desconectado (motivo)`
- Telegram: `sin configurar` · `falta iniciar sesión` · `conectado` · `sin conexión`
- Puerto: `abierto (UPnP)` · `cerrado` · `…`
- Compartidos: contador de archivos.

Comportamiento: al pulsar cerrar, la ventana **se oculta a la bandeja** si `pystray` está disponible; si no,
sale de la aplicación. Salir real solo desde el menú o la bandeja.

## 3. Buscar (`search_tab.py`) — [captura](ui/main-search.png)

- **Barra superior:** campo de búsqueda (`SearchEntry`) + botón primario «Buscar». Intro también busca.
- **Pestañas de búsqueda** (`TabView` + `TabBar`, cerrables): una por consulta; el título es el texto buscado.
  Sin pestañas se muestra un texto de ayuda centrado.
- **Dentro de cada pestaña:** dos desplegables de filtro —tamaño (*Cualquier tamaño, ≥1 MB, ≥10 MB, ≥100 MB,
  ≥1 GB*) y tipo (*Todos, Audio, Vídeo, Documentos, Fotos*)— y a la derecha «X de Y resultados».
- **Tabla de resultados** (columnas): Usuario · Carpeta · Archivo · Tamaño · Duración · Huecos · Cola.
  Tamaño, Duración, Huecos y Cola van alineados a la derecha.
- **Acciones:** doble clic = descargar (reúne fuentes alternativas del mismo archivo para reintentar con otro
  usuario); menú contextual: *Descargar*, *Explorar a X*, *Mensaje privado a X*, *Ignorar a X* (pide confirmación).
- **Estados:** sin pestañas (ayuda) · buscando · resultados · sin resultados · hub desconectado (toast).
- **Volumen esperado:** miles de filas por búsqueda (la tabla está virtualizada).

## 4. Compartidos (`shared_tab.py`) — [captura](ui/main-shared.png)

- Botones: **Elegir chats…** (primario, abre `ChatSelector`) · **Reindexar** · **Exportar lista…** (guardar
  archivo); a la derecha totales «N archivos · N carpetas · tamaño».
- **Árbol** (Nombre · Tamaño · Duración): nivel 1 = chat o carpeta local (con su alias); niveles siguientes =
  carpetas/archivos virtuales. Los archivos no existen en disco (salvo los de carpeta local); es un índice.
- **Progreso de indexado:** barra + texto («Indexando «Música»: N archivos…») visibles solo mientras indexa.
- Estado vacío: árbol vacío (hoy sin texto de ayuda → oportunidad de diseño).

## 5. Explorar (`browse_tab.py`) — [captura](ui/main-browse.png)

- Fila: campo «usuario» + botón primario **Explorar** + **Descargar selección**.
- Línea de estado tenue («Explorando a alicia…», «alicia comparte N archivos», errores como «usuario sin
  conexión»).
- Árbol del usuario remoto (Nombre · Tamaño · Duración). Doble clic o menú: descargar; sobre una carpeta
  descarga todos sus archivos. Se abre también desde Buscar → *Explorar a X*.

## 6. Transferencias (`transfers_tab.py`) — [captura](ui/main-transfers.png)

- Barra: **Pausar** · **Reanudar** · **Cancelar** · **Abrir carpeta** · **Limpiar terminadas** (se habilitan según
  la selección). El mismo conjunto en menú contextual.
- Tabla única de descargas y subidas: ↓/↑ · Archivo · Usuario · Tamaño · **Progreso** (%, barra o texto) ·
  Estado · Velocidad.
- **Estados:** en cola · conectando · descargando · pausada · terminada · fallida · cancelada, con sufijo de
  modo de conexión: *directo*, *inverso*, *relé*. Los fallos llevan motivo (disco lleno, usuario sin conexión,
  archivo cambiado, límite diario…).
- Se actualiza varias veces por segundo mientras hay transferencias activas (no debe parpadear ni perder la
  selección).

## 7. Deseos (`wishlist_tab.py`) — [captura](ui/main-wishes.png)

Búsquedas automáticas que se repiten cada *N* minutos y avisan si aparecen resultados nuevos.

- Fila: campo + **Añadir deseo** + **Buscar ahora**; texto de ayuda.
- **Lista de deseos** (tarjetas `boxed-list`): interruptor activo/inactivo · texto · papelera.
- **Tabla «Encontrado»:** Deseo · Usuario · Carpeta · Archivo · Tamaño. Doble clic/menú: descargar.
- Un resultado nuevo genera un toast y un contador.

## 8. Chat (`chat_tab.py`) — [captura](ui/main-chat.png)

Tres columnas:

1. **Barra lateral (230 px):** campo «Entrar en una sala…», lista de conversaciones (`# sala`, `@ usuario`,
   contador de no leídos entre paréntesis) y botón **Salas públicas…**.
2. **Centro:** título de la conversación + botón cerrar; área de mensajes de solo lectura (texto plano,
   líneas del sistema entre guiones largos «— alicia entra en la sala —»); campo de entrada («Escribe un
   mensaje y pulsa Intro…»). Límite: 500 caracteres por mensaje.
3. **Derecha (170 px):** «En la sala», lista de usuarios (solo en salas, no en mensajes privados).

- **Salas públicas…:** diálogo con lista (nombre + «N usuario(s)»); activar una fila entra en la sala.
- Los mensajes privados se abren desde Buscar/Explorar (*Mensaje privado a X*) o al recibir uno.
- Límites del servidor: 10 salas por usuario, 1000 usuarios por sala, antiflood (5 mensajes, luego 1/s).
- Hoy los mensajes no tienen avatar, hora ni burbuja: es una oportunidad de rediseño importante.

## 9. Asistente de alta (`wizard.py`) — modal 460×560

Capturas: [api](ui/wizard-api.png) · [teléfono](ui/wizard-phone.png) · [código](ui/wizard-code.png) ·
[2FA](ui/wizard-password.png) · [cuenta](ui/wizard-account.png).

Pila de páginas con transición lateral. Cada página: título, texto explicativo, campos, **un** botón de acción,
etiqueta de error en rojo bajo los campos; mientras trabaja, el botón queda deshabilitado (estado «ocupado»).

| Paso | Campos | Notas |
|---|---|---|
| `api` | `api_id`, `api_hash` (oculto) | Se obtienen en my.telegram.org; se explica con un enlace |
| `phone` | Teléfono con prefijo (+34…) | El teléfono **nunca sale del PC** (privacidad) |
| `code` | Código recibido | |
| `password` | Contraseña de verificación en dos pasos | Solo si la cuenta tiene 2FA |
| `account` | Usuario · Contraseña (6–128) · interruptor «Crear cuenta nueva» · desplegable «Avanzado» con dirección del hub (`wss://…`) | «Avanzado» queda abierto si la app no trae un hub por defecto |

Pasos salteables según estado (`start` = `api`/`account`…). Al terminar cierra y la ventana principal conecta.

## 10. Elegir chats (`chat_selector.py`) — modal 860×600 — [captura](ui/chat-selector.png)

- Cabecera con título; campo de filtro; **tabla** con una fila por chat/carpeta:
  Compartir (casilla) · Título · Tipo (*Grupo, Supergrupo, Canal, Carpeta local*) · Alias (campo editable) ·
  Tipos de archivo (botón con popover de 4 casillas: audio, vídeo, documentos, fotos).
- Barra inferior: **Añadir carpeta…** · **Quitar carpeta** · estado («Cargando tus chats…») · **Cancelar** ·
  **Guardar e indexar** (primario).
- **Avisos:** al marcar por primera vez un grupo/supergrupo sale una advertencia de privacidad (los miembros
  del grupo no sabrán que se comparte el índice); al desmarcar uno ya compartido, confirmación.

## 11. Ajustes (`settings_dialog.py`) — `PreferencesWindow` 560×640

Guarda al cerrar. Tres páginas con icono: [General](ui/ajustes-general.png) ·
[Transferencias](ui/ajustes-transferencias.png) · [Usuarios](ui/ajustes-usuarios.png).

- **General → Descargas:** carpeta de descargas (campo + botón selector). **Red:** puerto (0–65535, 0 = auto),
  UPnP (interruptor), servidor hub (URL `wss://…`; cambios de red se aplican al reiniciar).
- **Transferencias → Límites:** subidas simultáneas, descargas simultáneas, velocidad de subida y de bajada
  (KB/s, 0 = sin límite), límite diario de lectura de Telegram (GB), caché (GB), repetir deseos cada N min.
- **Usuarios:** lista de ignorados (cada uno con «Dejar de ignorar»); **Tu identidad** (huella propia seleccionable) y **Huellas de otros usuarios** (cada una con «Olvidar»).

## 12. Otros elementos

- **Confirmaciones** (`widgets.confirm`): título, texto, botón cancelar + botón de acción (a veces destructivo).
- **Selectores de archivo/carpeta:** diálogos nativos del sistema (`Gtk.FileDialog`); no son rediseñables.
- **Bandeja del sistema:** icono + menú «Mostrar tgshare» / «Salir» (no existe en algunos escritorios Linux).
- **Toasts:** texto corto, 5 s, sin botón de acción.

## 13. Estilo actual (punto de partida)

| Aspecto | Hoy |
|---|---|
| Toolkit | GTK4 ≥ 4.10 + libadwaita ≥ 1.4 (PyGObject) |
| Tema | Adwaita claro/oscuro del sistema; **sin CSS propio** |
| Color de acento | Azul Adwaita (`suggested-action`) |
| Clases CSS usadas | `suggested-action`, `flat`, `dim-label`, `heading`, `title-2`, `error`, `boxed-list`, `navigation-sidebar`, `pill` |
| Clase propia sin estilo | `data-table` (puesta en todas las tablas; gancho listo para CSS) |
| Tipografía | La del sistema |
| Iconos | Simbólicos del tema del sistema (nombres en §2) |
| Icono de la app | `packaging/icon.svg`: círculo azul + avión de papel blanco (PNG/ICO en `packaging/`) |
| Densidad | Tablas compactas; márgenes de 8 px; todo en una sola fila de botones por pestaña |

## 14. Restricciones técnicas para el rediseño

1. **Se puede cambiar casi todo con CSS**: hoy no existe ningún `Gtk.CssProvider`; habría que crearlo en
   `activate()` de `gui/app.py` con `Gtk.StyleContext.add_provider_for_display` (y empaquetar el `.css`).
   Los nombres de clase de §13 son los ganchos.
2. **Tablas** = `Gtk.ColumnView` virtualizado (`widgets.Table`). Mantenerlas así: hay búsquedas de miles de filas
   y transferencias que se refrescan continuamente. Cambiar el aspecto de las celdas es fácil; cambiar a
   `ListBox` o a tarjetas no lo es.
3. **No bloquear el hilo de GTK:** el núcleo corre en otro hilo asyncio y avisa con eventos por `GLib.idle_add`
   (`bridge.py`). Los widgets solo se tocan desde el hilo principal.
4. **Separación:** el núcleo (`tgshare/client/*` salvo `gui/`) no importa GTK. Un rediseño no debe añadir
   dependencias de GTK al núcleo ni lógica de negocio a los widgets.
5. **Multiplataforma:** Windows 11 (MSYS2/GTK empaquetado con PyInstaller) y Linux (Flatpak). Evitar fuentes
   o iconos que no vengan con GTK; añadir recursos exige tocar `packaging/tgshare.spec` y el Flatpak.
6. **Libadwaita:** `Adw.MessageDialog` y `Adw.PreferencesWindow` están *deprecated* desde 1.6 (funcionan;
   sustitutos: `Adw.AlertDialog`, `Adw.PreferencesDialog`, requieren libadwaita ≥ 1.5/1.6). Un rediseño puede
   migrarlos, pero subiría el mínimo de versión.
7. **Idioma:** textos en español sin sistema de traducción; si se quiere multi-idioma, centralizar cadenas primero.
8. **Accesibilidad:** todo es navegable por teclado hoy (Intro busca, doble clic ≈ activar). Mantener contraste
   suficiente al cambiar colores y no depender solo del color para los estados de transferencia.
9. **Privacidad:** la interfaz nunca debe mostrar el teléfono, id ni @usuario de Telegram de otros (solo el
   nombre de usuario de tgshare); las capturas de este documento usan cuentas de prueba.

## 15. Puntos débiles actuales (ideas para el rediseño)

- Barra de estado inferior muy discreta: el estado de hub/Telegram/puerto es lo primero que un usuario
  necesita cuando «no encuentra nada»; podría ser un indicador en la cabecera con color.
- Pestañas sin estados vacíos (Compartidos, Transferencias, Explorar) y sin guía de «qué hago ahora».
- Chat sin marcas de hora, avatares ni distinción visual de mensajes propios/ajenos/sistema.
- Tablas densas y uniformes: el tipo de archivo (audio/vídeo/…) no tiene icono; el progreso de transferencias
  es solo un porcentaje.
- El flujo de primera vez son 5 pantallas idénticas; se puede hacer más guiado (progreso «paso 2 de 5»,
  ilustración, ayuda para api_id/api_hash).
- Elegir chats es una tabla con 5 columnas de formulario; en pantallas pequeñas queda apretada.
- Sin modo compacto ni vista de tarjetas para resultados.

## 16. Cómo regenerar las capturas

Requiere GTK4 + libadwaita + PyGObject (en Windows, el Python de MSYS2 UCRT64; ver `packaging/README.md`):

```bash
tgshare-hub --port 8799 --relay-port 8798 --db hub.db          # terminal 1
PYTHONPATH=. python tests/gui_smoke.py --shots docs/ui          # terminal 2
```

El script crea dos usuarios de prueba (alicia y bruno) con archivos falsos, recorre todas las pantallas y
guarda un PNG por pantalla (renderizado por GTK, no es captura de pantalla). Tras un rediseño, volver a lanzarlo
sirve además como prueba de humo: debe seguir terminando con «9/9 comprobaciones correctas».
