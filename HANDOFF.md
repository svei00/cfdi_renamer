# HANDOFF — CFDI_Renamer: de herramienta personal a producto distribuible

> **Documento standalone.** Escrito por Fable (sesión de arquitectura, 2026-07-11)
> para que Sonnet 5 u Opus 4.8 implementen sin haber visto la conversación original.
> Modo de la sesión que lo produjo: solo análisis, cero código.

---

## 0. Ficha del proyecto (fuente de verdad operativa)

| Dato | Valor confirmado leyendo el repo |
|---|---|
| Ubicación | `D:\repos\CFDI_Renamer` |
| Código principal | `cfdi_renamer.py` (un solo archivo, ~370 líneas, Tkinter, stdlib pura, cero dependencias) |
| Launcher Windows | **`run_renamer.bat`** (NO `run.bat`) — verifica Python en PATH y lanza el script |
| Launcher Mac/Linux | `run_renamer.sh` |
| Script de build exe | **`buitld_exe.py`** — ⚠️ el nombre real del archivo tiene typo ("buitld"); `setup.md` lo referencia como `build_exe.py`. Renombrar en Fase 0 |
| Docs | `readme.md` (actualizado 2026-06-20, razonablemente al día) y `setup.md` (guía de instalación, parcialmente desactualizado) |
| Git | repo local + remoto `github.com/svei00/cfdi_renamer`, rama `main`, árbol limpio al momento de esta auditoría. **No existe `.gitignore`** (agregar: `build/`, `dist/`, `*.spec`, `__pycache__/`) |
| Exe existente | `dist/CFDI_Renamer.exe` (~13 MB, PyInstaller `--onefile --windowed`, construido 2026-06-20 con Python 3.14) |
| Config runtime | `%APPDATA%\CFDI_Renamer\config.json` — hoy solo guarda `last_folder` |
| Python de Svei | 3.14 (nota: para distribución considerar rebuild en 3.12 si un exe no arranca en máquinas viejas) |

**Proyectos que NO son este proyecto:** `cfdi-app` (PySide6, ML) e
`importar_xml_a_contabilidad` (Tkinter, importación CONTPAQi) son codebases
independientes. Comparten dominio "CFDI XML" pero CERO código. No asumas nada
de ellas al trabajar aquí.

---

## 1. Auditoría del código existente

### 1.1 Flujo actual (baseline al commit `72855cf`)

1. GUI Tkinter: botón "Select Folder" → `filedialog.askdirectory` (pre-seleccciona
   la última carpeta desde config.json) → botón "Process Files".
2. `CFDIRenamer.process_folder(folder)` itera **solo `*.pdf`** de la carpeta
   (no recursivo). Por cada PDF:
   - `is_already_renamed()` — regex de idempotencia; si ya cumple el patrón, skip.
   - Busca el XML del mismo stem; si no existe → warning.
   - `extract_data(xml)` — parsea con `xml.etree`, namespaces `cfdi` (cfd/4) y `nomina12`.
   - `generate_new_filename()` — arma el nombre nuevo.
   - Verifica colisión con destino existente → warning y skip.
   - Renombra PDF y luego XML con `Path.rename`.
3. Escribe log de texto humano `rename_log_YYYYMMDD_HHMMSS.txt` en la misma carpeta.

### 1.2 Dónde está hardcodeado el criterio (el corazón del refactor)

El criterio de Svei vive acoplado en **tres puntos** de `cfdi_renamer.py`:

| Función | Qué hardcodea |
|---|---|
| `determine_suffix(anchor_date, periodicidad)` | Mapa periodicidad→sufijo: Q1/Q2 quincena (día 1-15/16-31), S1-S5 semana (`ceil(día/7)`), C1-C3 catorcena, D1-D3 decena, J01-J31 diario (J=Jornal), mensual sin sufijo, bimestral `B`, desconocido→fallback Q# con warning |
| `generate_new_filename(data, ext)` | Plantilla fija `RFC-YYYY-MM[-sufijo].ext` |
| `is_already_renamed(filename)` | Regex `^[A-Z&Ñ]{3,4}\d{6}[A-Z0-9]{3}-\d{4}-\d{2}(-(Q[12]|S[1-5]|C[1-3]|D[1-3]|J\d{2}|B))?\.(pdf|xml)$` — acoplada 1:1 a la plantilla |

