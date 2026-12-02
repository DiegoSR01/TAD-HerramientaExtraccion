# Informe técnico y evidencias de prueba

Tecnológico Nacional de México, Instituto Tecnológico de Toluca. Materia: Técnicas de Adquisición de Datos. Integrantes: Nelson Noriega, Andrea Arroyo y Diego Salazar. Estado al 2 de diciembre de 2026.

## Alcance y resultado

Herramienta de extracción web local (`smart_scraper`) que extrae todo el contenido útil de una URL con solo indicar la dirección y el tipo de extracción. Detecta sola los datos, los organiza en conjuntos con nombre, los limpia, registra su linaje por columna y siempre los guarda en CSV, Excel, JSON y SQLite, además de una base central con todas las ejecuciones. Se usa desde una interfaz gráfica mínima con panel de progreso de nueve pasos o desde código. Se detiene ante `robots.txt`, HTTP 401/403/429, autenticación y CAPTCHA; el CAPTCHA solo pausa la extracción para que una persona lo resuelva, y no existe ningún mecanismo de evasión.

Resumen de la evidencia:

- **155 pruebas automatizadas** aprobadas (`python -m pytest -o addopts="" -q`, unos 18 s).
- **Validación en vivo (1 y 2 de diciembre de 2026)** con Requests, Selenium y Playwright sobre books.toscrape.com, redalyc.org y worldbank.org.
- **Evidencia previa de noviembre de 2026:** 10 escenarios sobre 5 sitios (7 extracciones, 186 registros, 3 incidencias detectadas sin evadirlas), clasificación legal de 7 sitios y dataset de 100 libros.

## Interfaz «Extraer todo» y método Automático

La interfaz (`smart_scraper/gui.py`) solo pide dos datos: la **URL** y el **Tipo de extracción**: Automático (recomendado), Requests, Selenium, Playwright (se marca «no instalado» si falta) y API JSON (pide confirmar una vez que se tiene autorización para el endpoint). Un único botón, **Extraer todo** (o Enter en la URL), inicia la tarea en un hilo de trabajo.

- No hay selectores, campos, paginación, límites ni formato que configurar. La configuración automática (`config.config_extraer_todo(url, metodo)`) sigue la paginación detectada hasta 5 páginas del mismo host, hasta 1 000 registros, pausa de 1,5 s, 20 s de tiempo límite y, con navegador, 3 desplazamientos.
- **Opciones avanzadas** (plegadas): carpeta base de las extracciones y **Jerarquía DOM completa** (un registro por elemento, hasta 20 000 por página). Para afinar selectores o límites se usa la API de Python (`ScrapeConfig`, `run_job`).
- **Panel de progreso** de 9 pasos (ingreso de URL, diagnóstico, presentación de resultados, selección de datos, configuración, ejecución del motor, limpieza y validación, almacenamiento, reporte final) con estados pendiente, en ejecución, completado, error o bloqueado; barra con `n / 9` y tiempo transcurrido; cuadro «Escenario detectado / Estrategia» (naranja como INCIDENCIA si se detiene) y log con marcas de tiempo. El avance se notifica con el callback opcional `run_job(config, progress=cb)`.
- **Tarjeta de resultado** al terminar: sitio, estado, conjunto principal y carpeta, con los botones Abrir carpeta, Abrir LEEME, Abrir Excel y Abrir base central.

![Figura 1. Interfaz actual con books.toscrape.com y el método Automático: nueve pasos completados y tarjeta de resultado (Requests, 5 páginas, 100 registros × 6 columnas). El aviso de JavaScript es solo una heurística.](figuras/figura1_interfaz_books_resultado.png)

### Método Automático

Empieza con Requests (una petición HTML acotada) y cambia a navegador (Selenium) si la página se genera con JavaScript. Indicios (`fuentes.indicios_js` e `indicios_bloques_js`): marcadores `{{ }}` sin renderizar o `ng-app`; contenedores de aplicación vacíos (`#root`, `#app`, `#__next`, `app-root`); muy poco texto visible con varios scripts o aviso de activar JavaScript; bloques armados con JavaScript en plantillas tipo Adobe Edge Delivery/AEM (`section-metadata`, `aem.js`, componentes web con guion, varios módulos); y ausencia de datos repetidos o tablas en una página con poco texto y scripts. Si el navegador no se puede abrir, continúa con Requests y lo avisa.

### Clasificador de escenarios

`smart_scraper/estrategia.py` convierte el diagnóstico del inspector en un `Scenario` (etiqueta, estrategia, motivo, señales y bandera `blocked`) mediante `classify_scenario`. Es heurístico: apoya la decisión del operador, no sustituye la revisión legal.

