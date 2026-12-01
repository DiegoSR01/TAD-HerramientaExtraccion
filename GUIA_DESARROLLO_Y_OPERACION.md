# Guía de desarrollo y operación

Guía práctica de instalación, uso, arquitectura, pruebas y mantenimiento de **Web Scraper Inteligente**, entregado como proyecto de TAD. La aplicación permite inspeccionar una URL, configurar una extracción acotada, procesar los datos y guardar resultados con información de linaje.

Repositorio: [DiegoSR01/TAD-HerramientaExtraccion](https://github.com/DiegoSR01/TAD-HerramientaExtraccion)

## 1. Requisitos

- Windows 10/11 y Python 3.10 o posterior.
- Git para clonar el repositorio.
- Tkinter, incluido normalmente en las distribuciones oficiales de Python para Windows.
- Chrome y Selenium Manager para el método Selenium. Selenium Manager administra el driver cuando la instalación lo permite.
- Los navegadores de Playwright solo son necesarios para ese método.
- Acceso a los sitios y endpoints que se pretenda consultar. Antes de extraer datos, revisa los términos, permisos, robots, privacidad y límites aplicables.

## 2. Clonar e instalar en Windows

Abre PowerShell y ejecuta:

```powershell
git clone https://github.com/DiegoSR01/TAD-HerramientaExtraccion.git
Set-Location TAD-HerramientaExtraccion
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e .
```

Si PowerShell impide activar el entorno, no es obligatorio activarlo: utiliza directamente `.\.venv\Scripts\python.exe` en los comandos `python` de esta guía.

Para Excel instala el extra correspondiente:

```powershell
python -m pip install -e ".[excel]"
```

Para instalar todas las dependencias opcionales y de pruebas:

```powershell
python -m pip install -e ".[all]"
python -m playwright install chromium
```

Playwright y PostgreSQL/MongoDB son opcionales. Para usar PostgreSQL o MongoDB no es necesario instalar Playwright, aunque `.[all]` instala ambos drivers de base de datos. Otra opción para instalar las dependencias base es `python -m pip install -r requirements.txt`.

## 3. Iniciar la aplicación

Con el entorno virtual activo, inicia la interfaz:

```powershell
python -m smart_scraper.gui
```

También se puede usar:

```powershell
python -m smart_scraper
```

La ventana pide solo dos cosas: la **URL** y el **tipo de extracción**. Un botón grande, **Extraer todo** (o la tecla Enter en el campo de la URL), hace el resto. A la derecha, un panel de progreso muestra los 9 pasos del flujo, una barra con el tiempo transcurrido, el escenario detectado con la estrategia recomendada (INCIDENCIA en naranja si se bloquea) y un log con marcas de tiempo. Al terminar aparece una **tarjeta de resultado** (sitio, estado, conjunto principal con su número de registros y carpeta) con los botones **Abrir carpeta**, **Abrir LEEME**, **Abrir Excel** y **Abrir base central**.

## 4. Flujo de uso

### 4.1 Los dos datos que se piden

1. **URL:** escribe o pega una dirección `http://` o `https://` (si omites el esquema se usa `https://`). Una URL no válida muestra un mensaje en español, sin ejecutar nada.
2. **Tipo de extracción** (predeterminado: *Automático (recomendado)*):

| Tipo | Cuándo usarlo | Consideraciones |
|---|---|---|
| Automático | Casi siempre | Empieza con Requests y cambia solo a Selenium o Playwright (el que esté instalado) si la página se genera con JavaScript o hay un CAPTCHA que una persona puede resolver; con navegador aplica 3 desplazamientos para cargar contenido diferido |
| Requests | El HTML de respuesta ya contiene los datos | Rápido y ligero; no ejecuta JavaScript |
| Selenium | El contenido se genera con JavaScript | Requiere Chrome; headless, y se relanza visible si hay un CAPTCHA |
| Playwright | Igual que Selenium, con Chromium | Se muestra como «no instalado» si el paquete falta |
| API JSON | Endpoint JSON del que tienes autorización | La interfaz pide una confirmación única de autorización |

3. Pulsa **Extraer todo**.

No hay que elegir selectores, campos, paginación, límites ni formato. La interfaz construye la configuración con `config.config_extraer_todo`: selección automática de registros y campos, seguimiento de la paginación detectada hasta **5 páginas** del mismo host, hasta **1000 registros**, pausa de **1,5 s**, tiempo límite de **20 s** y, con Selenium/Playwright, **3 desplazamientos** y navegador sin ventana.

**Opciones avanzadas** (sección cerrada por defecto): carpeta base de las extracciones y casilla **Jerarquía DOM completa** (un registro por elemento de la página).

Si la extracción se bloquea (robots.txt, CAPTCHA con Requests/API, login, HTTP 401/403/429), la interfaz muestra un mensaje en español que explica qué ocurrió, y el LEEME de la carpeta da el detalle. No se evade ninguna restricción.

### 4.2 CAPTCHA

Con Selenium/Playwright (o Automático, que cambia a navegador) la extracción se pausa y aparece un aviso con **Continuar**, **Omitir esta página** y **Cancelar extracción**; una persona resuelve el CAPTCHA en el navegador visible. Con Requests o API un CAPTCHA detiene la ejecución.

### 4.3 Autorización y credenciales

Para el tipo API la interfaz pregunta una vez si tienes autorización para el endpoint. Desde código, `ScrapeConfig.headers` admite encabezados autorizados que se mantienen solo en memoria y nunca se escriben en perfiles ni informes; no los guardes en archivos versionados. Una respuesta pública no equivale a autorización: revisa términos de uso, `robots.txt`, privacidad y límites del servicio.

### 4.4 Límites de seguridad (se mantienen siempre)

- Respuesta HTML de hasta 2 MB; hasta 1.000 registros; hasta 10 páginas; hasta 5 desplazamientos y 5 clics de «cargar más» (solo por código).
- Tiempo límite HTTP de 1 a 30 s y pausa mínima de 1 s entre páginas.
- `robots.txt`, respuestas 401/403/429 y formularios de login detienen la ejecución; el CAPTCHA se pausa para intervención humana.

Si necesitas afinar selectores, campos, paginación o límites, usa la API de Python (`ScrapeConfig` y `run_job`), no la interfaz.

## 5. Qué genera cada extracción

Cada ejecución crea su propia carpeta `extracciones/<sitio>_<AAAA-MM-DD>_<HHMM>/` (con sufijo `_2`, `_3`... si ya existe) y **siempre genera todos los formatos**; no hay selector de formato. La etiqueta `<sitio>` sale del host de la URL (`storage.etiqueta_sitio`): sin `www.`/`m.` ni sufijo público (`.com`, `.org.mx`, `.co.uk`...), y con el subdominio detrás si lo hay: `www.youtube.com` → `youtube`, `data.worldbank.org` → `worldbank_data`, `books.toscrape.com` → `toscrape_books`, `127.0.0.1:8765` → `127_0_0_1`. Todos los archivos llevan ese prefijo para que se identifiquen solos aunque se copien a otra carpeta.

```
extracciones/
  extracciones.sqlite              base central: todas las ejecuciones de todos los sitios
  indice_extracciones.csv          una fila por ejecución
  perfiles/<host>.json             perfiles por sitio
  redalyc_2026-12-01_1430/
    redalyc_LEEME.md               reporte legible: empieza aquí (lista y explica cada archivo)
    redalyc_dataset.xlsx           Datos en Excel: hoja «resumen», una hoja por conjunto y «linaje»
    redalyc_datos.json             Datos en JSON
    redalyc_base_datos.sqlite      Base de datos SQLite de esta extracción
    redalyc_linaje.csv             Linaje por columna
    redalyc_reporte.json           Reporte técnico, claves en español
    redalyc_perfil.json            Configuración usada (sin credenciales)
    redalyc_ejecucion.log          Registro de esa ejecución
    csv/
      redalyc_api_getarticles.csv  un CSV por conjunto (UTF-8 con BOM)
      redalyc_enlaces.csv ...
```

| Archivo | Contenido |
|---|---|
| `<sitio>_LEEME.md` | Tabla «Archivos de esta extracción» (qué es cada uno), conjunto principal, columnas con su origen y % completo, vista previa, calidad, diagnóstico, cambios y avisos |
| `<sitio>_dataset.xlsx` | Hoja `resumen` primero, una hoja por conjunto (el principal primero) y `linaje`; encabezado en negrita y congelado, autofiltro y anchos razonables (requiere `openpyxl`) |
| `<sitio>_datos.json` | `{sitio, url, fecha, conjuntos: {nombre: {descripcion, tipo, origen_campos, registros}}}` |
| `<sitio>_base_datos.sqlite` | Una tabla por conjunto con columnas `INTEGER`/`REAL` cuando toda la columna es numérica (si no, `TEXT`), más las tablas `linaje`, `ejecucion` (clave/valor) y `conjuntos` (catálogo) |
| `csv/<sitio>_<conjunto>.csv` | Un archivo por conjunto de datos; la columna `archivo` del linaje apunta a estas rutas |
| `<sitio>_linaje.csv` | Linaje por columna |
| `<sitio>_reporte.json` | Mismo reporte del LEEME, estructurado (`id_ejecucion`, `estado`, `conjuntos`, `calidad`, `diagnostico`, `cambios`, `avisos`, `archivos`, `archivos_clave`...) |
| `<sitio>_perfil.json` | Configuración usada, sin encabezados ni confirmación de autorización |
| `<sitio>_ejecucion.log` | Registro técnico de esa ejecución únicamente |

La base central `extracciones.sqlite` (tablas `ejecuciones`, `conjuntos`, `registros` con los datos en JSON y `linaje`; vistas `v_ultimas_ejecuciones`, `v_registros_principales` y `v_ultima_por_sitio`) la escribe `base_central.registrar_en_base_central` desde `run_job` para cualquier estado. `indice_extracciones.csv` tiene `fecha_hora`, `carpeta`, `sitio`, `url`, `metodo`, `estado`, `conjuntos`, `registros_principal` y `archivo_principal`. `.historial_cambios.sqlite3` guarda el historial para comparar con la ejecución anterior del mismo host, sobre el conjunto principal.

**Cómo leer `<sitio>_linaje.csv`:** una fila por columna de cada conjunto. `conjunto` y `columna` la identifican; `archivo` indica el CSV donde se guardó; `origen` es el selector CSS (con `::atributo` si se leyó un atributo), la ruta JSON o la meta etiqueta de la que salió; `url_origen`, `metodo` y `fecha_extraccion` dicen de dónde, cómo y cuándo; `registros_con_valor`, `registros_vacios` y `porcentaje_completo` miden qué tan llena está; `ejemplo_valor` es el primer valor no vacío (máx. 80 caracteres); `requerido`, `transformaciones` e `id_ejecucion` completan la fila.

Las ejecuciones bloqueadas o fallidas solo escriben `<sitio>_LEEME.md`, `<sitio>_reporte.json` y `<sitio>_ejecucion.log`. Las canceladas ante un CAPTCHA guardan todo lo extraído. Para reutilizar perfiles e historial, conserva la carpeta base completa.

### PostgreSQL y MongoDB (automáticos y opcionales)

No hay que elegirlos: si la variable de entorno está definida y el driver instalado, además de todo lo anterior se guarda el conjunto principal y el linaje; si no, se omiten en silencio. Si la variable existe pero falla la conexión o falta el driver, el LEEME lo anota como aviso.

```powershell
python -m pip install -e ".[postgres]"
$env:SCRAPER_POSTGRES_DSN = "cadena-de-conexion-autorizada"
python -m pip install -e ".[mongodb]"
$env:SCRAPER_MONGODB_URI = "cadena-de-conexion-autorizada"
```

Las variables del ejemplo solo existen en esa sesión de PowerShell. No las guardes en Git ni compartas sus valores. El esquema y permisos del servidor de base de datos son responsabilidad del operador.

## 6. Arquitectura implementada

La lógica se separa en siete módulos para que los métodos de adquisición, la selección y la persistencia puedan evolucionar sin concentrar todo en la interfaz:

| Módulo | Archivo | Qué hace |
|---|---|---|
| 1. Configuración | `smart_scraper/config.py` | Tipos, URL, límites, campos, validación y perfiles por host |
| 2. Inspección y diagnóstico | `smart_scraper/inspector.py` | Descarga acotada, estado HTTP, HTML, señales de JS y restricciones |
| 3. Motor de extracción | `smart_scraper/extractor.py` | Adaptadores Requests, Selenium, Playwright y endpoint JSON autorizado |
| 4. Selección de información | `smart_scraper/selection.py` | Selectores CSS, rutas JSON y tablas HTML |
| 5. Transformación y calidad | `smart_scraper/transform.py` | Limpieza de espacios, validación requerida, deduplicación y linaje |
| 6. Almacenamiento | `smart_scraper/storage.py` | Exportaciones a archivo, SQLite y conectores opcionales |
| 7. Monitoreo | `smart_scraper/monitoring.py` | Reporte JSON y log |

`smart_scraper/estrategia.py` (`classify_scenario`) traduce el diagnóstico a un escenario y una estrategia recomendada (requests, selenium, api o detener). `smart_scraper/app.py` coordina la tarea de extremo a extremo (`run_job(..., progress=cb)` y `diagnose_config(config, progress=)` notifican los 9 pasos) y `smart_scraper/gui.py` implementa la interfaz Tkinter. `smart_scraper/__main__.py` permite iniciar la GUI como módulo.

La comparación entre ejecuciones detecta cambios en nombres de campos y columnas nuevas, selectores, estructura JSON (rutas añadidas/eliminadas), endpoints visibles en el HTML y volumen de registros (diferencia y porcentaje). La tabla de snapshots se migra sola si viene de una versión anterior. No compara los valores de todos los campos entre snapshots ni inspecciona el tráfico real de red. La primera ejecución para un host establece una línea base.

## 7. Cómo se desarrolló

El desarrollo siguió las cinco fases solicitadas:

1. **Diagnóstico e inspección:** se creó un inspector HTTP con límite de tamaño, timeout, análisis heurístico del HTML, señales de JavaScript/API, paginación y controles de acceso.
2. **Extracción multitecnología:** se añadieron adaptadores separados para Requests, Selenium, Playwright opcional y JSON API con confirmación de autorización.
3. **Selección y procesamiento:** se implementaron reglas configurables CSS/JSON, extracción de tablas, normalización, deduplicación, validación de campos requeridos y linaje.
4. **Almacenamiento e interfaz:** se conectaron exportaciones CSV/Excel/JSON/SQLite, conectores opcionales PostgreSQL/MongoDB, perfiles, snapshots, reporte y la GUI.
5. **Pruebas, documentación y optimización:** se agregaron pruebas con un servidor local simulado, documentación técnica, dataset de ejemplo sintético, límites de carga y detección de restricciones.

El trabajo se organizó para probar cada capa por separado y luego integrar el flujo con pruebas locales. Los detalles de cobertura, las observaciones técnicas de las cinco URLs suministradas y sus limitaciones se encuentran en [docs/INFORME_TECNICO.md](docs/INFORME_TECNICO.md).

## 8. Ejecutar pruebas y desarrollar

Instala las dependencias de desarrollo:

```powershell
python -m pip install -e ".[test]"
```

Ejecuta la suite:

```powershell
python -m pytest -q
```

Las pruebas levantan un servidor HTTP local, cubriendo HTML estático/dinámico, API JSON/GraphQL, tabla, paginación, botón de carga, autenticación autorizada de prueba, 401/403, CAPTCHA, linaje y exportaciones. En la suite, Selenium y Playwright se prueban con adaptadores simulados. Aparte, el 2026-12-01 se validó en vivo con navegador real: con Playwright, books.toscrape (100 libros en 5 páginas), redalyc (APIs JSON capturadas del tráfico) y World Bank (8 tarjetas de programas); con Automático/Selenium, los mismos tres sitios. La última validación del proyecto completó **155 pruebas**, que incluyen carpetas y archivos con nombre del sitio, todos los formatos (Excel, JSON, SQLite tipada, CSV), base central, pausa por CAPTCHA, selección automática y una prueba de humo de la interfaz mínima (se omite si no hay pantalla).

Para comprobar sintaxis manualmente:

```powershell
python -m compileall -q smart_scraper tests
```

La compilación genera carpetas `__pycache__`, ignoradas por Git.

## 9. Pruebas puntuales de las URLs entregadas

Se hizo una inspección individual de bajo impacto (sin paginación, sin scroll y con pausa entre destinos). En esa ejecución:

- INEGI respondió HTTP 200, pero no se configuró un extractor de registros específico.
- `datos.gob.mx` respondió HTTP 403; se detuvo, sin reintentos ni evasión.
- World Bank y Data.gov respondieron HTTP 200; la muestra visible no equivale a un dataset validado.
- La URL de DOF produjo un error TLS por discrepancia del hostname; no se desactivó la validación del certificado.

Estos resultados son observaciones puntuales, pueden cambiar y no certifican viabilidad legal. Antes de nuevas consultas, revisa términos, robots, permisos, privacidad y límites aplicables. La herramienta se detiene ante CAPTCHA/challenge, HTTP 401/403/429; no sortea bloqueos.

### Evidencia multisitio

`python scripts/evidencia_extraccion.py` (requiere Chrome, ~2 min, unas 30 peticiones públicas con pausa de 2 s y consulta previa de `robots.txt`) ejecuta 10 escenarios declarativos con el mismo motor y escribe `datasets/multisitio/`, `docs/evidencias/extraccion_<fecha>.json` y `docs/evidencias/MATRIZ_ESCENARIOS.md`. El informe Word se actualiza con `python scripts/generar_informe_docx.py`.

## 10. Solución de problemas

| Síntoma | Qué revisar |
|---|---|
| `No module named ...` | Confirma el entorno activo y ejecuta `python -m pip install -e .` o instala el extra requerido |
| Tkinter no está disponible | Usa una distribución de Python para Windows que incluya Tcl/Tk |
| Selenium no inicia Chrome | Instala/actualiza Chrome, verifica acceso de Selenium Manager al driver y prueba primero un sitio autorizado simple |
| Playwright no encuentra Chromium | Ejecuta `python -m playwright install chromium` en el mismo entorno |
| Cero filas o pocos datos | Prueba el tipo Selenium (si la página usa JavaScript) y revisa en el LEEME la sección «Diagnóstico del sitio» y los avisos; la selección automática deja sus selectores en `<sitio>_perfil.json` |
| HTTP 401, 403, 429 o CAPTCHA | Detén la ejecución; consulta al responsable del servicio y usa únicamente acceso aprobado |
| Error TLS/certificado | Verifica el dominio y su certificado con el responsable; nunca desactives la validación para forzar la solicitud |
| Falla de PostgreSQL/MongoDB | Comprueba el extra instalado, la variable de entorno, la conectividad y los permisos de la base |
| El tipo API no ejecuta | Confirma en el diálogo de la interfaz que tienes autorización para el endpoint |

El informe y el log de cada ejecución están en la carpeta de resultados y contienen el error correspondiente cuando una tarea falla.

## 11. Límites y trabajo futuro

- Las detecciones de JavaScript, CAPTCHA, interacción, login, APIs y carga son heurísticas.
- No existe captura exhaustiva de XHR/Fetch/red, inferencia automática confiable de selectores ni resolución de CAPTCHA.
- La GUI no automatiza login/cookies. La autorización se limita a encabezados que el operador ya esté autorizado a utilizar.
- La compatibilidad con una URL no significa que el sitio permita extraer datos.
- La extracción real con Selenium y Playwright se validó en books.toscrape, redalyc y World Bank; el resto de sitios externos no se ha certificado.
- Los archivos de ejemplo son datos sintéticos, no resultados extraídos de los sitios nombrados.
- No se incluye un archivo de licencia de software; no asumas permisos de redistribución o uso distintos de los que autorice el titular del repositorio.

## 12. Publicación

El código y esta guía se mantienen en la rama `main` del repositorio enlazado al inicio. Para obtener la versión más reciente:

```powershell
git pull origin main
```

Antes de crear cambios, ejecuta las pruebas; no incluyas entornos virtuales, credenciales, bases locales, logs o resultados de sitios que no tengas autorización para publicar.
