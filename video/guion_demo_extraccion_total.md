# Guion de la demostración «Extraer todo» (interfaz nueva)

*Generado por `video/grabar_demo_extraccion_total.py` con los tiempos reales de la grabación. Narra: **Andrea Arroyo**.*

- Técnicas de Adquisición de Datos · Tecnológico de Toluca
- Integrantes: Nelson Noriega, Andrea Arroyo, Diego Salazar
- Duración: **5:00** · 1920x1080 · 30 fps · sin audio
- Ritmo de lectura: unas 2.3 palabras por segundo; la columna «Palabras/s» indica si el texto cabe (si pasa de 2,6, léanlo un poco más rápido o recorten).

## 00:00 – 00:12 · portada

**En pantalla:** Portada con la escuela, la materia, el nombre del proyecto y los integrantes.

**Palabras/s:** 2.03 (26 palabras en 13 s)

> Hola, somos Nelson Noriega, Andrea Arroyo y Diego Salazar, del Tecnológico de Toluca. Presentamos nuestro Web Scraper Inteligente para la materia Técnicas de Adquisición de Datos.

## 00:12 – 00:43 · intro

**En pantalla:** Diapositiva: URL + tipo de extracción -> Extraer todo -> carpeta con todos los formatos y base central; reglas automáticas.

**Palabras/s:** 2.19 (66 palabras en 30 s)

> La idea es simple: solo escribimos la dirección de la página y elegimos el tipo de extracción. Con un clic en Extraer todo, la herramienta genera CSV, Excel, JSON, SQLite, linaje y un archivo LEEME, y además guarda todo en una base central. Respeta robots.txt, y si aparece un CAPTCHA o un inicio de sesión solo se pausa para que intervenga una persona: nunca los evade.

## 00:43 – 00:55 · e1_cfg

**En pantalla:** La GUI con el rótulo «ESCENARIO 1 · HTML estático + paginación»: se teclea la URL https://books.toscrape.com/ y se elige «Automático».

**Palabras/s:** 1.68 (20 palabras en 12 s)

> Primer escenario: books.toscrape.com, un sitio de práctica con HTML estático y varias páginas. Dejamos el tipo en Automático, el recomendado.

## 00:55 – 01:06 · e1_run

**En pantalla:** Se pulsa «Extraer todo»: avanza el panel de progreso (9 pasos, barra, tiempo), el cuadro de escenario/estrategia se pone en verde al terminar el diagnóstico y se llena el registro de eventos.

**Palabras/s:** 2.35 (27 palabras en 11 s)

> Pulsamos Extraer todo. El modo Automático prueba primero con Requests, encuentra los libros en el HTML y no necesita navegador. Recorre las páginas y guarda los datos.

## 01:06 – 01:17 · e1_fin

**En pantalla:** Los nueve pasos en verde y la tarjeta de resultado (sitio, estado, conjunto principal, registros, carpeta) con los botones Abrir carpeta / LEEME / Excel / Base central.

**Palabras/s:** 1.91 (21 palabras en 11 s)

> Resultado: método Requests, 5 páginas y 100 registros, con 6 columnas. El aviso de JavaScript es solo una heurística: Requests bastó.

## 01:17 – 01:29 · e2_cfg

**En pantalla:** La GUI con el rótulo «ESCENARIO 2 · JavaScript (Angular): Automático cambia a Selenium»: se teclea la URL https://www.redalyc.org/ y se elige «Automático».

**Palabras/s:** 1.44 (17 palabras en 12 s)

> Segundo escenario: redalyc.org, un portal hecho con Angular que carga sus datos con JavaScript. De nuevo, Automático.

## 01:29 – 02:23 · e2_run

**En pantalla:** Se pulsa «Extraer todo»: avanza el panel de progreso (9 pasos, barra, tiempo), el cuadro de escenario/estrategia se pone en verde al terminar el diagnóstico y se llena el registro de eventos.

**Palabras/s:** 1.35 (72 palabras en 53 s)

> Pulsamos Extraer todo. El modo Automático empieza con Requests; como la página depende de JavaScript, cambia solo a Selenium: abre Chrome, espera a que el sitio termine de cargar y, además del contenido visible, captura las respuestas JSON que usa la propia página. Se mantiene la pausa entre solicitudes, se respeta robots.txt y, si aparece un CAPTCHA o un inicio de sesión, la herramienta solo se detiene para que intervenga una persona.

## 02:23 – 02:34 · e2_fin