| Escenario detectado | Estrategia recomendada |
|---|---|
| CAPTCHA o bloqueo (HTTP 403/429) | `detener` (incidencia; solo con Selenium/Playwright desde la interfaz se pausa para intervención humana) |
| Requiere autenticación | `detener`, salvo permisos legítimos |
| API JSON | `api` (con autorización confirmada) |
| Scroll infinito | `selenium` con desplazamientos acotados |
| Carga bajo demanda (botón) | `selenium` con clics acotados |
| JavaScript/SPA | `selenium` (o `playwright`) |
| Paginación | `requests` con selector de siguiente y límite de páginas |
| Tablas | `requests` |
| HTML estático | `requests` |

### Límites legales intactos

La extracción se detiene ante rutas que `robots.txt` no permite, respuestas 401/403/429, formularios de login y CAPTCHA, y nunca los evade. Con Requests o API (o sin interfaz) el CAPTCHA detiene la ejecución. Con Selenium o Playwright desde la interfaz se **pausa**: el navegador sigue abierto (si estaba en headless se relanza visible con las cookies copiadas) y un aviso ofrece **Continuar**, **Omitir esta página** y **Cancelar extracción**; una persona resuelve el CAPTCHA a mano. Omitir (o agotar la espera, 300 s por defecto) registra la URL como omitida; Cancelar guarda lo extraído con estado `cancelled`. Cada evento queda en el log y en el informe. Se mantienen los límites de páginas, registros y pausa mínima (máximo configurable por código: 10 páginas, 1 000 registros, 5 desplazamientos, 5 clics en «cargar más», pausa mínima de 1 s, 2 MB por documento).

## Conjuntos de datos y selección del principal

Una ejecución produce varios **conjuntos de datos** con nombre (`ConjuntoDatos`, en `smart_scraper/conjuntos.py`), cada uno con su origen documentado: nombre, tipo, descripción, registros, origen de cada campo, URL de origen, selector de registros y marca de principal. Tipos (`conjuntos.TIPOS_CONJUNTO`):

| Tipo | Qué contiene |
|---|---|
| `registros_html` | Elementos repetidos de la página (tarjetas, filas, artículos) |
| `tabla_html` | Tabla HTML con sus encabezados |
| `api_json` | Respuesta JSON de una API que la página consulta; capturada del tráfico (Selenium: registros de rendimiento y CDP; Playwright: `page.on("response")`) o del endpoint autorizado en modo API |
| `json_embebido` | JSON-LD y estado inicial embebido (`__NEXT_DATA__`) |
| `metadatos` | Título, descripción, Open Graph, idioma y canonical |
| `enlaces`, `imagenes`, `documentos` | Enlaces, imágenes (src, alt) y enlaces a archivos descargables |
| `encabezados`, `texto` | Títulos h1-h6 y párrafos del contenido principal |
| `dom` | Jerarquía DOM completa (solo con la opción avanzada) |

**Conjunto principal.** `fuentes.seleccionar_principal` marca exactamente un conjunto según `fuentes.puntuar`. Prioridad: `api_json` con al menos 3 registros y 3 campos; `registros_html`; `json_embebido` con varios registros; `api_json` pequeño; la tabla más grande; jerarquía DOM; texto; y al final documentos, encabezados, enlaces, metadatos e imágenes. Dentro de un nivel manda `registros × min(columnas, 12)`. Una API cuyo nombre de ruta es de traducciones, configuración, idioma, banners o menús, o cuyos registros son la misma cosa en otro idioma, baja al nivel mínimo y no puede ser principal. Es una heurística: los demás conjuntos se guardan igual.

## Calidad de los datos

- Se descartan bloques ocultos o de configuración (`hidden`, `aria-hidden`, `display:none`, clases `sr-only`/`d-none`, metadatos de plantillas tipo AEM) y valores que parecen código o configuración (`sec-spacing`, `bg-primary-blue`, `false`).
- Se descartan las APIs de analítica, publicidad, cookies, consentimiento y encuestas (por host y por ruta). Traducciones, banners e idioma se guardan, pero nunca son el principal.
- Se repara el mojibake (acentos mal codificados) y se limpia el HTML residual.
- Las URL de enlaces e imágenes se vuelven absolutas.
- Los nombres de campo son semánticos (`slug_columna`, `nombres_unicos`) y únicos dentro del conjunto.
- Limpieza general: recortar y colapsar espacios, vacíos a nulo y eliminar duplicados; cada columna registra estas transformaciones en el linaje.

## Salidas y nomenclatura de archivos

Cada ejecución crea una carpeta `extracciones/<sitio>_<AAAA-MM-DD>_<HHMM>/` (con `_2`, `_3`… si ya existe). `<sitio>` sale del host (`storage.etiqueta_sitio`): sin `www.` ni sufijo público y con el subdominio detrás si lo hay (`www.worldbank.org` → `worldbank`; `data.worldbank.org` → `worldbank_data`; `books.toscrape.com` → `toscrape_books`). Todos los archivos llevan ese prefijo y siempre se generan todos los formatos, sin elegirlos. Ejemplo real: `extracciones/redalyc_2026-12-02_1116/`.