**Regla arquitectónica no negociable:** los tres deben generarse desde UNA misma
definición declarativa de criterio. Si el usuario cambia el criterio y la
idempotencia sigue siendo una regex del criterio viejo, la app renombra dos veces
o deja de reconocer sus propios archivos. Con criterios custom, la idempotencia
debe migrar de "el nombre matchea la regex" a "este archivo ya está registrado en
el log estructurado" (ver §4) usando el UUID como identidad.

**Decisiones ya tomadas por Svei (2026-06-20), respetarlas:**
- El mes/día ancla se toma de **`FechaFinalPago`** (periodo devengado, criterio
  contable unificado), con fallback a `FechaPago` si falta. Una quincena que cubre
  días 1-15 pero se paga el 16 archiva como Q1; una semana que cruza de mes archiva
  en el mes donde CIERRA.
- La periodicidad se **auto-detecta** de `nomina12:Receptor/@PeriodicidadPago`
  (catálogo SAT c_PeriodicidadPago), nunca del folio de CONTPAQi ni de su
  numeración de semanas global.

### 1.3 Campos del CFDI disponibles y hoy SIN usar (materia prima para criterios)

Extraídos hoy: `cfdi:Receptor/@Rfc`, `nomina12:Nomina/@FechaPago`,
`@FechaFinalPago`, `nomina12:Receptor/@PeriodicidadPago`.

Disponibles en el XML y sin usar:

| Campo | Ubicación en el XML | Nota |
|---|---|---|
| **UUID** | `tfd:TimbreFiscalDigital/@UUID` (namespace `http://www.sat.gob.mx/TimbreFiscalDigital`) | Único identificador **garantizado-único** por CFDI. Clave para unicidad y reversión |
| Serie / Folio | `cfdi:Comprobante/@Serie`, `@Folio` | CONTPAQi mete número de semana/quincena aquí |
| Fecha de emisión | `cfdi:Comprobante/@Fecha` | ISO con hora |
| RFC / Nombre emisor | `cfdi:Emisor/@Rfc`, `@Nombre` | Útil para carpetas multi-cliente |
| Nombre receptor | `cfdi:Receptor/@Nombre` | Empleado |
| Núm. empleado | `nomina12:Receptor/@NumEmpleado` | |
| FechaInicialPago / NumDiasPagados | `nomina12:Nomina` | |
| Total | `cfdi:Comprobante/@Total` | |
| Tipo de comprobante | `cfdi:Comprobante/@TipoDeComprobante` | `N` = nómina |
| ~~CURP~~ | `nomina12:Receptor/@Curp` | **EXCLUIDO por decisión de Svei** (privacidad, LFPDPPP) |
| ~~NSS~~ | `nomina12:Receptor/@NumSeguridadSocial` | **EXCLUIDO por decisión de Svei** |

### 1.4 Bugs, deuda técnica y supuestos frágiles

Ordenados por impacto para distribución a terceros:

1. **Sin rollback en rename parcial.** `pdf_file.rename()` y luego
   `xml_file.rename()`: si el segundo falla (archivo abierto, antivirus), el par
   queda despareado y el log solo registra el error. Fix: renombrar XML primero o
   revertir el PDF si el XML falla.
2. **XMLs huérfanos invisibles.** El loop itera `*.pdf`; un XML sin PDF no genera
   ni warning. Para contadores que a veces solo tienen XML, iterar ambos.
3. **Stats inconsistentes.** `total_checked` cuenta pares (PDFs), `renamed` cuenta
   archivos individuales (+2 por par). El summary confunde ("checked 10, renamed 20").
4. **Idempotencia por regex** (§1.2) — se rompe con criterios custom. Migrar a
   identidad por UUID + log estructurado.
