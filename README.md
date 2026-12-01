# Web Scraper Inteligente

Aplicación local, configurable y modular para extraer todo el contenido útil de una URL con solo indicar la dirección y el tipo de extracción, y guardarlo limpio en CSV, Excel, JSON y SQLite. Usa Python, Requests, BeautifulSoup, Pandas y Selenium; Playwright, Excel, PostgreSQL y MongoDB se pueden habilitar como extras.

Para instrucciones detalladas de instalación, operación, arquitectura y desarrollo, consulta la [Guía de desarrollo y operación](GUIA_DESARROLLO_Y_OPERACION.md).

## Inicio rápido en Windows

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[all]"
python -m smart_scraper.gui
```

Chrome y Selenium Manager deben estar disponibles para Selenium. Para Playwright:

```powershell
python -m playwright install chromium
```

También se puede instalar con `pip install -r requirements.txt` y abrir la interfaz con `python -m smart_scraper.gui`.

## Uso

1. Abre la interfaz (`python -m smart_scraper.gui`), pega la **URL** de la página y elige el **tipo de extracción**: *Automático (recomendado)*, Requests (HTML estático), Selenium (Chrome, páginas con JavaScript), Playwright (Chromium; se marca «no instalado» si falta) o API JSON (pide confirmar una vez que tienes autorización para el endpoint).
2. Pulsa **Extraer todo** (o Enter en el campo de la URL). No hay selectores, campos, paginación, límites ni formato que configurar: la herramienta detecta sola los registros y campos, sigue la paginación detectada hasta 5 páginas del mismo host (hasta 1000 registros, pausa de 1,5 s, 20 s de tiempo límite; con navegador, 3 desplazamientos para cargar contenido diferido) y siempre genera **todos** los formatos.
3. Al terminar, una tarjeta de resultado muestra el sitio, el estado, el conjunto principal y la carpeta, con botones **Abrir carpeta**, **Abrir LEEME**, **Abrir Excel** y **Abrir base central**.

«Opciones avanzadas» (cerradas por defecto) solo permite cambiar la carpeta de las extracciones y marcar **Jerarquía DOM completa** (un registro por elemento de la página: `nodo_id`, `padre_id`, `nivel`, `etiqueta`, `ruta_css`, `id`, `clases`, `atributos`, `texto` y `num_hijos`, hasta 20.000 por página). Para afinar selectores, campos, paginación o límites se usa la API de Python (`ScrapeConfig` / `run_job`); la fábrica `config.config_extraer_todo(url, metodo)` crea la configuración automática de la interfaz.

Mientras corre, un **panel de progreso** muestra el flujo de 9 pasos (ingreso de URL, diagnóstico, presentación de resultados, selección de datos, configuración, ejecución del motor, limpieza y validación, almacenamiento y reporte final), una barra con tiempo transcurrido, el **escenario detectado y la estrategia recomendada** (en naranja como INCIDENCIA cuando se bloquea) y un log con marcas de tiempo. Si la ejecución se bloquea (robots.txt, 401/403/429, login, CAPTCHA con Requests/API) aparece un mensaje en español que lo explica; el LEEME de la carpeta da el detalle.

### Dónde quedan las extracciones

Cada ejecución crea **una carpeta propia** dentro de `extracciones/` (se cambia en «Opciones avanzadas»), llamada `<sitio>_<AAAA-MM-DD>_<HHMM>` (con `_2`, `_3`... si ya existe). `<sitio>` sale del host de la URL, sin `www.`/`m.` ni sufijo público, y con el subdominio detrás si lo hay (`storage.etiqueta_sitio`): `www.youtube.com` → `youtube`, `www.worldbank.org` → `worldbank`, `data.worldbank.org` → `worldbank_data`, `books.toscrape.com` → `toscrape_books`, `www.inegi.org.mx` → `inegi`, `127.0.0.1:8765` → `127_0_0_1`. **Todos los archivos llevan ese prefijo**, así se identifican solos aunque se copien a otra carpeta:

```
extracciones/
  extracciones.sqlite                 BASE CENTRAL: todas las ejecuciones, conjuntos, registros y linaje juntos
  indice_extracciones.csv             una fila por ejecución (fecha, carpeta, sitio, método, estado, registros)
  perfiles/<host>.json                perfiles por sitio
  .historial_cambios.sqlite3          historial para detectar cambios entre ejecuciones del mismo sitio
  redalyc_2026-12-01_1430/
    redalyc_LEEME.md                  reporte legible: EMPIEZA AQUÍ (lista y explica cada archivo)
    redalyc_dataset.xlsx              datos en Excel: hoja «resumen», una hoja por conjunto y «linaje»
    redalyc_datos.json                datos en JSON
    redalyc_base_datos.sqlite         base SQLite de esta extracción (tablas tipadas)
    redalyc_linaje.csv                linaje: de dónde sale cada columna, % completo, ejemplo, limpieza
    redalyc_reporte.json              reporte técnico, estructurado y con claves en español
    redalyc_perfil.json               configuración usada (sin credenciales)
    redalyc_ejecucion.log             registro técnico de esa ejecución
    csv/
      redalyc_api_getarticles.csv     un CSV por conjunto (tablas, enlaces, imágenes, metadatos, APIs...)
      redalyc_enlaces.csv ...