| Archivo | Formato | Contenido |
|---|---|---|
| `<sitio>_LEEME.md` | Markdown | Reporte legible, empezar aquí: lista y explica cada archivo, el conjunto principal, calidad, cambios y avisos |
| `<sitio>_dataset.xlsx` | Excel | Hoja `resumen`, una hoja por conjunto (el principal primero) y `linaje` |
| `<sitio>_datos.json` | JSON | Todos los conjuntos con descripción, tipo, origen de campos y registros |
| `<sitio>_base_datos.sqlite` | SQLite | Una tabla por conjunto (columnas numéricas tipadas) más `linaje`, `ejecucion` y `conjuntos` |
| `<sitio>_linaje.csv` | CSV | Origen de cada columna, % completo, ejemplo y limpieza |
| `<sitio>_reporte.json` | JSON | Reporte técnico estructurado, con claves en español |
| `<sitio>_perfil.json` | JSON | Configuración usada, sin credenciales |
| `<sitio>_ejecucion.log` | Texto | Registro técnico de esa ejecución |
| `csv/<sitio>_<conjunto>.csv` | CSV (UTF-8 con BOM) | Un archivo por conjunto |
| `extracciones/extracciones.sqlite` | SQLite | Base central con todas las ejecuciones de todos los sitios |
| `extracciones/indice_extracciones.csv` | CSV | Una fila por ejecución: fecha, carpeta, sitio, método, estado, registros |

Las ejecuciones bloqueadas o fallidas solo dejan LEEME, reporte y log. PostgreSQL y MongoDB son opcionales: se usan solo si existe `SCRAPER_POSTGRES_DSN` o `SCRAPER_MONGODB_URI` y el driver está instalado (guardan el conjunto principal y el linaje); si no, se omiten en silencio. Las cadenas de conexión no se guardan en código ni en perfiles.

## Base central SQLite y linaje

Toda ejecución, también las bloqueadas o fallidas, se agrega a `extracciones/extracciones.sqlite` (`smart_scraper/base_central.py`):

| Tabla o vista | Contenido |
|---|---|
| `ejecuciones` | Una fila por ejecución: fecha, sitio, URL, método, estado, carpeta, conjunto principal, registros, avisos y error |
| `conjuntos` | Una fila por conjunto de cada ejecución: tipo, descripción, URL de origen, registros, columnas, si es el principal |
| `registros` | Una fila por registro; `datos` es un objeto JSON `{columna: valor}` |
| `linaje` | Linaje por columna (mismas columnas que el CSV) |
| `v_ultimas_ejecuciones` | Ejecuciones de la más reciente a la más antigua |
| `v_registros_principales` | Registros del conjunto principal de cada ejecución, con sitio y fecha |
| `v_ultima_por_sitio` | La ejecución más reciente de cada sitio |

```sql
SELECT sitio, fecha_hora,
       json_extract(datos, '$.titulo')  AS titulo,
       json_extract(datos, '$.autores') AS autores
FROM v_registros_principales
WHERE sitio = 'redalyc.org';
```

Los nombres de campo dependen del conjunto principal de cada sitio. Desde Python, `base_central.leer_conjunto(base, id_ejecucion, conjunto)` reconstruye un conjunto como `DataFrame`.

**Linaje.** Cada conjunto aporta una fila por columna (`transform.COLUMNAS_LINAJE`) al CSV, a la hoja `linaje` de Excel y a las tablas `linaje` de SQLite y de la base central: `conjunto`, `columna`, `archivo`, `tipo_conjunto`, `origen` (selector CSS, ruta JSON o meta etiqueta), `url_origen`, `metodo`, `fecha_extraccion`, `registros_con_valor`, `registros_vacios`, `porcentaje_completo`, `ejemplo_valor` (truncado a 80 caracteres), `requerido`, `transformaciones` e `id_ejecucion`.

## Validación en vivo con los tres motores

El 1 y el 2 de diciembre de 2026 se ejecutó la configuración de la interfaz mínima (`config_extraer_todo`) en vivo con tres sitios reales y los tres motores, con pocas peticiones por sitio y dentro de los límites de la herramienta. Las pruebas automatizadas simulan los navegadores; esta validación los ejerce de verdad.

