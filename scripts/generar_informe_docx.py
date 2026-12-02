"""Genera ``docs/INFORME_TECNICO.docx`` actualizado al estado actual del proyecto (dic. 2026).

El informe Word conserva el formato institucional (portada, encabezados, figuras,
tablas y anexos). Por eso el script NO lo crea desde cero: parte del documento
institucional original (commit ``c1aff03``, leído con ``git show``), reutiliza el
formato directo de sus párrafos y tablas (clonándolos) y añade o reescribe el
contenido: interfaz «Extraer todo», método Automático, conjuntos de datos, calidad,
salidas y nomenclatura, base central SQLite, linaje, validación en vivo con los
tres motores, pruebas actualizadas, evidencia multisitio de noviembre (marcada como
previa) y limitaciones.

Es idempotente: siempre parte del original, de modo que se puede ejecutar cuantas
veces haga falta.

Uso:
    python scripts/generar_informe_docx.py [salida.docx] [--paginas-desde-pdf informe.pdf]
Por omisión escribe docs/INFORME_TECNICO.docx. Con ``--paginas-desde-pdf`` se
corrigen los números de página del índice leyendo los títulos en un PDF previo del
mismo informe (requiere pypdf); sirve para dos pasadas: generar, exportar a PDF,
regenerar con las páginas reales y exportar de nuevo.
"""

from __future__ import annotations

import copy
import re
import sys
from pathlib import Path

import docx
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parents[1]
MATRIZ = ROOT / "docs" / "evidencias" / "MATRIZ_ESCENARIOS.md"
MARKER = "7. Interfaz con panel de progreso y estrategia"


def texto(p) -> str:
    return "".join(t.text or "" for t in p.iter(qn("w:t")))