5. **GUI se congela durante el proceso.** `process_files` corre en el hilo de la
   GUI con un `root.update()` antes. Carpeta con miles de pares → "No responde".
   Fase 2+: mover el trabajo a un `threading.Thread` con cola de mensajes al log.
6. **Solo CFDI 4.0.** Namespace hardcodeado `http://www.sat.gob.mx/cfd/4`. Nóminas
   timbradas bajo CFDI 3.3 (`.../cfd/3`) fallan con "RFC not found". Decisión:
   soportar ambos namespaces (barato: probar 4 y caer a 3).
7. **Colisiones mismo RFC+periodo** (dos CFDI del mismo empleado en el mismo
   periodo: recibo extraordinario, aguinaldo, corrección): hoy warning + skip, el
   usuario resuelve a mano. El sistema de criterios debe resolverlas (§3.4).
8. **`buitld_exe.py`** typo + `setup.md` referencia el nombre bueno que no existe.
9. **Sin `.gitignore`** — `build/`, `dist/`, `*.spec` acabarán en git.
10. **`--icon=NONE`** en el build — icono genérico de PyInstaller; para regalar o
    vender, se necesita un `.ico` propio (además reduce falsos positivos de antivirus
    la firma consistente de metadata: `--version-file`).
11. **Logs txt se acumulan** en la carpeta del usuario sin límite ni carpeta propia.
12. **La GUI se descompone al redimensionar la ventana.** Causas raíz concretas en
    `RenamerGUI`: (a) `geometry("800x600")` sin `root.minsize()` — se puede encoger
    hasta recortar controles; (b) todo el layout es `pack()` vertical en orden de
    creación, y pack recorta primero los widgets empacados al final: la etiqueta
    informativa inferior desaparece y el log colapsa al achicar; (c) en
    `folder_frame` el label de la ruta se empaca ANTES (side left) que el botón
    "Select Folder" (side right), así que una ruta larga —las rutas Nextcloud
    multi-cliente de Svei, mostradas desde el arranque por el last-path memory—
    consume el ancho y **empuja el botón fuera de la ventana**; (d) sin manejo de
    DPI: en pantallas con escalado 125/150% los widgets tk clásicos se ven
    diminutos y desalineados. Diseño correctivo en §5.

Lo que está BIEN y no hay que tocar: encoding utf-8 explícito en toda I/O,
manejo de errores de parseo XML por archivo (un XML corrupto no tumba el batch),
config en `%APPDATA%` (compatible con exe onefile), idempotencia como concepto,
log por corrida.

---

## 2. README — auditoría y contenido requerido

`readme.md` fue actualizado el 2026-06-20 y ya documenta la tabla de sufijos, la
auto-detección y el config.json. Sigue siendo insuficiente para un tercero:

**Desactualizado / inconsistente hoy:**
- `setup.md` referencia `build_exe.py` (no existe con ese nombre) y `README.md`/`SETUP.md`
  (los archivos reales están en minúsculas).
- Ninguno de los dos docs menciona que ya existe `dist/CFDI_Renamer.exe` listo.
- `setup.md` duplica ~40% del readme con instrucciones que divergen.

**Estructura requerida del README unificado (escribirlo en Fase 0):**
1. Qué hace, en una frase, para un contador (no para un programador).
2. Instalación para usuario final: "descarga `CFDI_Renamer.exe`, doble clic". Punto.
   (La sección Python/launcher/build se mueve a un `DEVELOPMENT.md` o sección
   claramente marcada "solo desarrolladores".)
3. Uso con capturas de los 3 pasos (seleccionar carpeta / procesar / leer log).
4. Tabla de sufijos del preset de fábrica (la actual está bien).
5. **Nueva sección "Criterios personalizados"** (cuando exista la Fase 2): qué
   campo significa qué, qué combinaciones son válidas y por qué el validador
   puede rechazar un criterio.
6. **Nueva sección "Revertir un renombrado"** (cuando exista la Fase 3).
7. Preguntas frecuentes: antivirus y el exe, archivo abierto en otro programa,
   CFDI que no es nómina.