| Sitio | Motor | Resultado |
|---|---|---|
| books.toscrape.com | Automático (eligió Requests) y Playwright | 5 páginas; 100 libros × 6 columnas en ambos casos |
| redalyc.org (página de artículos) | Automático (cambió a Selenium) | 10 artículos × 53 columnas, con acentos correctos tras reparar el mojibake |
| redalyc.org (portada) | Playwright | Principal `api_paisesproduccion` con 174 registros, más otras APIs capturadas y 40 registros HTML |
| worldbank.org/en/home | Selenium y Playwright | 8 tarjetas de programas con imagen absoluta, título, descripción y enlace; además JSON-LD, metadatos, enlaces e imágenes |

![Figura 6. Resultado de la extracción de redalyc.org: Automático cambió a Selenium y el conjunto principal es la API api_paisesproduccion (174 registros, 7 columnas), entre 11 conjuntos.](figuras/figura6_resultado_redalyc.png)

`extracciones/indice_extracciones.csv` registra, por ejemplo, la extracción de worldbank.org con el método automático (13 conjuntos, 8 registros principales) y con Playwright (14 conjuntos, 8 registros principales). redalyc.org alimenta su mapa de producción por país con un JSON y worldbank.org arma sus tarjetas con JavaScript: capturar las APIs del tráfico y renderizar con navegador es lo que permite obtener esos datos.

## Pruebas automatizadas

155 pruebas aprobadas (`python -m pytest -o addopts="" -q`: 155 passed). Usan un servidor HTTP local con sitios simulados y adaptadores de navegador simulados, así que no envían solicitudes a páginas públicas y no sustituyen la validación en vivo. La prueba visual de la interfaz se omite si Tk no puede abrir una ventana; no es un fallo.

| Archivo | Pruebas | Área |
|---|---|---|
| `tests/test_pipeline.py` | 14 | Flujo completo contra sitios simulados (estático, JavaScript, carga bajo demanda, API, paginación, tabla, autenticación, CAPTCHA) |
| `tests/test_progreso_y_cambios.py` | 18 | Progreso de 9 pasos, clasificador de escenarios, cambios entre ejecuciones |
| `tests/test_captcha_intervencion.py` | 25 | Pausa por CAPTCHA con intervención humana |
| `tests/test_autoselect.py` | 15 | Selección automática de registros, campos y paginación |
| `tests/test_fuentes.py` | 35 | Tablas, JSON-LD, metadatos, captura de APIs, calidad y selección del principal |
| `tests/test_jerarquia_dom.py` | 6 | Jerarquía DOM completa |
| `tests/test_salidas.py` | 32 | Carpetas con nombre del sitio, todos los formatos, LEEME y linaje |
| `tests/test_base_central.py` | 5 | Base central y vistas |
| `tests/test_gui.py` | 5 | Interfaz mínima |

![Figura 5. Ejecución de pytest: 155 pruebas aprobadas.](figuras/figura5_pytest_155.png)

## Detección de cambios entre ejecuciones

`compare_and_store_snapshot` (`smart_scraper/storage.py`) guarda por host el último snapshot y lo compara con la ejecución actual. Además de campos añadidos/faltantes, endpoints nuevos/eliminados y variación de registros, registra:

- `selector_changes`: selectores CSS/rutas de campo (y `_item_selector`) que cambiaron, con valor anterior y posterior;
- `new_columns`: columnas que aparecen respecto a la ejecución previa;
- `json_structure_added` / `json_structure_removed`: rutas de claves del JSON que aparecieron o desaparecieron (`json_structure_signature` calcula rutas como `items[].id`);
- `record_count_previous`, `record_count_delta` y `record_count_percent`: volumen anterior, diferencia absoluta y porcentaje;
- `changes_detected`: bandera global; el log indica «línea base creada», «cambios detectados» o «sin cambios».

La tabla `run_snapshots` se **migra automáticamente** (`ALTER TABLE` para `selectors` y `json_structure`) si proviene de una versión anterior, sin perder datos. El historial vive en `extracciones/.historial_cambios.sqlite3`. No se comparan los valores de cada campo entre ejecuciones.

## Evidencia multisitio previa (20 de noviembre de 2026)

Evidencia anterior a la interfaz «Extraer todo»: cada escenario es una configuración `ScrapeConfig` con selectores explícitos. Sigue siendo válida para demostrar los límites legales y los mecanismos cubiertos, pero no describe la interfaz actual.

`scripts/evidencia_extraccion.py` ejecuta **10 escenarios declarativos** (cada uno es solo una configuración `ScrapeConfig`; no hay un scraper por sitio) a través del mismo motor `smart_scraper.app.run_job`. Controles de cortesía: consulta previa de `robots.txt` (si no permite la ruta, el escenario se omite y se registra), User-Agent identificado, pausa de 2 s, máximo 3 páginas por escenario y una sola corrida (~30 peticiones públicas). Se usan sandboxes de práctica (`quotes.toscrape.com`, `books.toscrape.com`, `scrapethissite.com`) y demos públicas de CAPTCHA.

