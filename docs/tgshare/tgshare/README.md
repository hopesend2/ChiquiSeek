# tgshare — sistema visual (rediseño)

Base visual nueva para la GUI de tgshare. Cambia la identidad (color, tipografía, forma, densidad y estados), pero **no el comportamiento**: mismas ventanas, mismas pestañas, mismas acciones y mismos datos que describe `UI_WINDOWS.md`.

## Idea

tgshare comparte archivos entre personas de confianza. La interfaz debe sentirse como un **estante de trabajo**, no como un panel de administración: superficies cálidas tipo papel, tinta oscura y un único color de acento terracota (el "papel" de la marca, ligado al avión de papel del icono). Nada de degradados, nada de tarjetas decorativas.

Tres principios:

1. **Estado visible sin buscarlo.** Hub, Telegram y puerto dejan de estar en un pie discreto: son un indicador en la cabecera, con color y texto.
2. **Claridad antes que densidad.** Las tablas siguen siendo compactas (son miles de filas), pero cada fila tiene jerarquía: nombre fuerte, metadatos tenues, cifras alineadas.
3. **El color nunca es el único canal.** Cada estado de transferencia lleva icono y texto.

## Color

Dos temas: claro (por defecto en papel) y oscuro. Los nombres de token describen el *papel* del color, no el valor.

| Token | Uso |
|---|---|
| `bg-000` / `bg-100` / `bg-200` | Superficie elevada (tablas, diálogos) / fondo de página / barra lateral y pie |
| `ink`, `ink-muted` | Texto principal / texto secundario (metadatos, pie, «dim-label») |
| `line` | Separadores y bordes de tarjetas. Decorativo: nunca es el único indicador de foco |
| `accent`, `on-accent` | Botón primario («suggested-action»), pestaña activa, selección |
| `accent-soft` | Fondo de selección de fila y de chip activo |
| `success`, `warning`, `error`, `info` | Estados: terminada, pausada o límite, fallida, directo/relé |

Reglas:
- Texto normal ≥ 4,5:1 sobre su fondo en **ambos** temas; texto grande y bordes de control ≥ 3:1.
- El acento terracota se usa solo para la acción principal de cada pestaña y para lo seleccionado. Si todo es acento, nada lo es.
- En tema oscuro el acento es un melocotón claro con texto oscuro encima (no un terracota sobre fondo oscuro, que no llega a 4,5:1).

## Tipografía

- Familia: la del sistema (Adwaita Sans en Linux, Segoe UI Variable en Windows). **No se empaquetan fuentes**: el proyecto evita recursos que no vengan con GTK.
- Mono solo para tamaños, duraciones y velocidades en tablas (alineadas a la derecha).
- Escala corta: 12 / 13 / 14 / 15 / 20 px. Títulos de página en 20 px con peso 700; encabezados de bloque en 15 px.

## Forma, espacio y densidad

- Radios: 6 px (controles y chips), 10 px (tarjetas de lista, diálogos), 14 px (superficies grandes), pastilla para contadores.
- Espaciado en pasos de 4 px: 4, 8, 12, 16, 24, 32.
- Tablas: fila de 28 px en modo normal. Cabecera de tabla en `ink-muted`, en mayúsculas pequeñas solo si cabe sin ruido.
- Barra de herramientas: los botones se agrupan en dos bloques (acción primaria a la izquierda, operaciones sobre la selección a la derecha) en vez de una fila plana.

## Estados (transferencias, conexión, Telegram)

Cada estado combina **icono simbólico + texto + color**:

| Estado | Color | Icono (símbolico GTK) | Texto |
|---|---|---|---|
| En cola / conectando | `ink-muted` | `content-loading-symbolic` | En cola · Conectando |
| Descargando / subiendo | `info` | `media-playback-start-symbolic` / `go-up-symbolic` | Descargando · Subiendo |
| Pausada / límite diario | `warning` | `media-playback-pause-symbolic` | Pausada · Límite diario |
| Terminada | `success` | `emblem-ok-symbolic` | Terminada |
| Fallida / cancelada | `error` / `ink-muted` | `dialog-error-symbolic` / `process-stop-symbolic` | Fallida · Cancelada |

Sufijo de modo de conexión en texto: *directo*, *inverso*, *relé*. La barra de progreso va acompañada del porcentaje.

## Chat

- Mensajes propios alineados a la derecha con fondo `accent-soft`; ajenos a la izquierda con `bg-000`; líneas del sistema centradas en `ink-muted`.
- Hora discreta (`caption`) junto al nombre, avatar con la inicial del usuario en un círculo de `accent-soft`.
- Límite de 500 caracteres visible solo cuando quedan menos de 50.

## Primera ejecución

Un único asistente con indicador «Paso 2 de 5» y una frase de ayuda por paso. El botón primario siempre al final, a la derecha.

## Iconografía

Símbolos del tema del sistema (`*-symbolic`), sin paquete propio. Si se añade un icono de marca, va en `assets/Marca/` como SVG de una tinta; su color se nombra en el README del grupo, porque `currentColor` no funciona en imágenes.

## Mapeo a GTK (ganchos existentes)

El código ya tiene las clases; el rediseño es un `Gtk.CssProvider` que se crea en `activate()` de `gui/app.py`:

- `suggested-action` → botón primario, pestaña y selección con `accent`.
- `data-table` (ya puesta en todas las tablas) → fila 28 px, separadores `line`, selección `accent-soft`.
- `navigation-sidebar`, `boxed-list`, `pill` → barra lateral `bg-200`, tarjetas de deseos con radio 10 px, contadores.
- `dim-label` → `ink-muted`; `error` → `error`; `heading` y `title-2` → escala de tipografía.
- Nueva clase `hub-status` para el indicador de cabecera (punto de color + texto).

## Lo que no cambia

- Las tablas siguen siendo `Gtk.ColumnView` virtualizadas; solo cambia el aspecto de las celdas.
- Atajos y gestos: Intro busca, doble clic descarga, menú contextual idéntico.
- Textos en español, sin sistema de traducción.
- Ninguna lógica entra en los widgets; el núcleo `tgshare/client/*` no importa GTK.

## Accesibilidad

- Navegación completa por teclado; foco visible con anillo de 2 px en `accent`.
- Contraste comprobado en tema claro y oscuro para texto, estados y bordes de control.
- Ninguna información depende solo del color.

## Pendiente

- Componentes con código real (botón, pestaña, fila de transferencia, mensaje de chat) cuando se traduzcan a GTK.
- Icono de la app en versión de una tinta (`packaging/icon.svg` existe en el repo, no se ha copiado aquí).
- Medir la tabla de búsqueda con miles de filas tras aplicar el CSS.