Absorber `setup.md` dentro del README (o de DEVELOPMENT.md) y eliminarlo:
dos documentos de instalación que divergen es peor que uno.

---

## 3. Diseño: sistema de criterios de nombrado personalizables

### 3.0 Decisiones de producto (confirmadas con Svei, 2026-07-11)

- **Distribución: solo `.exe`** (PyInstaller onefile). El `.bat` queda para desarrollo.
- **Perfiles múltiples nombrados**, conmutables desde la GUI. No un solo criterio
  por instalación.
- **El preset de Svei sigue siendo el default de fábrica**, precargado y
  **no editable ni borrable** (se puede duplicar para modificar la copia).
- **CURP y NSS excluidos** de la lista de campos permitidos (privacidad). El nombre
  del empleado sí se permite.

### 3.1 Modelo de datos (en `config.json`, extendiendo el actual)

Conceptualmente (NO es código, es el contrato):

```
config.json
├── last_folder            (ya existe)
├── active_profile         nombre del perfil activo
└── profiles[]             lista de perfiles
    ├── name               único, visible en el selector
    ├── builtin            true solo para el preset de fábrica
    ├── tokens[]           lista ORDENADA de piezas del nombre
    │     cada pieza es: campo dinámico (de la lista cerrada §3.2)
    │     o texto estático (prefijo/sufijo literal)
    ├── separator          "-" default; permitidos: - _ . (espacio NO)
    └── text_max_len       truncamiento para campos de texto (default 20)
```

El preset de fábrica expresado en este modelo:
`tokens = [RFC_RECEPTOR, ANIO, MES, PERIODO]`, `separator = "-"`, donde `PERIODO`
es el token calculado (Q/S/C/D/J/vacío según periodicidad y FechaFinalPago) —
exactamente el comportamiento actual, byte por byte.

### 3.2 Lista CERRADA de campos permitidos

Dinámicos: `RFC_RECEPTOR`, `NOMBRE_RECEPTOR`, `NUM_EMPLEADO`, `RFC_EMISOR`,
`NOMBRE_EMISOR`, `ANIO`, `MES`, `DIA` (los tres desde el ancla FechaFinalPago→FechaPago),
`PERIODO` (sufijo calculado), `FECHA_PAGO`, `FECHA_EMISION` (solo fecha, sin hora),
`SERIE`, `FOLIO`, `UUID` (36 chars), `UUID_CORTO` (primeros 8 del UUID), `TOTAL`,
`TIPO_COMPROBANTE`.

Prohibidos (el editor ni los muestra): `CURP`, `NSS`, y cualquier atributo no listado.

Estáticos: texto libre, sanitizado (§3.3), máx. 20 caracteres por pieza.

### 3.3 Sanitización Windows (se aplica a TODO campo, siempre)

- Eliminar caracteres inválidos NTFS: `< > : " / \ | ? *` y controles 0-31.
- Espacios → el separador del perfil. Acentos → transliterar (á→a, ñ se conserva
  porque es válida en NTFS y aparece en RFCs).
- Nombres reservados de Windows como nombre completo resultante (`CON`, `PRN`,
  `AUX`, `NUL`, `COM1-9`, `LPT1-9`) → prefijar `_`.
- Campos de texto (`NOMBRE_*`) truncados a `text_max_len`.
- Nombre final > 180 caracteres → rechazado en preview (margen bajo MAX_PATH 260
  contando la ruta de la carpeta).

### 3.4 Validador de "criterio significativo" (lo más importante)

Un criterio se valida al GUARDAR el perfil, no al procesar. Tres niveles:

**RECHAZO (no se puede guardar):**
- Cero tokens dinámicos (solo texto estático) — un criterio "random" produce
  colisión inmediata en el segundo archivo. Mensaje al usuario explicando por qué.