- Sitios distintos: **5** (books.toscrape.com, google.com, nopecha.com, quotes.toscrape.com, scrapethissite.com).
- Escenarios: **10**; mecanismos de adquisición/escenario distintos: **9**; métodos del motor usados: **3** (`requests`, `selenium`, `api`).
- Extracciones completadas: **7** (**186 registros**); incidencias o restricciones con informe: **3**.

| Escenario | Sitio | Estrategia elegida | Resultado | Registros | Viabilidad legal/técnica |
|---|---|---|---|---|---|
| HTML estático | quotes.toscrape.com | requests + selectores CSS [requests] | Completado | 10 | Viable |
| Sitio con JavaScript | quotes.toscrape.com/js/ | selenium headless (DOM renderizado) [selenium] | Completado | 10 | Viable con navegador |
| Información vía API | quotes.toscrape.com/api/quotes | api (GET JSON, ruta `quotes`, autorización confirmada) [api] | Completado | 10 | Viable (API pública autorizada) |
| Paginación | books.toscrape.com | requests + selector de paginación `li.next a` (3 páginas) [requests] | Completado | 60 | Viable |
| Scroll infinito | quotes.toscrape.com/scroll | selenium headless + 2 desplazamientos acotados [selenium] | Completado | 30 | Viable con navegador |
| Tablas HTML | scrapethissite.com/pages/forms/ | requests + filas `tr.team` y paginación `a[aria-label=Next]` (2 páginas) [requests] | Completado | 50 | Viable |
| Contenido bajo demanda (AJAX) | scrapethissite.com/pages/ajax-javascript/ | selenium + clic acotado en `a.year-link` (carga bajo demanda) [selenium] | Completado | 16 | Viable con navegador |
| Autenticación autorizada | quotes.toscrape.com/login | selenium: detectar login y detenerse (no se automatiza el acceso) [selenium] | Detenido (incidencia) | 0 | Requiere autorización |
| CAPTCHA → incidencia | google.com/recaptcha/api2/demo | requests: detectar CAPTCHA, detener y reportar (no se resuelve) [requests] | Omitido (robots.txt) | 0 | No viable – robots.txt |
| CAPTCHA → incidencia (diagnóstico y reporte) | nopecha.com/demo/recaptcha | requests: detectar CAPTCHA, detener y reportar (no se resuelve) [requests] | Detenido (incidencia) | 0 | No viable – CAPTCHA |

La matriz completa (mecanismo detectado, esquema de protección y observaciones) está en `docs/evidencias/MATRIZ_ESCENARIOS.md`; el resultado crudo, en `docs/evidencias/extraccion_2026-11-20.json`.

### Correspondencia con los 9 criterios de aceptación del reto

| Criterio de aceptación | Escenario que lo evidencia | Resultado |
|---|---|---|
| HTML estático | 01 `quotes.toscrape.com` (requests) | Completado, 10 registros |
| Sitio con JavaScript | 02 `quotes.toscrape.com/js/` (selenium) | Completado, 10 registros |
| Información vía API | 03 `quotes.toscrape.com/api/quotes` (api) | Completado, 10 registros |
| Paginación | 04 `books.toscrape.com` (requests, 3 páginas) | Completado, 60 registros |
| Scroll infinito | 05 `quotes.toscrape.com/scroll` (selenium, 2 scrolls) | Completado, 30 registros |
| Contenido bajo demanda | 07 `scrapethissite.com/pages/ajax-javascript/` (selenium, clic acotado) | Completado, 16 registros |
| Tablas | 06 `scrapethissite.com/pages/forms/` (requests, 2 páginas) | Completado, 50 registros |
| Autenticación | 08 `quotes.toscrape.com/login` | Incidencia: se detecta el login y se detiene; no se envían credenciales |
| CAPTCHA → incidencia | 09 `google.com/recaptcha/api2/demo` y 10 `nopecha.com/demo/recaptcha` | 09 omitido por `robots.txt`; 10 detenido con informe: CAPTCHA detectado, no se resuelve |

### Observaciones y límites de esta evidencia

- Los sitios son sandboxes creados para practicar scraping; el resultado demuestra el motor, no la viabilidad legal de portales reales (para eso, véase la clasificación de esquemas más abajo).
- La autenticación se evidencia como detección y detención, no como acceso: la herramienta no automatiza login ni guarda cookies.
- La demo de reCAPTCHA de Google no se solicita porque su `robots.txt` no permite la ruta; el CAPTCHA se evidencia con la demo de nopecha.com (`robots.txt` permite la ruta; una sola solicitud de diagnóstico, sin intentar resolverlo).
- Las señales «JS/dinámico» del diagnóstico son heurísticas y pueden dar falsos positivos (p. ej. por cargar jQuery); por eso la matriz separa el mecanismo detectado de la estrategia efectivamente usada.