**En pantalla:** Los nueve pasos en verde y la tarjeta de resultado (sitio, estado, conjunto principal, registros, carpeta) con los botones Abrir carpeta / LEEME / Excel / Base central.

**Palabras/s:** 2.18 (24 palabras en 11 s)

> Resultado: Selenium, 174 registros en el conjunto principal, que viene de una API JSON de la página, y 11 conjuntos de datos en total.

## 02:34 – 02:46 · e3_cfg

**En pantalla:** La GUI con el rótulo «ESCENARIO 3 · Playwright (Chromium)»: se teclea la URL https://www.worldbank.org/en/home y se elige «Playwright».

**Palabras/s:** 1.31 (16 palabras en 12 s)

> Tercer escenario: el sitio del Banco Mundial. Aquí elegimos manualmente el tipo Playwright, que controla Chromium.

## 02:46 – 03:10 · e3_run

**En pantalla:** Se pulsa «Extraer todo»: avanza el panel de progreso (9 pasos, barra, tiempo), el cuadro de escenario/estrategia se pone en verde al terminar el diagnóstico y se llena el registro de eventos.

**Palabras/s:** 1.68 (40 palabras en 24 s)

> Pulsamos Extraer todo. Playwright abre Chromium, carga la página y espera el contenido dinámico. La herramienta recupera lo que encuentra: tarjetas de programas, datos estructurados JSON-LD y metadatos. El flujo de nueve pasos es el mismo en los tres escenarios.

## 03:10 – 03:22 · e3_fin

**En pantalla:** Los nueve pasos en verde y la tarjeta de resultado (sitio, estado, conjunto principal, registros, carpeta) con los botones Abrir carpeta / LEEME / Excel / Base central.

**Palabras/s:** 1.86 (23 palabras en 12 s)

> Resultado: Playwright, 8 registros en el conjunto principal y 14 conjuntos de datos. Tres sitios distintos, la misma interfaz y el mismo botón.

## 03:22 – 03:37 · carpeta

**En pantalla:** VS Code abre la carpeta de la ejecución de books.toscrape.com: el Explorador muestra los archivos con el nombre del sitio.

**Palabras/s:** 2.49 (37 palabras en 15 s)

> Cada ejecución crea su propia carpeta. Todos los archivos llevan el nombre del sitio, por ejemplo toscrape_books: el LEEME, el Excel, el JSON, la base SQLite, el linaje, el reporte, el perfil, el registro y los CSV.

## 03:37 – 03:52 · leeme

**En pantalla:** Vista previa del archivo LEEME de la ejecución.

**Palabras/s:** 1.73 (26 palabras en 15 s)

> El LEEME resume la ejecución: sitio, método usado, páginas visitadas, conjuntos de datos, columnas, avisos y la lista de archivos generados, para que cualquiera la entienda.

## 03:52 – 04:09 · excel

**En pantalla:** Diapositiva con las hojas del Excel y las primeras filas reales de la extracción de books.toscrape.com.

**Palabras/s:** 2.09 (35 palabras en 17 s)

> El Excel trae una hoja de resumen, una hoja por cada conjunto de datos y una hoja de linaje que indica de dónde salió cada dato. Estos son los datos reales de la primera extracción.

## 04:09 – 04:24 · sql

**En pantalla:** Diapositiva tipo terminal con la consulta SQL real a extracciones.sqlite y su resultado.

**Palabras/s:** 2.07 (31 palabras en 15 s)

> Y la base central, extracciones punto sqlite, junta todas las ejecuciones. Con una consulta SQL vemos los tres sitios: método usado, conjunto principal y número de registros, directo de la base.

## 04:24 – 04:34 · pytest

**En pantalla:** Diapositiva tipo terminal con la salida real de pytest.

**Palabras/s:** 1.98 (21 palabras en 11 s)

> Para terminar, las pruebas automáticas con pytest: 155 pruebas aprobadas. Verifican la extracción, el almacenamiento, la base central y la interfaz.

## 04:34 – 05:00 · cierre

**En pantalla:** Pantalla de agradecimiento con los integrantes.

**Palabras/s:** 2.16 (55 palabras en 25 s)

> En resumen: con solo una dirección y un tipo de extracción, la herramienta obtuvo datos de tres sitios distintos, los guardó en CSV, Excel, JSON y SQLite con su linaje, y los reunió en una base central. Todo con una pausa entre solicitudes y sin evadir CAPTCHA ni inicios de sesión. Gracias por su atención.