```

Empieza siempre por `<sitio>_LEEME.md`: arriba trae la tabla «Archivos de esta extracción» con qué es cada archivo y cuál es el conjunto principal. Las ejecuciones bloqueadas o fallidas solo dejan LEEME, reporte y log explicando qué pasó. Las ejecuciones sucesivas comparan columnas nuevas, selectores, estructura JSON, endpoints detectables y volumen de registros del conjunto principal.

**Cómo leer `<sitio>_linaje.csv`** (una fila por columna de cada conjunto): `conjunto`, `columna`, `archivo` (CSV donde está guardada), `tipo_conjunto`, `origen` (selector CSS, ruta JSON o meta etiqueta), `url_origen`, `metodo`, `fecha_extraccion`, `registros_con_valor`, `registros_vacios`, `porcentaje_completo`, `ejemplo_valor`, `requerido`, `transformaciones` e `id_ejecucion`.

### Base central SQLite (`extracciones/extracciones.sqlite`)

Toda ejecución —también las bloqueadas o fallidas— se agrega a una sola base SQLite para consultar juntas todas las extracciones de todos los sitios (con SQL o abriéndola en DB Browser for SQLite):

| Tabla / vista | Contenido |
|---|---|
| `ejecuciones` | una fila por ejecución: fecha, sitio, URL, método, estado, carpeta, conjunto principal, registros, avisos, error |
| `conjuntos` | una fila por conjunto de cada ejecución: tipo, descripción, URL de origen, registros, columnas, si es el principal |
| `registros` | una fila por registro; `datos` es un objeto JSON `{columna: valor}` |
| `linaje` | linaje por columna (mismas columnas que el linaje CSV) |
| `v_ultimas_ejecuciones` | ejecuciones de la más reciente a la más antigua |
| `v_registros_principales` | registros del conjunto principal de cada ejecución, con sitio y fecha |
| `v_ultima_por_sitio` | la ejecución más reciente de cada sitio |

```sql
SELECT sitio, fecha_hora,
       json_extract(datos, '$.titulo')  AS titulo,
       json_extract(datos, '$.autores') AS autores