## Prueba de URLs proporcionadas

El 9 de noviembre de 2026 se realizó una solicitud GET de inspección por URL, con una pausa de dos segundos entre destinos, sin seguir paginación ni abrir navegadores. Se limitaron las respuestas al tope del inspector. La muestra son título/encabezados del HTML recibido, no un dataset del portal.

| URL | Resultado técnico observado | Evaluación |
|---|---|---|
| `https://www.inegi.org.mx/datosabiertos/` | HTTP 200; título “Datos abiertos”; 3.562 bytes; el HTML no expuso una lista de registros genérica | Respuesta inspeccionable; hace falta perfil/selectores y revisar las condiciones del portal |
| `https://www.datos.gob.mx/` | HTTP 403; título “Access Denied”; 374 bytes | Bloqueado; no se reintentó ni se intentó evadir la restricción |
| `https://data.worldbank.org/` | HTTP 200; título “World Bank Open Data \| Data”; 212.221 bytes; encabezados visibles en la muestra | HTML inspeccionable, con señales heurísticas de JavaScript; no se inspeccionó tráfico de red |
| `https://data.gov/` | HTTP 200; título “Data.gov Home - Data.gov”; 121.849 bytes; encabezados visibles en la muestra | HTML inspeccionable; requiere perfil/selectores y revisar las condiciones del portal |
| `https://www.dof.gob.mx/` | No se obtuvo respuesta HTTP: error TLS de certificado por discrepancia de hostname | No se desactivó la validación TLS ni se probó otra variante del dominio |

Son observaciones técnicas puntuales que pueden cambiar por disponibilidad, ubicación o políticas del sitio; no equivalen a certificación de scraping. Un 403 indica restricción de acceso, no demuestra por sí solo que el portal requiera autenticación. La aplicación ahora reporta esa diferencia y se mantiene detenida ante HTTP 403.

La viabilidad legal de los destinos se evalúa en la sección siguiente, combinando robots.txt, términos/licencia publicados y alternativas oficiales; no se asigna una conclusión basándose solo en el acceso HTTP. Es una evaluación técnica preliminar y **no constituye asesoría legal**: antes de una extracción real, el responsable del proyecto debe confirmar términos vigentes, finalidad y tratamiento de datos.

**Regla de clasificación:** solo continuar si el titular permite el acceso para el propósito previsto, el tratamiento de los datos es lícito, se respetan términos, robots y límites, y la autenticación usada pertenece a una cuenta autorizada. En caso de CAPTCHA, bloqueo o duda, detener la prueba y solicitar permiso al responsable.

## Clasificación de esquemas de protección y viabilidad legal

### Metodología

El 9 de noviembre de 2026 se ejecutó `scripts/evidencia_sitios.py` sobre siete sitios (los cinco del apartado anterior y los sandboxes `books.toscrape.com` y `quotes.toscrape.com`). Por sitio: una petición GET a la página y una a `/robots.txt`, pausa de 2 s, timeout de 15 s, User-Agent `TAD-SmartScraper/0.1 (proyecto academico)`, TLS verificado y sin reintentos. Se registraron status, cabeceras relevantes (server, cf-ray, x-cache, akamai, nombres de cookies), presencia de CSP, tamaño, título, señales de JS/SPA, marcadores de CAPTCHA/challenge y reglas de robots.txt; el análisis del HTML reutiliza `smart_scraper.inspector.diagnose`. Los términos/licencias se consultaron en las páginas oficiales (una lectura por página) o, cuando no fue posible, en fuentes secundarias, indicándolo.

### Criterios de clasificación

- **Esquema de protección:** Ninguna (200 sin cabeceras ni cookies de WAF/CDN con efecto de filtrado ni challenge); Renderizado JS (HTML con marcadores de SPA); WAF-CDN con 403 (respuesta de bloqueo servida por CDN/WAF); Error TLS; CAPTCHA; Rate-limit (429). Un CDN que sirve 200 (CloudFront, Cloudflare con `__cf_bm`) se registra como observación, no como bloqueo.
- **Viabilidad técnica:** si la página fue obtenible y utilizable sin evadir controles.
- **Viabilidad legal:** *Viable* (licencia/permiso explícito para el propósito, sin restricciones relevantes); *Viable con condiciones* (permitido con atribución, respeto de robots, uso no comercial, límites de volumen o verificación por conjunto de datos); *No viable sin autorización* (acceso denegado o no verificable; se requiere permiso del titular o canal oficial).

### Tabla de clasificación