- No cumple la **regla de unicidad mínima**: el criterio debe contener
  `UUID` o `UUID_CORTO`, **o bien** identificar simultáneamente al empleado Y al
  tiempo: (al menos uno de `RFC_RECEPTOR`/`NUM_EMPLEADO`/`NOMBRE_RECEPTOR`) **y**
  (al menos `ANIO`+`MES`+(`PERIODO` o `DIA`), o `FECHA_PAGO`, o `SERIE`+`FOLIO`).
- Nombre resultante > 180 chars con datos de ejemplo.
- Nombre de perfil duplicado, o intento de editar/borrar el perfil `builtin`.

**ADVERTENCIA (se puede guardar, se informa):**
- Cumple unicidad mínima pero sin UUID — como el preset de Svei. Advertir:
  "dos recibos del mismo empleado y periodo colisionarán; la app resolverá
  añadiendo el UUID corto automáticamente".
- Contiene `NOMBRE_RECEPTOR` o `NOMBRE_EMISOR` — advertir sobre truncamiento y
  homónimos.

**RESOLUCIÓN AUTOMÁTICA DE COLISIÓN (en runtime, cualquier criterio):**
Si el nombre destino ya existe Y el archivo existente NO es el mismo CFDI
(comparar UUID vía log estructurado): añadir `~UUID_CORTO` al final del nombre
nuevo y registrar warning en el log. Nunca sobrescribir, nunca skipear en
silencio. (Esto también arregla el bug #7 del preset actual.)

### 3.5 GUI del editor de perfiles

- Selector (combobox) de perfil activo en la ventana principal, junto al botón
  de proceso. Default: preset de fábrica.
- Diálogo "Administrar perfiles": lista, Nuevo, Duplicar, Editar, Borrar
  (deshabilitados para el builtin).
- Editor: dos listas (campos disponibles / piezas del nombre, con subir/bajar),
  campo de texto estático, selector de separador, y un **preview en vivo**
  generado con un CFDI de ejemplo embebido — el contador VE el nombre resultante
  antes de guardar. El botón Guardar corre el validador y muestra el nivel
  (rechazo con motivo / advertencia / ok).
- La idempotencia con perfiles custom: un archivo se salta si su UUID ya está en
  el log estructurado de la carpeta **con el mismo perfil**; cambiar de perfil y
  reprocesar renombra del nombre viejo al nuevo (comportamiento documentado).

---

## 4. Diseño: reversión de renombrados vía log

### 4.1 Auditoría del log actual — veredicto: INSUFICIENTE para revertir

El log actual es texto para humanos: `✓ RENAMED: viejo.pdf → nuevo.pdf`, con la
carpeta solo en el header, sin UUID, sin identidad de sesión estructurada, con
emojis y frases que un parser tendría que adivinar. Revertir parseando ese texto
sería frágil y peligroso. **No se parcha: se añade un log estructurado paralelo.**
El `.txt` humano se conserva tal cual (a los contadores les sirve).

### 4.2 Log estructurado de sesión (nuevo, requisito de Fase 1)

Un archivo JSON por corrida, en subcarpeta `_cfdi_renamer/` dentro de la carpeta
procesada (autocontenido: si el contador mueve la carpeta completa, el historial
viaja con ella). Registro por sesión:

```
session:  id (timestamp), carpeta absoluta, perfil usado, versión de la app
entries[]: por cada PAR renombrado:
  uuid            del CFDI (identidad fuerte)
  old_pdf/new_pdf, old_xml/new_xml   (solo nombres; la carpeta está en session)
  xml_size, pdf_size                 (verificación barata anti-sobrescritura)
  status          RENAMED | REVERTED
reversals[]: sesiones de reversión aplicadas sobre esta sesión
```

Sin hash criptográfico: el UUID dentro del XML **es** la verificación de identidad
(se relee el XML destino antes de revertir); para el PDF, tamaño registrado.

### 4.3 Función de reversión (UX confirmada con Svei)

- **Botón secundario visible** en la ventana principal: "Revertir renombrado…".
- Abre diálogo con las **sesiones** de la carpeta seleccionada (fecha, perfil,
  nº de archivos, estado). Unidad principal de reversión = sesión completa.
  Dentro de una sesión: lista entrada-por-entrada con checkboxes para reversión
  parcial. "Por rango de fechas" = filtro visual sobre la lista de sesiones,
  no un modo aparte.
- Confirmación explícita antes de ejecutar, con conteo: "Se revertirán N pares".

### 4.4 Casos borde (ninguno falla en silencio, ninguno corrompe el log)

| Caso | Comportamiento |
|---|---|
| Archivo destino ya no existe | Entrada marcada `SKIPPED_MISSING` en el log de reversión, se continúa con el resto, resumen final lo lista |
| Destino existe pero el UUID del XML NO coincide con el registrado (fue sobrescrito por otro proceso) | **NO revertir ese par.** `SKIPPED_MODIFIED` + warning visible |
| El nombre original ya está ocupado por otro archivo | NO sobrescribir: `SKIPPED_CONFLICT` + warning |
| Reversión parcial previa | Las entradas ya `REVERTED` aparecen deshabilitadas |
| Sesión de log corrupta/ilegible | Se reporta y se excluye de la lista; nunca se adivina |

Una reversión escribe su propia sesión en el log (es a su vez una operación
auditable) y marca las entradas originales como `REVERTED` — el log nunca se
borra ni se reescribe destructivamente, solo se anota.

---

## 5. Diseño: GUI robusta (Tkinter, corrige bug #12)

### 5.0 Decisión de framework: Tkinter ahora, PySide6 como opción v2

Confirmado con Svei (2026-07-11): **la v1 completa (Fases 0-4) se queda en
Tkinter.** Razones: cero dependencias → exe de ~13 MB (PySide6 lo triplica el
tamaño del exe, aunque su licencia LGPLv3 SÍ permite uso comercial gratuito —
no hay costo de licencia, solo hay que incluir el aviso LGPL estándar en un
about box); el bug #12 es del layout, no del framework; y migrar de GUI ahora
retrasaría todas las fases sin darle nada nuevo al contador que recibe la app.

**PySide6 queda como posible Fase 5 / v2 comercial** (dark mode nativo del OS,
widgets más modernos) — la misma pregunta abierta que Svei tiene en
`importar_xml_a_contabilidad`; conviene decidirlas juntas cuando llegue el momento.

**Regla de frontera GUI-agnóstica (no negociable, se verifica en cada fase):**
los módulos de lógica —extractor XML, motor de nombrado, perfiles, validador,
log de sesión, reversión— **jamás importan tkinter** ni ningún otro toolkit.
Se comunican con la GUI solo mediante funciones puras, dicts/dataclasses y
callbacks/colas de mensajes de texto plano. La GUI es una cáscara que llama al
motor; nunca al revés. Prueba de fuego: debe ser posible correr un renombrado
completo desde un script de consola sin abrir ventana alguna. Si eso se cumple,
cambiar Tkinter por PySide6 en v2 es reescribir UN módulo, no la app.

### 5.1 Reglas de layout

Para quien implemente — el objetivo es que la ventana sea
usable desde 640×480 hasta maximizada en 4K con escalado:

1. **Barra inferior primero.** Los widgets que deben sobrevivir siempre (botón de
   proceso, botón de reversión, etiqueta de estado) se empacan con `side='bottom'`
   ANTES que el área expandible del log, o se migra el root a `grid` con
   `rowconfigure/columnconfigure` y weights (solo la fila del log con weight=1).
   Cualquiera de las dos vale; grid es preferible porque la Fase 2 añade selector
   de perfil y la Fase 3 el botón de reversión — con grid el orden de creación
   deja de importar.
2. **`root.minsize(640, 480)`** — el punto donde el layout deja de ser usable se
   convierte en el piso físico de la ventana.
3. **Ruta de carpeta con elipsis al centro.** El label de la ruta NUNCA debe
   empujar al botón: botón con ancho fijo empacado primero; label truncado tipo
   `D:\...\Cliente_X\Nomina\2026-07` conservando inicio y final de la ruta
   (los últimos 2-3 segmentos son los informativos); ruta completa visible en
   tooltip y en el log.
4. **DPI awareness en Windows** al arrancar (SetProcessDpiAwareness vía ctypes,
   con try/except para versiones viejas) y widgets `ttk` en lugar de tk clásico
   donde exista equivalente — resuelve el desalineado en 125/150%.
5. **El área de log es la única que crece.** Todo lo demás tiene tamaño natural.
6. **Checklist de prueba de la fase:** 1366×768, 4K al 150%, ventana al minsize,
   maximizada, y con una ruta Nextcloud de >100 caracteres cargada por el
   last-path memory. El botón "Select Folder" debe ser clickeable en TODOS los casos.

---

## 6. Roadmap por fases

Método de construcción: **incremental con checkpoints** en todas las fases —
cada fase es una rama (`fase-0-docs`, `fase-1-motor`, …), se prueba local con
XMLs sintéticos + una carpeta real de Svei, y solo entonces merge a `main`.
Nada se distribuye sin pasar por `main`.

### ▶️ Fase 0 — Documentación y housekeeping (FASE ACTUAL)
Renombrar `buitld_exe.py` → `build_exe.py` (y su referencia interna); crear
`.gitignore` (`build/`, `dist/`, `*.spec`, `__pycache__/`, `rename_log_*.txt`);
README unificado (§2) absorbiendo `setup.md`; mapa del código actual como
comentario de módulo.
**Salida:** docs coinciden 100% con los archivos reales del repo; `git status`
limpio de artefactos de build; ninguna feature nueva.

### Fase 1 — Motor de nombrado extraído + log estructurado + GUI estable
Separar `cfdi_renamer.py` en módulos pequeños (SRP): extracción XML (incluir
UUID y soporte de namespace cfd/3 y cfd/4 — bug #6), motor de nombrado que
consume una definición declarativa de criterio, log JSON de sesión (§4.2) — los
logs txt y JSON se mueven a la subcarpeta `_cfdi_renamer/` (bug #11) —, y GUI
que solo orquesta. Al extraer la GUI como módulo se aplica el rediseño de
layout de §5 (bug #12): es el momento natural porque el layout se está tocando
de todas formas, y las Fases 2-3 construyen encima de esa base estable.
El preset de Svei queda expresado como dato, no como código. Corregir en el
camino los bugs #1 (rollback de par), #2 (XML huérfanos) y #3 (stats).
**Salida:** comportamiento EXTERNO idéntico al actual (mismos nombres de archivo
byte a byte, verificado con una carpeta de prueba), log JSON escribiéndose en
paralelo al txt, y la checklist de resize de §5.6 pasada completa.

### Fase 2 — Perfiles + criterio personalizado + validador + threading
Modelo de perfiles en config.json (§3.1), editor GUI con preview en vivo (§3.5),
validador de tres niveles (§3.4), sanitización Windows (§3.3), resolución
automática de colisiones con UUID corto (bug #7), idempotencia por UUID/log
(bug #4). Aquí también se mueve el procesamiento a un hilo de trabajo con cola
de mensajes hacia el log de la GUI (bug #5): la ventana ya no se congela con
carpetas grandes — se hace en esta fase y no en la 1 porque cambia el
comportamiento percibido, y la Fase 1 exige comportamiento idéntico.
**Salida:** un contador puede crear un perfil válido sin leer documentación
técnica; el validador rechaza criterios no significativos con mensaje claro;
el preset de fábrica intacto y por default; procesar 2,000 pares no congela
la ventana.

### Fase 3 — Reversión vía log
Diálogo de sesiones, reversión total y parcial, los cinco casos borde de §4.4,
sesión de reversión auditable.
**Salida:** renombrar una carpeta real, revertirla completa, renombrarla de
nuevo, revertir la mitad — sin pérdida, sin silencio, log coherente en cada paso.

### Fase 4 — Empaquetado y distribución
Icono `.ico` propio, `--version-file` con metadata (reduce falsos positivos de
antivirus), rebuild del exe, prueba en una máquina Windows limpia sin Python,
sección de instalación para terceros en el README. Opcional si se decide VENDER
(no solo regalar): instalador Inno Setup con acceso directo.
**Salida:** un `CFDI_Renamer.exe` que un contador instala y usa sin tocar nada
más; checklist de máquina limpia pasada.

### Fase 5 (opcional, v2 comercial) — Migración a PySide6
Solo si la app se vende y el pulido visual lo justifica. Gracias a la regla de
frontera de §5.0, consiste en reescribir únicamente el módulo GUI; motor,
perfiles, validador, log y reversión no se tocan. Decidir junto con la misma
pregunta abierta de `importar_xml_a_contabilidad` (Tkinter vs PySide6) — una
sola decisión para ambas apps. **No es prerequisito de nada: la v1 Tkinter es
un producto completo y distribuible.**

### Trazabilidad: cada hallazgo de §1.4 tiene fase asignada

| # | Hallazgo | Fase | Por qué ahí |
|---|---|---|---|
| 8 | Typo `buitld_exe.py` / referencia rota en setup.md | **0** | Housekeeping puro, cero riesgo |
| 9 | Sin `.gitignore` | **0** | Ídem |
| 1 | Sin rollback en rename parcial | **1** | Corrección de motor; no cambia nombres producidos |
| 2 | XMLs huérfanos invisibles | **1** | Ídem (solo añade warnings) |
| 3 | Stats pares vs archivos | **1** | Ídem |
| 6 | Solo CFDI 4.0 (falta cfd/3) | **1** | Vive en el extractor XML que la fase reescribe |
| 11 | Logs txt acumulándose sueltos | **1** | Se resuelve al crear `_cfdi_renamer/` para el log JSON |
| 12 | GUI se descompone al redimensionar | **1** | El layout se rediseña (§5) al extraer la GUI como módulo; Fases 2-3 construyen encima |
| 4 | Idempotencia por regex acoplada | **2** | Requiere log JSON (F1) + noción de perfil (F2) |
| 5 | GUI congelada durante proceso | **2** | Threading cambia comportamiento percibido; F1 exige comportamiento idéntico |
| 7 | Colisiones mismo RFC+periodo sin resolver | **2** | La resolución automática usa UUID corto del sistema de criterios |
| 10 | Sin icono / metadata del exe | **4** | Es empaquetado, no funcionalidad |

Regla de oro del orden: **F0 no toca código, F1 no cambia comportamiento
externo, F2 es donde el comportamiento nuevo aparece, F3 depende del log de F1,
F4 solo empaca lo ya probado.** Si durante la implementación un fix parece
"caber" en una fase anterior a la asignada, la tabla gana: mover trabajo hacia
adelante rompe el criterio de salida de la fase.

---

## 7. Reglas para quien implemente (Sonnet 5 / Opus 4.8)

**Estilo de código de Svei — obligatorio:**
- Funciones pequeñas de propósito único.
- Comentarios explicativos estilo "profesor de salón de clases": el código debe
  poder debuggearse en una sesión fresca de IA sin contexto previo.
- Nombres descriptivos en lenguaje natural. Prohibidos los patrones
  ingeniosos-pero-crípticos.
- Archivos chicos, arquitectura modular, SRP.
- Carpetas: lowercase kebab-case. Python: snake_case. Sin espacios, acentos ni
  caracteres especiales en nombres de archivo.

**Git:** una rama por fase; probar local antes de merge a `main`; no
deploy/release sin pasar por `main`.

**Restricciones de diseño que NO se renegocian sin preguntarle a Svei:**
anclaje en FechaFinalPago; auto-detección por PeriodicidadPago (nunca folio
CONTPAQi); CURP/NSS excluidos; preset de fábrica no editable; nunca sobrescribir
archivos; nunca fallar en silencio; **frontera GUI-agnóstica de §5.0** (ningún
módulo de lógica importa tkinter — el estilo "chitchat de salón de clases" del
código debe leerse igual de claro en el motor que en la GUI, y el motor debe
poder correr desde consola sin ventana).