def set_text(p, value: str) -> None:
    """Pone el texto en el primer run con texto y vacía el resto (conserva el formato)."""
    ts = list(p.iter(qn("w:t")))
    ts[0].text = value
    ts[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    for t in ts[1:]:
        t.text = ""


def find_par(doc, startswith: str, nth: int = 0):
    hits = [p for p in doc.paragraphs if p.text.startswith(startswith)]
    return hits[nth]


class Builder:
    """Crea elementos clonando plantillas del propio documento."""

    def __init__(self, doc):
        self.doc = doc
        body = doc.element.body
        self.next_id = 1 + max(int(b.get(qn("w:id"))) for b in body.iter(qn("w:bookmarkStart")))
        self.t_h2 = copy.deepcopy(find_par(doc, "1. Arquitectura de la herramienta", 1)._p)
        self.t_h1 = copy.deepcopy(find_par(doc, "Análisis de Código")._p)
        self.t_body = copy.deepcopy(find_par(doc, "El paquete smart_scraper")._p)
        self.t_bullet = copy.deepcopy(find_par(doc, "Implementar el script de extracción")._p)
        self.t_code = copy.deepcopy(find_par(doc, "pip install -r requirements.txt")._p)
        self.t_caption = copy.deepcopy(find_par(doc, "Figura 1.")._p)
        self.t_table = copy.deepcopy(doc.tables[0]._tbl)

    def _bookmark(self, p, name: str) -> None:
        for tag in ("w:bookmarkStart", "w:bookmarkEnd"):
            for b in p.findall(qn(tag)):
                b.set(qn("w:id"), str(self.next_id))
                if tag == "w:bookmarkStart":
                    b.set(qn("w:name"), name)
        self.next_id += 1

    def h2(self, text: str, name: str):
        p = copy.deepcopy(self.t_h2)
        set_text(p, text)
        self._bookmark(p, name)
        return p

    def body(self, text: str):
        p = copy.deepcopy(self.t_body)
        set_text(p, text)
        return p

    def bullet(self, text: str):
        p = copy.deepcopy(self.t_bullet)
        set_text(p, text)
        return p

    def code(self, text: str):
        p = copy.deepcopy(self.t_code)
        set_text(p, text)
        return p

    def caption(self, text: str):
        p = copy.deepcopy(self.t_caption)
        for r in p.findall(qn("w:r")):
            if r.find(qn("w:drawing")) is not None:
                p.remove(r)
        set_text(p, text)
        return p

    def table(self, widths: list[int], header: list[str], rows: list[list[str]], size: int = 20):
        tbl = copy.deepcopy(self.t_table)
        trs = tbl.findall(qn("w:tr"))
        head_t, body_t = copy.deepcopy(trs[0]), copy.deepcopy(trs[1])
        for tr in trs:
            tbl.remove(tr)
        grid = tbl.find(qn("w:tblGrid"))
        for g in list(grid):
            grid.remove(g)
        for w in widths:
            g = grid.makeelement(qn("w:gridCol"), {qn("w:w"): str(w)})
            grid.append(g)
        tbl.find(qn("w:tblPr")).find(qn("w:tblW")).set(qn("w:w"), str(sum(widths)))

        def make_row(template, values):
            tr = copy.deepcopy(template)
            tcs = tr.findall(qn("w:tc"))
            for tc in tcs[1:]:
                tr.remove(tc)
            first = tcs[0]
            tr.remove(first)
            for width, value in zip(widths, values):
                tc = copy.deepcopy(first)
                tc.find(qn("w:tcPr")).find(qn("w:tcW")).set(qn("w:w"), str(width))
                set_text(tc.find(qn("w:p")), value)
                for sz in tc.iter(qn("w:sz")):
                    sz.set(qn("w:val"), str(size))
                tr.append(tc)
            return tr

        tbl.append(make_row(head_t, header))
        for values in rows:
            tbl.append(make_row(body_t, values))
        return tbl


def leer_matriz() -> list[list[str]]:
    filas = [l for l in MATRIZ.read_text(encoding="utf8").splitlines() if l.startswith("|")]
    return [[c.strip().replace("`", "") for c in l.strip("|").split("|")] for l in filas]


# ------------------------------------------------------------------ índice (TOC)
ENTRADAS_NUEVAS = [
    ("7. Interfaz «Extraer todo» y método Automático", "_TocAvance01"),
    ("8. Conjuntos de datos y selección del principal", "_TocAvance02"),
    ("9. Calidad de los datos", "_TocAvance03"),
    ("10. Salidas y nomenclatura de archivos", "_TocAvance04"),
    ("11. Base central SQLite y linaje", "_TocAvance05"),
    ("12. Validación en vivo con los tres motores", "_TocAvance06"),
    ("13. Evidencia multisitio previa (noviembre de 2026)", "_TocAvance07"),
    ("14. Detección de cambios entre ejecuciones", "_TocAvance08"),
]
TITULO_LIMITACIONES = "15. Limitaciones"
TITULO_ANEXO_D = "Anexo D. Matriz completa de escenarios (evidencia previa)"
OFFSET_PAGINA = 1  # la numeración impresa empieza una página después de la portada


def paginas_desde_pdf(pdf: Path) -> dict[str, int]:
    """Página impresa de cada título (línea idéntica al título) leyendo un PDF previo."""
    from pypdf import PdfReader

    paginas: dict[str, int] = {}
    for indice, pagina in enumerate(PdfReader(str(pdf)).pages):
        for linea in (pagina.extract_text() or "").splitlines():
            paginas.setdefault(re.sub(r"\s+", " ", linea.strip()), indice + 1 - OFFSET_PAGINA)
    return paginas


def actualizar_toc(doc, paginas: dict[str, int]) -> None:
    """Añade las entradas nuevas al índice y, si hay PDF previo, corrige los números de página."""
    toc = [p for p in doc.paragraphs if p.style.name.startswith("toc")]
    plantilla = next(p for p in toc if p.text.startswith("7. Limitaciones"))
    referencia = plantilla._p
    for titulo, ancla in ENTRADAS_NUEVAS:
        nuevo = copy.deepcopy(referencia)
        nuevo.find(qn("w:hyperlink")).set(qn("w:anchor"), ancla)
        ts = list(nuevo.iter(qn("w:t")))
        ts[0].text = titulo
        for it in nuevo.iter(qn("w:instrText")):
            it.text = f" PAGEREF {ancla} \\h "
        referencia.addprevious(nuevo)
    list(referencia.iter(qn("w:t")))[0].text = TITULO_LIMITACIONES
    anexo_c = next(p for p in toc if p.text.startswith("Anexo C"))
    nuevo = copy.deepcopy(anexo_c._p)
    nuevo.find(qn("w:hyperlink")).set(qn("w:anchor"), "_TocAvance09")
    list(nuevo.iter(qn("w:t")))[0].text = TITULO_ANEXO_D
    for it in nuevo.iter(qn("w:instrText")):
        it.text = " PAGEREF _TocAvance09 \\h "
    anexo_c._p.addnext(nuevo)
    for p in doc.paragraphs:
        if not p.style.name.startswith("toc"):
            continue
        ts = list(p._p.iter(qn("w:t")))
        titulo = re.sub(r"\s+", " ", "".join(t.text or "" for t in ts[:-1]).strip())
        if titulo in paginas:
            ts[-1].text = str(paginas[titulo])


FIGURAS = ROOT / "docs" / "figuras"


def sustituir_figura(doc, inicio_pie: str, archivo: str) -> None:
    """Reemplaza la imagen del párrafo anterior al pie indicado (conserva ancho y posición)."""
    from PIL import Image

    pie = find_par(doc, inicio_pie)._p
    dibujo = pie.getprevious().find(".//" + qn("w:drawing"))
    parte = doc.part.related_parts[dibujo.find(".//" + qn("a:blip")).get(qn("r:embed"))]
    ruta = FIGURAS / archivo
    parte._blob = ruta.read_bytes()
    ancho, alto = Image.open(ruta).size
    for nodo in dibujo.iter(qn("wp:extent")):
        nodo.set("cy", str(round(int(nodo.get("cx")) * alto / ancho)))
    for nodo in dibujo.iter(qn("a:ext")):
        if nodo.get("cx"):
            nodo.set("cy", str(round(int(nodo.get("cx")) * alto / ancho)))


def fila_de(tabla, inicio: str):
    return next(r for r in tabla.rows if r.cells[0].text.startswith(inicio))


def poner_celda(tr, indice: int, valor: str) -> None:
    set_text(tr.findall(qn("w:tc"))[indice].find(qn("w:p")), valor)


def main(salida: Path, pdf_previo: Path | None) -> None:
    import io
    import subprocess

    bruto = subprocess.run(
        ["git", "show", "c1aff03:docs/INFORME_TECNICO.docx"], cwd=ROOT, capture_output=True, check=True
    ).stdout
    doc = docx.Document(io.BytesIO(bruto))
    b = Builder(doc)
    matriz = leer_matriz()
    cuerpo = matriz[2:]

    # ---------------------------------------------------------------- texto existente
    p = find_par(doc, "Este informe documenta el reto final")
    set_text(p._p, (
        "Este informe documenta el reto final de la materia: una herramienta de extracción web local, escrita en "
        "Python, que extrae todo el contenido útil de una URL con solo indicar la dirección y el tipo de extracción. "
        "Detecta sola los datos (registros repetidos, tablas, APIs JSON que la página consulta, JSON-LD, metadatos, "
        "enlaces, imágenes, documentos, encabezados y texto), los organiza en conjuntos con nombre, los limpia, registra "
        "su linaje por columna y siempre los guarda en CSV, Excel, JSON y SQLite, además de una base central que reúne "
        "todas las ejecuciones. Se usa desde una interfaz gráfica mínima (Tkinter) con un panel de progreso de nueve "
        "pasos, o desde código. Se detiene ante robots.txt, respuestas 401, 403 o 429, autenticación y CAPTCHA, sin "
        "evadirlos: el CAPTCHA solo pausa la extracción para que una persona lo resuelva."))

    p = find_par(doc, "Para validar la herramienta")
    set_text(p._p, (
        "Para validar la herramienta se ejecutaron 155 pruebas automatizadas con sitios simulados, se extrajeron en vivo "
        "(1 y 2 de diciembre de 2026) books.toscrape.com, redalyc.org y worldbank.org con los tres motores "
        "(Requests, Selenium y Playwright), y se conserva la evidencia previa de noviembre: un dataset de "
        "100 libros, diez escenarios sobre cinco sitios de práctica y la clasificación de siete sitios según su esquema "
        "de protección y la viabilidad legal de extraer sus datos. Todo el código, los datos, las evidencias y el video "
        "de demostración están en el repositorio https://github.com/DiegoSR01/TAD-HerramientaExtraccion. "))

    p = find_par(doc, "Desarrollar y validar una herramienta de extracción")
    set_text(p._p, (
        "Desarrollar y validar una herramienta de extracción web en Python (Requests, Selenium y Playwright) que, a partir "
        "de una URL y un tipo de extracción, obtenga de forma automatizada y responsable todo el contenido útil de la "
        "página y entregue datos estructurados, limpios y trazables, listos para su análisis."))

    p = find_par(doc, "Generar un dataset procesado")
    set_text(p._p, (
        "Generar datasets limpios y con linaje por columna en SQLite, CSV, Excel y JSON, con una base central que reúna "
        "todas las extracciones."))

    p = find_par(doc, "El paquete smart_scraper")
    set_text(p._p, (
        "El paquete smart_scraper se divide en siete módulos funcionales con una responsabilidad cada uno, más módulos de "
        "apoyo. El módulo app.py, mediante la función run_job, los orquesta en orden e informa su avance con un callback "
        "opcional, y gui.py ofrece la interfaz gráfica con el panel de progreso. Así cada etapa se puede probar o "
        "reemplazar por separado."))

    t0 = next(t for t in doc.tables if t.rows[0].cells[0].text == "Módulo")
    apoyo = [
        ("estrategia.py", "Clasificación del escenario detectado y estrategia recomendada (requests, selenium, api o detener)"),
        ("autoselect.py", "Selección automática de registros, campos y paginación (detectar_estructura)"),
        ("fuentes.py", "Tablas, JSON-LD, metadatos, enlaces, imágenes, documentos, texto y APIs capturadas del navegador; puntaje del conjunto principal"),
        ("conjuntos.py", "Contrato ConjuntoDatos y tipos de conjunto (TIPOS_CONJUNTO) entre el motor y el almacenamiento"),
        ("base_central.py", "Base central extracciones.sqlite con todas las ejecuciones (registrar_en_base_central, leer_conjunto)"),
        ("jerarquia.py", "Jerarquía completa del DOM, un registro por elemento (opcional)"),
        ("intervencion.py", "Pausa ante CAPTCHA con intervención humana y canal hilo-interfaz"),
    ]
    ultima = t0.rows[-1]._tr
    for archivo, resp in reversed(apoyo):
        nueva = copy.deepcopy(t0.rows[-1]._tr)
        for tc, val in zip(nueva.findall(qn("w:tc")), ["Apoyo", archivo, resp]):
            set_text(tc.find(qn("w:p")), val)
        ultima.addnext(nueva)

    p = find_par(doc, "Los límites de seguridad viven")
    set_text(p._p, (
        "Los límites de seguridad viven en la configuración y se validan antes de cada ejecución. La interfaz usa los "
        "valores automáticos de config_extraer_todo: hasta 5 páginas del mismo host, 1 000 registros, pausa de 1,5 s, 20 s "
        "de tiempo límite y, con navegador, 3 desplazamientos; el máximo configurable por código es de 10 páginas, "
        "1 000 registros, 5 desplazamientos y 5 clics en «cargar más», con pausa mínima de un segundo y tope de 2 MB por "
        "documento."))

    set_text(find_par(doc, "Figura 1.")._p, (
        "Figura 1. Interfaz actual con books.toscrape.com y el método Automático: nueve pasos completados y tarjeta de "
        "resultado (Requests, 5 páginas, 100 registros × 6 columnas). El aviso de JavaScript es solo una heurística"))
    sustituir_figura(doc, "Figura 1.", "figura1_interfaz_books_resultado.png")

    p = find_par(doc, "La función _acquire_selenium")
    set_text(p._p, p.text + (
        " Hoy la misma función se usa desde la sesión de navegador del motor automático, que además captura las APIs JSON "
        "que la página consulta (sección 8)."))

    p = find_par(doc, "El script scripts/build_dataset.py")
    set_text(p._p, p.text.replace(
        "usa la propia herramienta (ScrapeConfig y run_job) sobre books.toscrape.com: selector",
        "usa la propia herramienta (ScrapeConfig y run_job, con configuración explícita por código) sobre "
        "books.toscrape.com: selector"))

    # Pruebas
    p = find_par(doc, "tests/test_pipeline.py levanta")
    set_text(p._p, (
        "La suite tiene 155 pruebas aprobadas (python -m pytest -o addopts=\"\" -q: 155 passed en unos 18 s). Usan un "
        "servidor HTTP local con sitios simulados y adaptadores de navegador simulados, de modo que no envían solicitudes "
        "a páginas públicas. Cubren: el flujo con escenarios estático, JavaScript, carga bajo demanda, API, paginación, "
        "tabla, autenticación y CAPTCHA; el orden y los estados de los nueve pasos del progreso; el clasificador de "
        "escenarios; la detección de cambios con migración de SQLite; la pausa por CAPTCHA con intervención humana; la "
        "selección automática de registros y campos; las fuentes de datos (tablas, JSON-LD, metadatos y captura de "
        "API); la jerarquía DOM; las carpetas de salida con nombre del sitio, todos los formatos y el linaje; la base "
        "central y la interfaz mínima. La prueba visual de la interfaz se omite si Tk no puede abrir una ventana, lo que "
        "no es un fallo. Como los navegadores se simulan, estas pruebas no sustituyen la validación en vivo de la "
        "sección 12."))
    tabla_pruebas = b.table(
        [4300, 1000, 3538], ["Archivo de pruebas", "Pruebas", "Área"],
        [["tests/test_pipeline.py", "14", "Flujo completo contra sitios simulados"],
         ["tests/test_progreso_y_cambios.py", "18", "Progreso de 9 pasos, clasificador, cambios entre ejecuciones"],
         ["tests/test_captcha_intervencion.py", "25", "Pausa por CAPTCHA con intervención humana"],
         ["tests/test_autoselect.py", "15", "Selección automática de registros, campos y paginación"],
         ["tests/test_fuentes.py", "35", "Tablas, JSON-LD, metadatos, captura de APIs, calidad y selección del principal"],
         ["tests/test_jerarquia_dom.py", "6", "Jerarquía DOM completa"],
         ["tests/test_salidas.py", "32", "Carpetas con nombre del sitio, todos los formatos, LEEME y linaje"],
         ["tests/test_base_central.py", "5", "Base central y vistas"],
         ["tests/test_gui.py", "5", "Interfaz mínima (la prueba visual puede omitirse sin pantalla)"],
         ["Total", "155", "155 aprobadas"]], size=18)
    # Se coloca tras la tabla de escenarios original, separada por un párrafo (si no, Word las fusiona).
    t_esc = next(t for t in doc.tables if t.rows[0].cells[0].text.startswith("Sitio simulado"))
    sep = b.body("")
    t_esc._tbl.addnext(sep)
    sep.addnext(tabla_pruebas)
    set_text(find_par(doc, "Figura 5.")._p, "Figura 5. Ejecución de pytest: 155 pruebas aprobadas")
    sustituir_figura(doc, "Figura 5.", "figura5_pytest_155.png")

    # Clasificación
    p = find_par(doc, "La clasificación de siete sitios")
    set_text(p._p, p.text.replace(
        "Por eso la herramienta se detiene ante bloqueos en lugar de evadirlos.",
        "Por eso la herramienta se detiene ante bloqueos, autenticación y CAPTCHA en lugar de evadirlos, y los reporta "
        "como incidencias."))

    # Video
    p = find_par(doc, "El video video/demo_en_vivo.mp4")
    set_text(p._p, (
        "El entregable principal es el video video/demo_extraccion_total.mp4 (5:00, 1920×1080, con versión sin "
        "subtítulos y guion en video/guion_demo_extraccion_total.md). Es una grabación real de la interfaz actual, "
        "generada con video/grabar_demo_extraccion_total.py: muestra los tres escenarios en vivo (books.toscrape.com "
        "con el método Automático y Requests, redalyc.org con Automático que cambia a Selenium y worldbank.org con "
        "Playwright), la carpeta de salida con el LEEME, el Excel y la base central consultada con SQL, y la ejecución "
        "de las 155 pruebas. Los videos de noviembre, video/demo_avance.mp4 (3:20) y video/demo_en_vivo.mp4 (3:16), "
        "se conservan como versiones previas, con la interfaz anterior (campos de selectores y diagnóstico aparte). "
        "Las figuras 1, 5 y 6 son fotogramas del video nuevo."))
    set_text(find_par(doc, "Figura 6.")._p, (
        "Figura 6. Resultado de la extracción de redalyc.org: Automático cambió a Selenium y el conjunto principal es la "
        "API api_paisesproduccion (174 registros, 7 columnas), entre 11 conjuntos"))
    sustituir_figura(doc, "Figura 6.", "figura6_resultado_redalyc.png")

    # Conclusiones
    p = find_par(doc, "La herramienta cumple el flujo completo")
    set_text(p._p, (
        "La herramienta cumple el flujo completo de adquisición de datos con una interfaz mínima: con solo la URL y el "
        "tipo de extracción detecta el escenario, elige el método (Automático empieza con Requests y cambia a navegador "
        "si la página se genera con JavaScript), extrae todo en conjuntos con nombre, elige el principal, limpia y valida "
        "los datos, registra el linaje por columna y siempre los guarda en CSV, Excel, JSON y SQLite, más una base "
        "central. Las 155 pruebas aprobadas y la validación en vivo con Requests, Selenium y Playwright sobre "
        "books.toscrape.com, redalyc.org y worldbank.org lo confirman; la evidencia de noviembre (10 escenarios, 5 sitios, "
        "186 registros y 3 incidencias detectadas sin evadirlas) muestra que los límites legales se mantienen."))

    # Limitaciones: título + viñetas (negrita inicial + texto normal, como las originales)
    lim = find_par(doc, "7. Limitaciones", 1)
    set_text(lim._p, TITULO_LIMITACIONES)
    plantilla_lim = copy.deepcopy(find_par(doc, "Sin automatizar el login")._p)

    def viñeta_lim(inicio: str, titulo: str, resto: str, existente=None):
        el = existente if existente is not None else copy.deepcopy(plantilla_lim)
        ts = list(el.iter(qn("w:t")))
        ts[0].text, ts[1].text = titulo + ":", " " + resto
        ts[1].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        for t in ts[2:]:
            t.text = ""
        return el

    viñeta_lim("", "Diagnóstico y selección heurísticos", (
        "la detección de registros, campos, paginación, CAPTCHA, login, scroll infinito y del conjunto principal usa "
        "heurísticas (puntaje por tipo y tamaño) y puede equivocarse; el LEEME y el linaje permiten revisar qué se "
        "eligió y por qué."), find_par(doc, "Diagnóstico heurístico")._p)
    anterior = find_par(doc, "Selenium por página")
    viñeta_lim("", "Una sesión de navegador por ejecución", (
        "con Selenium o Playwright se reutiliza una sesión durante la extracción; los desplazamientos son fijos (3) y no "
        "hay captura exhaustiva de sitios con scroll infinito."), anterior._p)
    for titulo, resto in reversed([
        ("Validación en vivo acotada", "Selenium y Playwright se validaron en tres sitios (books.toscrape.com, redalyc.org "
         "y worldbank.org), cada uno con pocas peticiones; no hay garantía para otros sitios con protecciones, "
         "estructuras o APIs distintas."),
        ("PostgreSQL y MongoDB solo con mocks", "se activan únicamente si existe la variable de entorno "
         "(SCRAPER_POSTGRES_DSN o SCRAPER_MONGODB_URI) y el driver; no se verificaron contra servidores reales."),
        ("APIs capturadas", "se examinan hasta 30 respuestas JSON por página (2 MB cada una) y se descartan las de "
         "analítica, cookies, consentimiento y encuestas; una API útil con nombre de ruta de configuración podría "
         "quedar como secundaria."),
        ("Evidencia multisitio de noviembre", "usa sandboxes y demos públicas con la configuración de esa fecha; "
         "demuestra el motor y los límites legales, no la viabilidad de portales reales. La autenticación se evidencia "
         "como detección y detención, no como acceso."),
        ("Evaluación legal preliminar", "no es asesoría legal; antes de extraer datos reales hay que confirmar "
         "términos, finalidad y tratamiento de datos personales."),
    ]):
        anterior._p.addnext(viñeta_lim("", titulo, resto))

    # ---------------------------------------------------------------- secciones nuevas
    nuevos: list = []
    H, P = b.h2, b.body

    nuevos.append(H(ENTRADAS_NUEVAS[0][0], ENTRADAS_NUEVAS[0][1]))
    nuevos.append(P(
        "La interfaz (gui.py) solo pide dos datos: la URL y el «Tipo de extracción», con las opciones Automático "
        "(recomendado), Requests, Selenium, Playwright (se marca «no instalado» si falta) y API JSON (pide confirmar una "
        "vez que se tiene autorización para el endpoint). Un único botón, «Extraer todo» (o Enter en la URL), inicia la "
        "tarea en un hilo de trabajo. No hay selectores, campos, paginación, límites ni formato que configurar: la "
        "herramienta detecta los datos y siempre genera todos los formatos. Las «Opciones avanzadas», plegadas por "
        "defecto, solo permiten cambiar la carpeta base de las extracciones y activar la jerarquía DOM completa (un "
        "registro por elemento, hasta 20 000 por página). Para afinar selectores o límites se usa la API de Python "
        "(ScrapeConfig y run_job); config_extraer_todo(url, método) crea la configuración de la interfaz."))
    nuevos.append(P(
        "Mientras corre, el panel de progreso muestra el flujo de nueve pasos: 1) ingreso de URL y validación, "
        "2) diagnóstico automatizado, 3) presentación de resultados, 4) selección de datos, 5) configuración de "
        "extracción, 6) ejecución del motor, 7) limpieza y validación, 8) almacenamiento y 9) reporte final. Cada paso "
        "pasa por los estados pendiente, en ejecución, completado, error o bloqueado, y se acompaña de una barra con el "
        "contador n / 9, el tiempo transcurrido, un cuadro «Escenario detectado / Estrategia» (en naranja como "
        "INCIDENCIA si el acceso se detiene) y un registro con marcas de tiempo. Al terminar aparece una tarjeta de "
        "resultado con el sitio, el estado, el conjunto principal y la carpeta, con los botones «Abrir carpeta», "
        "«Abrir LEEME», «Abrir Excel» y «Abrir base central». El progreso se notifica con un callback opcional "
        "(run_job(config, progress=cb)); sin él, el comportamiento es el mismo."))
    nuevos.append(P(
        "Método Automático. Empieza con Requests (una petición HTML acotada) y cambia a navegador (Selenium) si la "
        "página se genera con JavaScript. Los indicios son: marcadores de plantilla sin renderizar ({{ }}) o ng-app "
        "(AngularJS); contenedores de una aplicación de una sola página vacíos (#root, #app, #__next, app-root); muy "
        "poco texto visible con varios scripts o el aviso de activar JavaScript; bloques armados con JavaScript en "
        "plantillas tipo Adobe Edge Delivery/AEM (section-metadata, aem.js, componentes web con guion, varios módulos); "
        "y la ausencia de datos repetidos o tablas en una página con poco texto y scripts. Si el navegador no se puede "
        "abrir, continúa con Requests y lo avisa en el reporte."))
    nuevos.append(P(
        "El módulo estrategia.py convierte el diagnóstico del inspector en un Scenario (etiqueta, estrategia, motivo, "
        "señales y bandera de bloqueo) mediante classify_scenario. La clasificación apoya la decisión del operador y no "
        "sustituye la revisión legal."))
    nuevos.append(b.table(
        [3600, 5238], ["Escenario detectado", "Estrategia recomendada"],
        [["CAPTCHA o bloqueo (HTTP 403/429)", "detener: incidencia; solo con Selenium/Playwright desde la interfaz se pausa para intervención humana"],
         ["Requiere autenticación", "detener, salvo permisos legítimos"],
         ["API JSON", "api, con autorización confirmada"],
         ["Scroll infinito", "selenium con desplazamientos acotados"],
         ["Carga bajo demanda (botón)", "selenium con clics acotados"],
         ["JavaScript/SPA", "selenium (o playwright)"],
         ["Paginación", "requests con selector de siguiente y límite de páginas"],
         ["Tablas", "requests"],
         ["HTML estático", "requests"]]))
    nuevos.append(P(""))
    nuevos.append(P(
        "Límites legales intactos. La extracción se detiene ante rutas que robots.txt no permite, respuestas 401, 403 y "
        "429, formularios de login y CAPTCHA, y nunca los evade. Con Requests o API (o sin interfaz) el CAPTCHA detiene la "
        "ejecución. Con Selenium o Playwright desde la interfaz la extracción se pausa: el navegador sigue abierto "
        "(si estaba en modo headless se relanza visible con las cookies copiadas) y aparece un aviso con «Continuar», "
        "«Omitir esta página» y «Cancelar extracción»; una persona resuelve el CAPTCHA a mano. «Continuar» revisa la "
        "página y vuelve a avisar si el CAPTCHA sigue; «Omitir» (o agotar la espera, 300 s por defecto) registra la URL "
        "como omitida; «Cancelar» guarda lo extraído con estado cancelled. Cada evento queda en el log y en el informe. "
        "Además rigen los límites de páginas, registros y pausa mínima."))

    nuevos.append(H(ENTRADAS_NUEVAS[1][0], ENTRADAS_NUEVAS[1][1]))
    nuevos.append(P(
        "Una ejecución ya no produce una sola tabla anónima, sino varios conjuntos de datos con nombre "
        "(ConjuntoDatos, en conjuntos.py), cada uno con su origen documentado: nombre, tipo, descripción, registros, "
        "origen de cada campo, URL de origen, selector de registros y marca de principal. Los tipos están en "
        "conjuntos.TIPOS_CONJUNTO:"))
    nuevos.append(b.table(
        [2000, 6838], ["Tipo de conjunto", "Qué contiene"],
        [["registros_html", "Elementos repetidos de la página (tarjetas, filas, artículos)"],
         ["tabla_html", "Tabla HTML de la página, con sus encabezados"],
         ["api_json", "Respuesta JSON de una API que la página consulta; capturada del tráfico en Selenium (registros de rendimiento y CDP) y en Playwright (page.on(\"response\")), o del endpoint autorizado en modo API"],
         ["json_embebido", "Datos estructurados embebidos en el HTML (JSON-LD, estado inicial como __NEXT_DATA__)"],
         ["metadatos", "Título, descripción, Open Graph, idioma y canonical"],
         ["enlaces", "Enlaces de la página (texto, URL, interno o externo)"],
         ["imagenes", "Imágenes (src, alt)"],
         ["documentos", "Enlaces a archivos descargables (PDF, Office, CSV, ZIP…)"],
         ["encabezados", "Jerarquía de títulos h1 a h6"],
         ["texto", "Párrafos del contenido principal"],
         ["dom", "Jerarquía DOM completa (solo si se activa la opción avanzada)"]]))
    nuevos.append(P(""))
    nuevos.append(P(
        "Selección del conjunto principal. fuentes.seleccionar_principal marca exactamente un conjunto con datos, el que "
        "mejor representa la página, según fuentes.puntuar. El orden de prioridad es: api_json con al menos 3 registros y "
        "3 campos; registros_html; json_embebido con varios registros; api_json pequeño; la tabla más grande; la jerarquía "
        "DOM; el texto; y por último documentos, encabezados, enlaces, metadatos e imágenes. Dentro de un mismo nivel "
        "manda registros × min(columnas, 12). Una API cuyo nombre de ruta corresponde a traducciones, configuración, "
        "idioma, banners o menús, o cuyos registros son la misma cosa en otro idioma, baja al nivel mínimo y no puede ser "
        "principal. Es una heurística: el resto de conjuntos se guarda igual y se puede consultar."))

    nuevos.append(H(ENTRADAS_NUEVAS[2][0], ENTRADAS_NUEVAS[2][1]))
    nuevos.append(P(
        "La extracción automática aplica reglas de calidad para que lo guardado sea contenido y no ruido de la plantilla:"))
    for t in [
        "Se descartan bloques ocultos o de configuración (atributos hidden y aria-hidden, display:none, clases como "
        "sr-only o d-none, metadatos de plantillas tipo AEM) y los valores que parecen código o configuración "
        "(«sec-spacing», «bg-primary-blue», «false»).",
        "Se descartan las APIs de analítica, publicidad, cookies, consentimiento y encuestas emergentes (por host y por "
        "ruta); traducciones, banners e idioma se guardan pero nunca son el conjunto principal.",
        "Se repara el mojibake (texto con acentos mal codificados) en los valores y se limpia el HTML residual.",
        "Las URL de enlaces e imágenes se vuelven absolutas respecto a la página de origen.",
        "Los nombres de campo son semánticos (slug_columna y nombres_unicos), derivados del selector, de la ruta JSON o "
        "del texto del encabezado, y se hacen únicos dentro del conjunto.",
        "La limpieza general recorta y colapsa espacios, convierte vacíos a nulo y elimina duplicados; cada columna "
        "registra estas transformaciones en el linaje.",
    ]:
        nuevos.append(b.bullet(t))

    nuevos.append(H(ENTRADAS_NUEVAS[3][0], ENTRADAS_NUEVAS[3][1]))
    nuevos.append(P(
        "Cada ejecución crea su propia carpeta dentro de extracciones/ con el nombre <sitio>_<AAAA-MM-DD>_<HHMM> (con _2, "
        "_3… si ya existe). El sitio sale del host de la URL (storage.etiqueta_sitio): sin www. ni sufijo público y con "
        "el subdominio detrás si lo hay; por ejemplo, www.worldbank.org da worldbank, data.worldbank.org da "
        "worldbank_data y books.toscrape.com da toscrape_books. Todos los archivos llevan ese prefijo, así que se "
        "identifican solos aunque se copien a otra carpeta. Siempre se generan todos los formatos, sin elegirlos. "
        "Ejemplo real: extracciones/redalyc_2026-12-02_1116/."))
    nuevos.append(b.table(
        [3100, 2400, 3338], ["Archivo", "Formato", "Contenido"],
        [["<sitio>_LEEME.md", "Markdown", "Reporte legible: empezar aquí; lista y explica cada archivo, el conjunto principal, calidad, cambios y avisos"],
         ["<sitio>_dataset.xlsx", "Excel", "Hoja «resumen», una hoja por conjunto (el principal primero) y «linaje»"],
         ["<sitio>_datos.json", "JSON", "Todos los conjuntos con descripción, tipo, origen de campos y registros"],
         ["<sitio>_base_datos.sqlite", "SQLite", "Una tabla por conjunto (columnas numéricas tipadas) más linaje, ejecucion y conjuntos"],
         ["<sitio>_linaje.csv", "CSV", "De dónde sale cada columna, % completo, ejemplo y limpieza"],
         ["<sitio>_reporte.json", "JSON", "Reporte técnico estructurado, con claves en español"],
         ["<sitio>_perfil.json", "JSON", "Configuración usada, sin credenciales"],
         ["<sitio>_ejecucion.log", "Texto", "Registro técnico de esa ejecución"],
         ["csv/<sitio>_<conjunto>.csv", "CSV (UTF-8 con BOM)", "Un archivo por conjunto: tablas, enlaces, imágenes, metadatos, APIs…"],
         ["extracciones/extracciones.sqlite", "SQLite", "Base central con todas las ejecuciones de todos los sitios"],
         ["extracciones/indice_extracciones.csv", "CSV", "Una fila por ejecución: fecha, carpeta, sitio, método, estado y registros"]], size=18))
    nuevos.append(P(""))
    nuevos.append(P(
        "Las ejecuciones bloqueadas o fallidas solo dejan LEEME, reporte y log que explican qué pasó. PostgreSQL y MongoDB "
        "son opcionales: se usan automáticamente solo si existe la variable de entorno (SCRAPER_POSTGRES_DSN o "
        "SCRAPER_MONGODB_URI) y el driver está instalado; guardan el conjunto principal y el linaje, y si no, se omiten "
        "en silencio. Las cadenas de conexión no se guardan en el código ni en los perfiles."))

    nuevos.append(H(ENTRADAS_NUEVAS[4][0], ENTRADAS_NUEVAS[4][1]))
    nuevos.append(P(
        "Toda ejecución, también las bloqueadas o fallidas, se agrega a la base central extracciones/extracciones.sqlite "
        "(base_central.py) para consultar juntas las extracciones de todos los sitios, con SQL o con DB Browser for "
        "SQLite."))
    nuevos.append(b.table(
        [2800, 6038], ["Tabla o vista", "Contenido"],
        [["ejecuciones", "Una fila por ejecución: fecha, sitio, URL, método, estado, carpeta, conjunto principal, registros, avisos y error"],
         ["conjuntos", "Una fila por conjunto de cada ejecución: tipo, descripción, URL de origen, registros, columnas y si es el principal"],
         ["registros", "Una fila por registro; la columna datos es un objeto JSON {columna: valor}"],
         ["linaje", "Linaje por columna (las mismas columnas que el linaje CSV)"],
         ["v_ultimas_ejecuciones", "Ejecuciones de la más reciente a la más antigua"],
         ["v_registros_principales", "Registros del conjunto principal de cada ejecución, con sitio y fecha"],
         ["v_ultima_por_sitio", "La ejecución más reciente de cada sitio"]]))
    nuevos.append(P(""))
    nuevos.append(P("Ejemplo de consulta sobre la base central (campos de los registros principales de un sitio):"))
    for linea in [
        "SELECT sitio, fecha_hora,",
        "       json_extract(datos, '$.titulo')  AS titulo,",
        "       json_extract(datos, '$.autores') AS autores",
        "FROM v_registros_principales",
        "WHERE sitio = 'redalyc.org';",
    ]:
        nuevos.append(b.code(linea))
    nuevos.append(P(
        "Los nombres de campo dependen del conjunto principal de cada sitio. Desde Python, "
        "base_central.leer_conjunto(base, id_ejecucion, conjunto) reconstruye un conjunto como DataFrame."))
    nuevos.append(P(
        "Linaje. Cada conjunto aporta una fila por columna (transform.COLUMNAS_LINAJE) a <sitio>_linaje.csv, a la hoja "
        "«linaje» de Excel y a la tabla linaje de SQLite y de la base central. Las columnas son:"))
    nuevos.append(b.table(
        [3000, 5838], ["Columna de linaje", "Significado"],
        [["conjunto, tipo_conjunto, archivo", "Conjunto de datos, su tipo y el CSV donde está guardada la columna"],
         ["columna", "Nombre del campo en el conjunto"],
         ["origen", "Selector CSS, ruta JSON o meta etiqueta de donde sale"],
         ["url_origen, metodo", "Página o endpoint de origen y método de adquisición usado"],
         ["fecha_extraccion, id_ejecucion", "Instante de la extracción e identificador de la ejecución"],
         ["registros_con_valor, registros_vacios, porcentaje_completo", "Completitud de la columna"],
         ["ejemplo_valor", "Primer valor no vacío, truncado a 80 caracteres"],
         ["requerido, transformaciones", "Si el campo era obligatorio y la limpieza aplicada"]], size=18))
    nuevos.append(P(""))

    nuevos.append(H(ENTRADAS_NUEVAS[5][0], ENTRADAS_NUEVAS[5][1]))
    nuevos.append(P(
        "El 1 y el 2 de diciembre de 2026 se ejecutó la interfaz mínima (la misma configuración config_extraer_todo) en "
        "vivo con tres sitios reales y los tres motores, con pocas peticiones por sitio y dentro de los límites de la "
        "herramienta. Las pruebas automatizadas simulan los navegadores; esta validación los ejerce de verdad."))
    nuevos.append(b.table(
        [1900, 2000, 4938], ["Sitio", "Motor", "Resultado"],
        [["books.toscrape.com", "Automático (eligió Requests) y Playwright",
          "5 páginas; 100 libros × 6 columnas en ambos casos"],
         ["redalyc.org (página de artículos)", "Automático (cambió a Selenium)",
          "10 artículos × 53 columnas, con acentos correctos tras reparar el mojibake"],
         ["redalyc.org (portada)", "Playwright",
          "Conjunto principal api_paisesproduccion con 174 registros, más otras APIs capturadas y 40 registros HTML"],
         ["worldbank.org/en/home", "Selenium y Playwright",
          "8 tarjetas de programas con imagen absoluta, título, descripción y enlace; además JSON-LD, metadatos, enlaces e imágenes"]],
        size=18))
    nuevos.append(P(""))
    nuevos.append(P(
        "Las portadas de redalyc.org y worldbank.org muestran el valor de capturar las APIs del tráfico: redalyc.org "
        "alimenta su mapa de producción por país con un JSON, y worldbank.org arma sus tarjetas con JavaScript. Las APIs de "
        "textos fijos y configuración se guardan como conjuntos secundarios, sin ser el principal. El índice "
        "extracciones/indice_extracciones.csv registra, por ejemplo, la extracción de worldbank.org con el método "
        "automático (13 conjuntos, 8 registros principales) y con Playwright (14 conjuntos, 8 registros principales)."))

    nuevos.append(H(ENTRADAS_NUEVAS[6][0], ENTRADAS_NUEVAS[6][1]))
    nuevos.append(P(
        "Esta sección conserva la evidencia del 20 de noviembre de 2026, anterior a la interfaz «Extraer todo». Se obtuvo "
        "con scripts/evidencia_extraccion.py, que ejecuta diez escenarios declarativos (cada uno es solo una configuración "
        "ScrapeConfig con selectores explícitos; no hay un scraper por sitio) a través del mismo motor, "
        "smart_scraper.app.run_job. Sigue siendo válida como demostración de los límites legales y de los mecanismos "
        "cubiertos, pero no describe la interfaz actual. Controles de cortesía: consulta previa de robots.txt (si no "
        "permite la ruta, el escenario se omite), User-Agent identificado, pausa de 2 s, máximo 3 páginas y una sola "
        "corrida (unas 30 peticiones públicas). Se probaron 5 sitios (books.toscrape.com, google.com, nopecha.com, "
        "quotes.toscrape.com y scrapethissite.com), con 9 mecanismos y 3 métodos (requests, selenium y api): 7 "
        "extracciones completadas (186 registros) y 3 incidencias o restricciones con informe."))
    nuevos.append(b.table(
        [1500, 1900, 2538, 1400, 1500],
        ["Escenario", "Sitio", "Estrategia elegida", "Resultado", "Viabilidad"],
        [[r[0], r[1], re.sub(r"\s*\[[a-z]+\]$", "", r[3]), f"{r[4]} ({r[5]} reg.)", r[7]] for r in cuerpo], size=16))
    nuevos.append(P(""))
    nuevos.append(P(
        "Correspondencia con los nueve criterios de aceptación del reto: HTML estático (escenario 01, 10 registros); "
        "sitio con JavaScript (02, Selenium, 10); información vía API (03, 10); paginación (04, 60 registros en 3 "
        "páginas); scroll infinito (05, Selenium con dos desplazamientos, 30); contenido bajo demanda (07, clic acotado, "
        "16); tablas (06, 50 registros en 2 páginas); autenticación (08, se detecta el formulario de login y se detiene "
        "sin enviar credenciales) y CAPTCHA con reporte de incidencia (09, omitido porque el robots.txt de Google no "
        "permite la ruta, y 10, demo de nopecha.com: CAPTCHA detectado y ejecución detenida con informe, sin intentar "
        "resolverlo)."))
    nuevos.append(P(
        "Los resultados se consolidaron en datasets/multisitio/ (dataset_multisitio.sqlite, .xlsx y .csv, más "
        "runs/<escenario>/ con el informe y los registros crudos). La matriz completa está en "
        "docs/evidencias/MATRIZ_ESCENARIOS.md y el resultado crudo en docs/evidencias/extraccion_2026-11-20.json; el "
        "Anexo D la reproduce con todas sus columnas."))

    nuevos.append(H(ENTRADAS_NUEVAS[7][0], ENTRADAS_NUEVAS[7][1]))
    nuevos.append(P(
        "La función compare_and_store_snapshot (storage.py) guarda por host el último snapshot y lo compara con la "
        "ejecución actual. Además de campos añadidos o faltantes, endpoints nuevos o eliminados y variación de "
        "registros, registra: selector_changes (selectores que cambiaron, con valor anterior y posterior), new_columns "
        "(columnas nuevas), json_structure_added y json_structure_removed (rutas de claves del JSON que aparecieron o "
        "desaparecieron), record_count_previous, record_count_delta y record_count_percent (volumen del conjunto "
        "principal anterior, diferencia y porcentaje) y changes_detected (bandera global). El historial vive en "
        "extracciones/.historial_cambios.sqlite3 y la tabla run_snapshots se migra automáticamente con ALTER TABLE si "
        "proviene de una versión anterior. No se comparan los valores de cada campo entre ejecuciones."))

    for el in nuevos:
        lim._p.addprevious(el)

    # ---------------------------------------------------------------- índice
    paginas = paginas_desde_pdf(pdf_previo) if pdf_previo else {}
    actualizar_toc(doc, paginas)

    # ---------------------------------------------------------------- Anexo B
    t5 = next(t for t in doc.tables if t.rows[0].cells[0].text.startswith("Entregable solicitado"))
    poner_celda(fila_de(t5, "Base de datos")._tr, 1,
                "extracciones/ (base central y una carpeta por ejecución con SQLite, CSV, Excel y JSON, con linaje); "
                "datasets/books_toscrape.* (100 filas) y datasets/multisitio/ (186 registros, evidencia de noviembre)")
    poner_celda(fila_de(t5, "Evidencia de pruebas")._tr, 1,
                "docs/evidencias/ (sitios_2026-11-09.json, MATRIZ_ESCENARIOS.md y extraccion_2026-11-20.json), "
                "validación en vivo (sección 12), Anexos A y D")
    v = fila_de(t5, "Video")._tr
    poner_celda(v, 1, "video/demo_extraccion_total.mp4 (5:00) con guion en video/guion_demo_extraccion_total.md; versiones previas: video/demo_avance.mp4 y video/demo_en_vivo.mp4")
    poner_celda(v, 2, "Cumplido (5:00)")
    extra = copy.deepcopy(fila_de(t5, "Documento")._tr)
    for tc, val in zip(extra.findall(qn("w:tc")), ["Pruebas automatizadas", "tests/ (155 pruebas aprobadas, sección 4)", "Cumplido"]):
        set_text(tc.find(qn("w:p")), val)
    v.addprevious(extra)

    # ---------------------------------------------------------------- Anexo C
    set_text(find_par(doc, "python -m pytest -v")._p,
             "python -m pytest -o addopts=\"\" -q            # 155 pruebas con sitios simulados")
    set_text(find_par(doc, "python -m smart_scraper.gui")._p,
             "python -m smart_scraper.gui                 # interfaz gráfica: URL + «Extraer todo»")
    ev = find_par(doc, "python scripts/evidencia_sitios.py")
    ev._p.addnext(b.code("python scripts/evidencia_extraccion.py     # evidencia de noviembre: 10 escenarios, 5 sitios (requiere Chrome)"))

    # ---------------------------------------------------------------- Anexo D (apaisado, al final)
    sect = doc.element.body.find(qn("w:sectPr"))
    sect.addprevious(b.h2(TITULO_ANEXO_D, "_TocAvance09"))
    sect.addprevious(b.body(
        "Evidencia previa generada por scripts/evidencia_extraccion.py el 2026-11-20 (UTC). Cada fila es una configuración "
        "del mismo motor (run_job)."))
    hdr = ["Escenario", "Sitio", "Mecanismo detectado", "Estrategia elegida", "Resultado", "Reg.", "Protección", "Viabilidad"]
    sect.addprevious(b.table(
        [1500, 1700, 1650, 2300, 1300, 600, 2022, 2500], hdr,
        [[r[0], r[1], r[2], re.sub(r"\s*\[[a-z]+\]$", "", r[3]), r[4], r[5], r[6], r[7]] for r in cuerpo], size=16))
    sect.addprevious(b.body(""))

    doc.save(str(salida))
    print(f"Informe generado: {salida}")


if __name__ == "__main__":
    args = sys.argv[1:]
    pdf = None
    if "--paginas-desde-pdf" in args:
        i = args.index("--paginas-desde-pdf")
        pdf = Path(args[i + 1])
        del args[i:i + 2]
    main(Path(args[0]) if args else ROOT / "docs" / "INFORME_TECNICO.docx", pdf)