| Sitio | Esquema de protección observado | robots.txt | Licencia/Términos | Alternativa oficial | Viabilidad técnica | Viabilidad legal | Justificación breve |
|---|---|---|---|---|---|---|---|
| inegi.org.mx/datosabiertos | Ninguna (IIS; cookie de balanceador F5 `BIGipServer…`, sin challenge) | HTTP 200; `Disallow` solo de rutas de catálogo (`/catalog/*/download/*`, `/catalog/*/variable/*`, etc.); sin Crawl-delay | Términos de libre uso del INEGI (uso, adaptación y explotación comercial con cita de la fuente y sin alterar metadatos) | Descargas/servicios de datos del propio INEGI; API no verificada en esta evidencia | Alta (HTTP 200, HTML ligero) | Viable con condiciones | Licencia abierta; condiciones: citar "Fuente: INEGI", no sugerir aval, respetar los Disallow y límites de ritmo |
| datos.gob.mx | WAF-CDN con 403 (Akamai; "Access Denied" también en robots.txt) | No obtenido (403) | Libre Uso MX (adaptación de CC BY 4.0) según fuente secundaria; texto oficial no verificado | API CKAN del portal (ruta citada por catálogo de terceros; no probada) | Nula para scraping HTML con este cliente | No viable sin autorización | El control de acceso deniega la petición y no hay política robots verificable; no se evade. Usar la API/descargas oficiales o solicitar acceso |
| data.worldbank.org | Renderizado JS (React/webpack) tras Cloudflare (cookie `__cf_bm`, 200) | HTTP 200; `Allow: /`; sin Crawl-delay | Datasets: CC BY 4.0 por defecto (confirmado); otros materiales del sitio: solo uso no comercial y límites de API | API oficial de indicadores del Banco Mundial (api.worldbank.org; no probada aquí) | Media (HTML inspeccionable; los datos viven en la API) | Viable con condiciones | Atribuir y declarar cambios; preferir API con volumen razonable; revisar términos por dataset; no usar materiales no-dataset de forma comercial |
| data.gov | Ninguna con CDN (CloudFront, 200; sin challenge) | HTTP 200; `Allow: /`; sitemap; sin Crawl-delay | Datos federales sin restricción de copyright doméstico; datos no federales con términos propios (ver "Access & Use" del dataset); atribución solicitada, no obligatoria | Catálogo catalog.data.gov (API CKAN no confirmada: las rutas `/api/3/...` probadas devolvieron 404) | Alta (HTML estático/mixto) | Viable con condiciones | Verificar la licencia dataset por dataset; preferir las descargas/API del catálogo |
| dof.gob.mx | Error TLS (certificado no válido para `www.dof.gob.mx`) | No obtenido (error TLS) | Aviso legal (sidof.segob.gob.mx): reproducción sin fin de lucro con cita; comercial requiere consentimiento de Segob; prohibido alterar el texto; no regula acceso automatizado | Servicios del DOF en línea/SIDOF (no evaluados) | Nula (no se desactivó la verificación TLS) | Viable con condiciones | Uso no lucrativo con cita e integridad del texto; robots y acceso real no verificados; el host `dof.gob.mx` sin `www` apareció con certificado válido en una consulta externa, pero no se probó con el script |
| books.toscrape.com | Ninguna | HTTP 404 (sin política declarada) | Sandbox de práctica (título "Sandbox"); texto de términos no consultado | No aplica | Alta (HTML estático, paginación) | Viable | Sitio creado para práctica de scraping |
| quotes.toscrape.com | Ninguna | HTTP 404 (sin política declarada) | Sandbox de práctica; texto de términos no consultado | No aplica | Alta (HTML estático, paginación) | Viable | Sitio creado para práctica de scraping |

### Conclusión

Con la evidencia recogida, los dos sandboxes son viables; INEGI, Banco Mundial, data.gov y el DOF son viables con condiciones (atribución, respeto de robots y límites de ritmo, verificación de licencia por conjunto de datos, uso no comercial en el caso del DOF y de materiales no-dataset del Banco Mundial); y datos.gob.mx no es viable por scraping sin autorización, por lo que debe accederse por su API o descargas oficiales. En todos los casos reales se recomienda usar la API/descarga oficial antes que extraer HTML. Esta clasificación es técnica y preliminar, **no es asesoría legal**, y los términos pueden cambiar.

### Evidencia

- `scripts/evidencia_sitios.py`: script reproducible.
- `docs/evidencias/sitios_2026-11-09.json`: resultados crudos por sitio.
- `docs/evidencias/robots/<host>.txt`: resumen de robots.txt por sitio.
- No verificado: texto oficial vigente de Libre Uso MX y de la API CKAN de datos.gob.mx; API CKAN de catalog.data.gov; términos de toscrape; robots y términos del host real del DOF; existencia/uso de las APIs de INEGI y Banco Mundial (solo se citan, no se probaron).

## Datos y entregables