FROM v_registros_principales
WHERE sitio = 'redalyc.org';
```

Desde Python, `smart_scraper.base_central.leer_conjunto(base, id_ejecucion, conjunto)` reconstruye un conjunto como `DataFrame`.

### Qué genera cada extracción

Siempre, sin elegir formato:

- **CSV**: `csv/<sitio>_<conjunto>.csv`, un archivo por conjunto (UTF-8 con BOM, abre bien en Excel).
- **Excel**: `<sitio>_dataset.xlsx` con la hoja `resumen` primero, una hoja por conjunto (el principal primero) y `linaje`; encabezado en negrita y congelado, autofiltro y anchos razonables.
- **JSON**: `<sitio>_datos.json` con `{sitio, url, fecha, conjuntos: {nombre: {descripcion, tipo, origen_campos, registros}}}`.
- **SQLite**: `<sitio>_base_datos.sqlite` con una tabla por conjunto (columnas `INTEGER`/`REAL` si toda la columna es numérica) más `linaje`, `ejecucion` y `conjuntos`; y además la base central.
- **Linaje, reporte, perfil, LEEME y log** de la carpeta.
- **PostgreSQL** (`pip install ".[postgres]"` y `SCRAPER_POSTGRES_DSN`) y **MongoDB** (`pip install ".[mongodb]"` y `SCRAPER_MONGODB_URI`): se usan **automáticamente solo si** la variable de entorno está definida y el driver instalado (guardan el conjunto principal y el linaje); si no, se omiten en silencio, y el LEEME avisa solo si la variable existe pero falló. No guardes esas cadenas en el código ni en perfiles.

## Arquitectura: siete módulos y un módulo de apoyo

| Módulo | Archivo | Responsabilidad |
|---|---|---|
| 1. Configuración | `smart_scraper/config.py` | URL, límites, selectores, campos y perfiles |
| 2. Inspección y diagnóstico | `smart_scraper/inspector.py` | DOM/HTML, JavaScript, API hints, carga y restricciones |
| 3. Motor de extracción | `smart_scraper/extractor.py` | Requests, Selenium, Playwright y endpoint API autorizado |
| 4. Selección de información | `smart_scraper/selection.py` | Selectores CSS, rutas JSON y tablas |
| 5. Transformación y calidad | `smart_scraper/transform.py` | Limpieza, deduplicación, validación y linaje |
| 6. Almacenamiento | `smart_scraper/storage.py` | Todos los formatos (CSV, Excel, JSON, SQLite), nombre del sitio (`etiqueta_sitio`) y conectores opcionales |
| 7. Monitoreo | `smart_scraper/monitoring.py` | Logs y reportes de ejecución |

| Apoyo | `smart_scraper/estrategia.py` | Clasifica el escenario detectado (`classify_scenario`) y recomienda requests, selenium, api o detener |
| Apoyo | `smart_scraper/autoselect.py` | Selección automática de registros, campos y paginación (`detectar_estructura`) |
| Apoyo | `smart_scraper/fuentes.py` | Tablas, JSON-LD, metadatos, enlaces, imágenes, documentos, texto y APIs capturadas del navegador |
| Apoyo | `smart_scraper/base_central.py` | Base central `extracciones.sqlite` con todas las ejecuciones (`registrar_en_base_central`, `leer_conjunto`) |
| Apoyo | `smart_scraper/jerarquia.py` | Jerarquía completa del DOM, un registro por elemento (`extraer_jerarquia_dom`) |
| Apoyo | `smart_scraper/intervencion.py` | Pausa ante CAPTCHA con intervención humana (`esperar_intervencion_humana`) y canal hilo↔GUI |

`smart_scraper/app.py` coordina los módulos (`run_job(..., progress=cb)` y `diagnose_config(config, progress=)` informan el avance) y `smart_scraper/gui.py` implementa la interfaz Tkinter con el panel de progreso.

## Seguridad, límites y uso responsable

- Solo inspecciona la URL ingresada; no rastrea dominios ni ejecuta pruebas masivas. La configuración limita la respuesta a 2 MB, a 1.000 registros, 10 páginas y cinco scrolls, con pausa mínima de un segundo.
- Respuestas 401/403/429 y formularios de autenticación detienen la ejecución. No resuelve CAPTCHA, evade autenticación, rota proxies ni intenta sortear controles.
- CAPTCHA: con **Requests/API** (o sin interfaz) la ejecución se detiene. Con **Selenium/Playwright** desde la GUI, la extracción se **pausa**: el navegador sigue abierto (si estaba en headless se relanza visible copiando las cookies), aparece un aviso con **Continuar / Omitir esta página / Cancelar extracción** y una persona resuelve el CAPTCHA a mano. *Continuar* revisa la página y vuelve a avisar si el CAPTCHA sigue; *Omitir* (o agotar la espera, 300 s por defecto, configurable por código con `captcha_timeout_seconds`) registra la URL en `skipped_urls`; *Cancelar* guarda lo extraído con estado `cancelled`. Cada evento queda en `smart_scraper.log` y en `captcha_events` del informe. La detección está centralizada en `inspector.detectar_captcha`.
- Prueba manual: `python scripts/sitio_captcha_local.py` y en la GUI elige Selenium y la URL `http://127.0.0.1:8765/`; los selectores y la paginación se detectan solos.
- Las credenciales se ingresan en memoria mediante encabezados autorizados y no se escriben en el perfil. En sitios con login, usa únicamente un mecanismo y una cuenta autorizados.
- Antes de ejecutar, verifica términos de uso, `robots.txt`, privacidad, derechos sobre los datos, permisos del endpoint y límites del servicio. Una respuesta pública no equivale a autorización.
- El diagnóstico es heurístico: detecta pistas de APIs embebidas en HTML, pero no captura exhaustivamente el tráfico XHR/Fetch del navegador ni deduce por sí solo si un uso es legal.