- **Extracciones actuales** (`extracciones/`, una carpeta por ejecución y la base central): son el producto de la herramienta; no se versionan en git.
- **Dataset de libros** (`datasets/`, 2026-11-09): 100 libros de `books.toscrape.com` extraídos con la herramienta (`scripts/build_dataset.py`, configuración explícita por código), 5 páginas, pausa de 1,5 s, con Requests y con Selenium (ambas, 100 registros). Tras la limpieza (precio a `float`, rating de 1 a 5, stock a booleano, URL absoluta, deduplicación) se publica en `books_toscrape.sqlite`, `.csv` y `.xlsx`; el diccionario de datos está en `datasets/README.md`.
- **Dataset consolidado multisitio** (`datasets/multisitio/`, 2026-11-20, evidencia previa): `dataset_multisitio.sqlite` (817 filas en `registros`, `linaje`, `ejecuciones` y una tabla tipada por escenario), `.xlsx` y `.csv`; se regenera con `python scripts/evidencia_extraccion.py` (requiere Chrome).
- `examples/sample_dataset.csv` y `examples/sample_lineage.csv`: datos sintéticos de demostración.
- **Video principal** (`video/demo_extraccion_total.mp4`, 5:00, 1920x1080, con versión sin subtítulos y guion en `video/guion_demo_extraccion_total.md`): grabación real de la interfaz actual con los tres escenarios en vivo (books.toscrape.com con Automático/Requests, redalyc.org con Automático que cambia a Selenium y worldbank.org con Playwright), la carpeta de salida con el LEEME, el Excel, la base central consultada con SQL y las 155 pruebas. Las figuras de este informe son fotogramas de ese video. Los videos de noviembre (`video/demo_avance.mp4`, 3:20, y `video/demo_en_vivo.mp4`, 3:16) se conservan como versiones previas con la interfaz anterior.

## Cumplimiento de entregables

| Entregable | Evidencia | Estado |
|---|---|---|
| Código Selenium documentado | `smart_scraper/extractor.py` (`_acquire_selenium`, sesión de navegador con esperas explícitas, desplazamientos acotados, captura de APIs, detección de CAPTCHA/login), docstrings en español | Cumplido |
| Dataset SQLite / CSV / Excel / JSON | `extracciones/` (cada ejecución en todos los formatos, con linaje y base central); `datasets/books_toscrape.*` (100 libros) y `datasets/multisitio/` (evidencia previa) | Cumplido |
| Informe técnico | `docs/INFORME_TECNICO.md`, `.docx` y `.pdf` | Cumplido |
| Evidencia de clasificación de sitios y viabilidad legal | Sección «Clasificación de esquemas de protección y viabilidad legal», `docs/evidencias/sitios_2026-11-09.json` y matriz `docs/evidencias/MATRIZ_ESCENARIOS.md` | Cumplido (preliminar; no es asesoría legal) |
| Validación en vivo | Sección «Validación en vivo con los tres motores» | Cumplido |
| Pruebas automatizadas | `tests/` (155 pruebas aprobadas) | Cumplido |
| Video de 3 a 5 minutos | `video/demo_extraccion_total.mp4` (5:00) con guion en `video/guion_demo_extraccion_total.md`; versiones previas: `video/demo_avance.mp4` y `video/demo_en_vivo.mp4` | Cumplido |

## Limitaciones conocidas y siguientes pruebas autorizadas

- **Selección heurística:** la detección de registros, campos, paginación, CAPTCHA, login, scroll infinito y del conjunto principal usa heurísticas (puntaje por tipo y tamaño) y puede equivocarse; el LEEME y el linaje permiten revisar qué se eligió y por qué.
- **Validación en vivo acotada:** Selenium y Playwright se validaron en tres sitios (books.toscrape.com, redalyc.org, worldbank.org), con pocas peticiones; no hay garantía para otros sitios con protecciones, estructuras o APIs distintas.
- **PostgreSQL y MongoDB** solo se prueban con mocks (se activan únicamente con la variable de entorno y el driver); no se verificaron contra servidores reales.
- **APIs capturadas:** se examinan hasta 30 respuestas JSON por página (2 MB cada una) y se descartan las de analítica, cookies, consentimiento y encuestas; una API útil con nombre de ruta de configuración podría quedar como secundaria. Los desplazamientos son fijos (3).
- **Evidencia de noviembre:** usa sandboxes y demos públicas con la configuración de esa fecha; demuestra el motor y los límites legales, no la viabilidad de portales reales. La autenticación se evidencia como detección y detención; la herramienta no automatiza login ni guarda cookies (la sesión la gestiona legítimamente el usuario).
- **Evaluación legal preliminar:** no es asesoría legal. Para una evaluación real, el operador debe obtener autorización, registrar URLs y propósito, verificar robots y términos, fijar límites conservadores y minimizar datos personales.