## Pruebas

```powershell
python -m pytest -q
```

La suite tiene **155 pruebas** (la prueba visual de la interfaz se omite si no hay pantalla) (integración con un servidor HTTP local de sitios simulados, panel de progreso y detección de cambios, pausa por CAPTCHA, selección automática, jerarquía DOM, fuentes de datos —tablas, JSON-LD, metadatos, captura de API— y carpetas de salida con nombre del sitio, todos los formatos, base central e interfaz mínima); no envían solicitudes a páginas públicas. El informe en [docs/INFORME_TECNICO.md](docs/INFORME_TECNICO.md) distingue esa evidencia de la evaluación legal y de la evidencia multisitio real.

## Evidencia multisitio

`python scripts/evidencia_extraccion.py` ejecuta **10 escenarios declarativos con un único motor** (`run_job`) sobre **5 sitios** y **9 mecanismos** (HTML estático, JavaScript, API, paginación, scroll infinito, bajo demanda, tablas, autenticación y CAPTCHA): 7 extracciones completadas (**186 registros**) y 3 incidencias detectadas sin evadirlas (login, ruta no permitida por `robots.txt`, CAPTCHA). Requiere Chrome y hace unas 30 peticiones públicas con pausa de 2 s.

- Matriz de escenarios: [docs/evidencias/MATRIZ_ESCENARIOS.md](docs/evidencias/MATRIZ_ESCENARIOS.md) (datos crudos: `docs/evidencias/extraccion_2026-11-20.json`).
- Dataset consolidado (SQLite, CSV y Excel): [datasets/multisitio/](datasets/multisitio/README.md).
- Video: `video/demo_avance.mp4` (GUI con panel de progreso en distintos escenarios); `video/demo_en_vivo.mp4` es la versión anterior.

## Dataset de ejemplo

El dataset procesado real (100 libros de books.toscrape.com en SQLite, CSV y Excel, con linaje) está en [datasets/](datasets/README.md); se regenera con `python scripts/build_dataset.py`.

[examples/sample_dataset.csv](examples/sample_dataset.csv) y [examples/sample_lineage.csv](examples/sample_lineage.csv) contienen datos sintéticos ilustrativos, no datos adquiridos de un sitio público.
