"""Pruebas de las fuentes de datos (``smart_scraper.fuentes``) y del modo automático.

Todo es offline: HTML/JSON de ejemplo, entradas falsas del registro de red de
Chrome y un servidor HTTP local.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from smart_scraper import extractor, fuentes, inspector
from smart_scraper.conjuntos import ConjuntoDatos
from smart_scraper.config import AcquisitionMethod, FieldRule, ScrapeConfig, load_profile, save_profile
from smart_scraper.estrategia import classify_scenario
from smart_scraper.extractor import AccessRestrictionError, scrape

URL = "https://sitio.example/pagina/"

# Respuesta con la forma de la API de Redalyc: textos con <B>, listas y objetos anidados.
REDALYC = {
    "resultados": [
        {
            "autores": "Ana Pérez, Luis Gómez",
            "nomRevista": "Revista de <B>IA</B> Aplicada",
            "anioArticulo": 2026 - n,
            "cveArticulo": 800 + n,
            "cveRevista": "8143",
            "palabras": ["Inteligencia artificial", "<b>educación</b>"],
            "institucion": {"nombre": "Universidad X", "pais": {"clave": 39}},
            "referencias": [{"id": 1}, {"id": 2}],
            "titulo": "{{t.redalyc.titulo}}" if n == 0 else f"Artículo <i>{n}</i>",
        }
        for n in range(5)
    ],
    "totalResultados": 123,
    "filtros": {"anios": [{"anio": 2026}, {"anio": 2025}]},
}


# ------------------------------------------------------------------ tablas
def test_tabla_con_th_caption_y_nombres_unicos():
    html = """
    <table><caption>Población 2020</caption>
      <tr><th>País</th><th>Año</th><th>Año</th><th></th></tr>
      <tr><td>México</td><td>2020</td><td>x</td><td>a</td></tr>
      <tr><td>Chile</td><td>2020</td><td>y</td><td></td></tr>
    </table>"""
    [tabla] = fuentes.tabla_html(html, URL)
    assert tabla.tipo == "tabla_html"
    assert tabla.nombre == "tabla_1_poblacion_2020"
    assert tabla.columnas == ["pais", "ano", "ano_2", "columna_4"]
    assert tabla.registros[1] == {"pais": "Chile", "ano": "2020", "ano_2": "y", "columna_4": None}
    assert tabla.origen_campos["pais"].startswith("tabla 1")


def test_tabla_sin_th_usa_primera_fila_o_columnas_genericas():
    con_encabezado = "<table><tr><td>Nombre</td><td>Ciudad</td></tr><tr><td>Ana</td><td>Lima</td></tr></table>"
    assert fuentes.tabla_html(con_encabezado)[0].columnas == ["nombre", "ciudad"]
    numerica = "<table><tr><td>1</td><td>2</td></tr><tr><td>3</td><td>4</td></tr></table>"
    [tabla] = fuentes.tabla_html(numerica)
    assert tabla.columnas == ["columna_1", "columna_2"] and len(tabla.registros) == 2


def test_tablas_pequenas_se_ignoran_y_las_de_maquetacion_no_se_duplican():
    html = (
        "<table><tr><th>A</th></tr></table>"  # una sola fila
        "<table><tr><td><table><tr><td>x</td></tr><tr><td>y</td></tr></table></td></tr></table>"  # maquetación
        "<table><tr><th>Sku</th></tr><tr><td>1</td></tr></table>"
        "<table><tr><th>Otro</th></tr><tr><td>2</td></tr></table>"
    )
    tablas = fuentes.tabla_html(html)
    # la tabla de maquetación (con otra dentro) no cuenta; la tabla interna sí es un dato
    assert [t.nombre for t in tablas] == ["tabla_1_x", "tabla_2_sku", "tabla_3_otro"]


def test_limite_de_registros_por_conjunto():
    filas = "".join(f"<tr><td>{n}</td></tr>" for n in range(30))
    [tabla] = fuentes.tabla_html(f"<table><tr><th>N</th></tr>{filas}</table>", max_records=7)
    assert len(tabla.registros) == 7


# ------------------------------------------------------------- JSON embebido
def test_json_ld_un_conjunto_por_tipo_con_graph():
    datos = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "Product", "name": "Taza", "offers": {"@type": "Offer", "price": "9.5", "priceCurrency": "EUR"}},
            {"@type": "Product", "name": "Plato", "offers": {"price": "12"}},
            {"@type": "Organization", "name": "Tienda", "sameAs": ["https://a.example", "https://b.example"]},
        ],
    }
    html = f'<script type="application/ld+json">{json.dumps(datos)}</script>'
    conjuntos = {c.nombre: c for c in fuentes.json_embebido(html, URL)}
    assert set(conjuntos) == {"jsonld_product", "jsonld_organization"}
    productos = conjuntos["jsonld_product"]
    assert productos.tipo == "json_embebido" and len(productos.registros) == 2
    assert productos.registros[0]["offers_price"] == "9.5"
    assert productos.registros[0]["offers_type"] == "Offer"
    assert conjuntos["jsonld_organization"].registros[0]["same_as"] == "https://a.example; https://b.example"


def test_json_ld_itemlist_genera_conjunto_de_elementos():
    datos = {"@type": "ItemList", "itemListElement": [
        {"@type": "ListItem", "position": n, "name": f"Cosa {n}", "url": f"/c/{n}"} for n in range(1, 4)
    ]}
    html = f'<script type="application/ld+json">{json.dumps(datos)}</script>'
    nombres = {c.nombre: c for c in fuentes.json_embebido(html, URL)}
    elementos = nombres["jsonld_item_list_elementos"]
    assert [r["name"] for r in elementos.registros] == ["Cosa 1", "Cosa 2", "Cosa 3"]


def test_next_data_y_estado_inicial():
    next_data = {"props": {"pageProps": {"productos": [{"id": n, "nombre": f"P{n}"} for n in range(4)]}}}
    estado = {"usuarios": [{"id": 1, "alias": "a"}, {"id": 2, "alias": "b"}]}
    html = (
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'
        f"<script>window.__INITIAL_STATE__ = {json.dumps(estado)};</script>"
        "<script>window.__NUXT__ = (function(a){return a})(1)</script>"  # no es JSON: se ignora
    )
    conjuntos = {c.nombre: c for c in fuentes.json_embebido(html, URL)}
    assert len(conjuntos["next_data"].registros) == 4
    assert conjuntos["next_data"].selector_registros == "props.pageProps.productos[]"
    assert [r["alias"] for r in conjuntos["estado_inicial"].registros] == ["a", "b"]
    assert "nuxt" not in conjuntos


def test_json_embebido_roto_se_ignora():
    assert fuentes.json_embebido('<script type="application/ld+json">{no es json</script>', URL) == []


# ---------------------------------------------------------------- metadatos
def test_metadatos():
    html = """<html lang="es"><head><title>Mi página</title>
    <meta name="description" content="Una descripción &amp; más">
    <meta name="author" content="Ana"><meta name="keywords" content="a, b">
    <link rel="canonical" href="/canon"><link rel="icon" href="/f.ico">
    <meta property="og:title" content="OG título"><meta property="og:image" content="/img.png">
    <meta name="twitter:card" content="summary">
    <meta property="article:published_time" content="2026-01-02"></head><body></body></html>"""
    [meta] = fuentes.metadatos(html, URL)
    fila = meta.registros[0]
    assert fila["titulo"] == "Mi página" and fila["idioma"] == "es"
    assert fila["descripcion"] == "Una descripción & más"
    assert fila["canonical"] == "https://sitio.example/canon"
    assert fila["og_title"] == "OG título" and fila["twitter_card"] == "summary"
    assert fila["fecha_publicacion"] == "2026-01-02" and fila["autor"] == "Ana"
    assert meta.origen_campos["descripcion"] == "meta[name=description]"


def test_metadatos_ignora_plantillas_sin_renderizar():
    assert fuentes.metadatos("<title>{{t.titulo}}</title>", URL) == []


# ----------------------------------------------- enlaces, imágenes y documentos
HTML_ENLACES = """
<body><header><nav><a href="/inicio">Inicio</a></nav></header>
<main><h1>Portada</h1><h2>Sección</h2>
<p>Un párrafo largo del contenido principal que supera el mínimo de caracteres.</p>
<p>Corto</p>
<a href="/articulo/1">Artículo uno</a><a href="/articulo/1">Artículo uno</a>
<a href="https://otro.example/x">Externo</a>
<a href="mailto:a@b.example">Correo</a><a href="tel:123">Tel</a><a href="#top">Arriba</a>
<a href="javascript:void(0)">JS</a>
<a href="/docs/informe.PDF">Informe</a><a href="/docs/datos.csv?v=2">Datos</a><a href="/docs/pagina.html">Página</a>
<img src="/a.png" alt="Logo" width="100" height="50"><img src="data:image/gif;base64,AAAA"><img data-src="/b.jpg">
</main><footer><p>Pie de página con un texto bastante largo que no debe contarse como contenido.</p></footer></body>"""


def test_enlaces_clasifican_tipo_y_navegacion():
    [conj] = fuentes.enlaces(HTML_ENLACES, URL)
    por_url = {r["url"]: r for r in conj.registros}
    assert "https://sitio.example/inicio" in por_url and por_url["https://sitio.example/inicio"]["en_navegacion"]
    assert por_url["https://sitio.example/articulo/1"]["tipo"] == "interno"
    assert not por_url["https://sitio.example/articulo/1"]["en_navegacion"]
    assert por_url["https://otro.example/x"]["tipo"] == "externo"
    assert len([r for r in conj.registros if r["url"].endswith("/articulo/1")]) == 1
    # sin correos, teléfonos, anclas ni javascript:
    assert not any(r["url"].startswith(("mailto", "tel", "javascript")) or "#" in r["url"] for r in conj.registros)


def test_documentos_imagenes_encabezados_y_texto():
    [docs] = fuentes.documentos(HTML_ENLACES, URL)
    assert [(r["extension"], r["texto"]) for r in docs.registros] == [("pdf", "Informe"), ("csv", "Datos")]
    [imgs] = fuentes.imagenes(HTML_ENLACES, URL)
    assert [r["src"] for r in imgs.registros] == ["https://sitio.example/a.png", "https://sitio.example/b.jpg"]
    assert imgs.registros[0] == {"src": "https://sitio.example/a.png", "alt": "Logo", "ancho": 100, "alto": 50}
    [enc] = fuentes.encabezados(HTML_ENLACES, URL)
    assert [(r["nivel"], r["texto"]) for r in enc.registros] == [(1, "Portada"), (2, "Sección")]
    [txt] = fuentes.texto(HTML_ENLACES, URL)
    assert len(txt.registros) == 1 and txt.registros[0]["texto"].startswith("Un párrafo largo")


def test_extraer_todo_devuelve_solo_conjuntos_con_datos():
    nombres = {c.nombre for c in fuentes.extraer_todo(HTML_ENLACES, URL)}
    assert {"enlaces", "imagenes", "documentos", "encabezados", "texto"} <= nombres
    assert "metadatos" not in nombres and not any(n.startswith("tabla") for n in nombres)


# ------------------------------------------------------------ JSON genérico
def test_json_a_registros_con_forma_de_redalyc():
    registros, origen, ruta = fuentes.json_a_registros(REDALYC)
    assert ruta == "resultados[]" and len(registros) == 5
    primero = registros[0]
    assert primero["nom_revista"] == "Revista de IA Aplicada"  # sin <B>
    assert primero["anio_articulo"] == 2026 and primero["autores"] == "Ana Pérez, Luis Gómez"
    assert primero["palabras"] == "Inteligencia artificial; educación"  # lista de escalares
    assert primero["institucion_nombre"] == "Universidad X"
    assert primero["institucion_pais_clave"] == 39
    assert json.loads(primero["referencias"]) == [{"id": 1}, {"id": 2}]  # lista de objetos -> JSON
    assert primero["titulo"] is None  # plantilla {{...}} descartada
    assert registros[1]["titulo"] == "Artículo 1"
    assert origen["nom_revista"] == "resultados[].nomRevista"
    assert origen["institucion_pais_clave"] == "resultados[].institucion.pais.clave"


def test_json_a_registros_raiz_lista_y_objeto_unico():
    registros, origen, ruta = fuentes.json_a_registros([{"a": 1}, {"a": 2, "b": {"c": "<p>x</p>"}}])
    assert ruta == "[]" and registros[1] == {"a": 2, "b_c": "x"} and origen["b_c"] == "[].b.c"
    registros, _, ruta = fuentes.json_a_registros({"nombre": "solo", "n": 1})
    assert registros == [{"nombre": "solo", "n": 1}] and ruta == ""
    assert fuentes.json_a_registros({"vacio": []})[0] == [{"vacio": None}]


def test_conjunto_desde_json_exige_minimo_de_registros():
    assert fuentes.conjunto_desde_json({"x": [{"a": 1, "b": 2}]}, URL, "api_x") is None
    conjunto = fuentes.conjunto_desde_json(REDALYC, URL, "api_x", max_records=3)
    assert len(conjunto.registros) == 3 and conjunto.selector_registros == "resultados[]"


def test_nombre_api_usa_el_ultimo_segmento_significativo():
    assert fuentes.nombre_api("https://www.redalyc.org/service/r2020/getArticles/IA/1/10/1/default/") == "api_getarticles"
    assert fuentes.nombre_api("https://x.example/api/v2/productos-destacados.json") == "api_productosdestacados"
    assert fuentes.nombre_api("https://x.example/") == "api_datos"


# ------------------------------------------------------ captura de red (Chrome)
def _entrada(metodo: str, **params) -> dict:
    return {"message": json.dumps({"message": {"method": metodo, "params": params}}), "level": "INFO"}


def _respuesta(rid: str, url: str, tipo: str = "XHR", mime: str = "application/json", status: int = 200) -> dict:
    return _entrada(
        "Network.responseReceived", requestId=rid, type=tipo,
        response={"url": url, "mimeType": mime, "status": status},
    )


def test_candidatas_del_log_de_performance():
    entradas = [
        _respuesta("1", "https://api.sitio.example/getArticles/IA"),
        _respuesta("2", "https://www.google-analytics.com/collect"),
        _respuesta("3", "https://sitio.example/app.js", tipo="Script", mime="application/javascript"),
        _respuesta("4", "https://sitio.example/data", tipo="Fetch", mime="text/plain"),
        _respuesta("5", "https://sitio.example/error", status=500),
        _respuesta("6", "https://api.sitio.example/getArticles/IA"),  # URL repetida
        _entrada("Network.requestWillBeSent", requestId="7"),
        {"message": "no es json"},
    ]
    candidatas = fuentes.candidatas_log_performance(entradas)
    assert [(c["request_id"], c["url"]) for c in candidatas] == [
        ("1", "https://api.sitio.example/getArticles/IA"), ("4", "https://sitio.example/data"),
    ]
    muchas = [_respuesta(str(n), f"https://sitio.example/api/{n}") for n in range(100)]
    assert len(fuentes.candidatas_log_performance(muchas)) == fuentes.MAX_RESPUESTAS_JSON


def test_sesion_selenium_captura_json_del_log():
    class DriverFalso:
        def __init__(self):
            self.leido = False

        def get_log(self, nombre):
            assert nombre == "performance"
            if self.leido:
                return []
            self.leido = True
            return [_respuesta("a", "https://x.example/api/lista"), _respuesta("b", "https://x.example/api/roto"),
                    _respuesta("c", "https://x.example/api/html", mime="application/json")]

        def execute_cdp_cmd(self, comando, params):
            assert comando == "Network.getResponseBody"
            if params["requestId"] == "b":
                raise RuntimeError("No resource with given identifier found")
            if params["requestId"] == "c":
                return {"body": "<html>no es json</html>", "base64Encoded": False}
            return {"body": json.dumps(REDALYC), "base64Encoded": False}

    sesion = extractor._SeleniumSession.__new__(extractor._SeleniumSession)
    sesion.driver = DriverFalso()
    sesion._entradas_log = []
    assert [url for url, _ in sesion._recolectar_json()] == ["https://x.example/api/lista"]
    # sin registro de red (no Chrome): no falla
    sesion.driver = object()
    assert sesion._recolectar_json() == []


def test_capturas_se_convierten_en_conjuntos_api_json():
    capturas = [
        ("https://www.redalyc.org/service/r2020/getArticles/IA/1/10/1/default/", REDALYC),
        ("https://x.example/api/config", {"debug": True}),  # un solo objeto: no es un conjunto
        ("https://www.googletagmanager.com/gtm.json", REDALYC),  # analítica
    ]
    [conjunto] = fuentes.conjuntos_desde_capturas(capturas)
    assert conjunto.nombre == "api_getarticles" and conjunto.tipo == "api_json"
    assert "getArticles" in conjunto.descripcion and conjunto.url_origen.endswith("/default/")


# ------------------------------------------------------- JavaScript y principal
ANGULAR = """<html ng-app="redalyc"><head><script src="a.js"></script><script src="b.js"></script>
<script src="c.js"></script></head><body><div id="redalyc-generall"><h1>{{t.redalyc.redalyc}}</h1>
<span>{{t.busqueda}}</span></div></body></html>"""


def test_indicios_de_pagina_generada_con_javascript():
    razones = " ".join(fuentes.indicios_js(ANGULAR))
    assert "{{ }}" in razones and "AngularJS" in razones
    assert fuentes.indicios_js('<body><div id="root"></div><script src="/bundle.js"></script></body>')
    assert fuentes.indicios_js("<body><app-root></app-root></body>")
    assert fuentes.indicios_js(
        "<body><p>poco</p><script>1</script><script>2</script></body>", sin_estructura=True
    )
    estatica = "<body><h1>Hola</h1>" + "<p>texto largo de verdad. </p>" * 50 + "</body>"
    assert fuentes.indicios_js(estatica) == [] and fuentes.indicios_js(estatica, sin_estructura=True) == []


def _conjunto(nombre: str, tipo: str, filas: int, columnas: int) -> ConjuntoDatos:
    return ConjuntoDatos(nombre, tipo, "x", [{f"c{j}": j for j in range(columnas)} for _ in range(filas)])


def test_principal_prefiere_api_y_luego_registros_json_tabla_texto():
    api = _conjunto("api_a", "api_json", 10, 20)
    registros = _conjunto("registros", "registros_html", 100, 5)
    embebido = _conjunto("next_data", "json_embebido", 50, 5)
    tabla = _conjunto("tabla_1", "tabla_html", 200, 5)
    texto = _conjunto("texto", "texto", 500, 2)
    assert fuentes.seleccionar_principal([texto, tabla, embebido, registros, api]) is api
    assert [c.principal for c in [texto, tabla, embebido, registros, api]] == [False, False, False, False, True]
    assert fuentes.seleccionar_principal([texto, tabla, embebido, registros]) is registros
    assert fuentes.seleccionar_principal([texto, tabla, embebido]) is embebido
    assert fuentes.seleccionar_principal([texto, tabla]) is tabla
    assert fuentes.seleccionar_principal([texto]) is texto
    # una API diminuta no desplaza a unos registros reales
    pequena = _conjunto("api_b", "api_json", 2, 2)
    assert fuentes.seleccionar_principal([pequena, registros]) is registros
    # los selectores del usuario mandan
    assert fuentes.seleccionar_principal([api, registros], preferido="registros") is registros
    assert fuentes.seleccionar_principal([ConjuntoDatos("v", "texto", "x")]) is None


def test_fusionar_concatena_conjuntos_del_mismo_nombre_y_limita():
    uno = [_conjunto("registros", "registros_html", 4, 2), _conjunto("enlaces", "enlaces", 2, 2)]
    dos = [_conjunto("registros", "registros_html", 4, 2)]
    fusion = {c.nombre: c for c in fuentes.fusionar([uno, dos], limite=6)}
    assert len(fusion["registros"].registros) == 6 and len(fusion["enlaces"].registros) == 2
    assert len(uno[0].registros) == 4  # no modifica la entrada


# --------------------------------------------- servidor local para el motor
class _Handler(BaseHTTPRequestHandler):
    PAGINAS = {
        "/spa": (200, "text/html", ANGULAR.encode()),
        "/robots.txt": (200, "text/plain", b"User-agent: *\nDisallow: /privado\n"),
        "/privado": (200, "text/html", b"<html><title>Privado</title><table><tr><th>A</th></tr><tr><td>1</td></tr></table></html>"),
        "/completa": (
            200, "text/html",
            (
                "<html lang='es'><head><title>Tienda</title></head><body><main>"
                "<table><tr><th>Código</th><th>Stock</th></tr><tr><td>A</td><td>1</td></tr><tr><td>B</td><td>2</td></tr></table>"
                + "".join(f'<div class="prod"><h2 class="nombre">Cosa {n}</h2><span class="precio">${n}.00</span></div>' for n in range(1, 5))
                + '<a href="/f/manual.pdf">Manual</a></main></body></html>'
            ).encode(),
        ),
    }

    def do_GET(self):
        status, tipo, cuerpo = self.PAGINAS.get(self.path.split("?")[0], (404, "text/plain", b"no"))
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, *_):
        return


@pytest.fixture(scope="module")
def local():
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    yield f"http://127.0.0.1:{servidor.server_port}"
    servidor.shutdown()
    hilo.join(timeout=3)
    servidor.server_close()


def test_robots_txt_bloquea_rutas_prohibidas(local):
    inspector.limpiar_cache_robots()
    permitido, mensaje = inspector.verificar_robots(f"{local}/privado/x", 5)
    assert not permitido and "robots.txt" in mensaje
    assert inspector.verificar_robots(f"{local}/completa", 5) == (True, "")
    pagina = inspector.inspect_url(f"{local}/privado")
    assert pagina.report.blocked and pagina.report.robots_bloqueado
    assert any("robots.txt" in w for w in pagina.report.warnings)
    escenario = classify_scenario(pagina.report)
    assert escenario.blocked and escenario.strategy == "detener" and "robots" in escenario.label.lower()
    with pytest.raises(AccessRestrictionError, match="robots.txt"):
        scrape(ScrapeConfig(url=f"{local}/privado", method=AcquisitionMethod.REQUESTS))
    # se puede desactivar (pruebas)
    libre = inspector.inspect_url(f"{local}/privado", verificar_robots_txt=False)
    assert not libre.report.blocked


def test_robots_txt_inalcanzable_se_permite_con_aviso(monkeypatch):
    import requests

    def falla(*_a, **_k):
        raise requests.ConnectionError("sin red")

    inspector.limpiar_cache_robots()
    monkeypatch.setattr(inspector.requests, "get", falla)
    permitido, mensaje = inspector.verificar_robots("https://sitio-sin-red.example/x", 1)
    assert permitido and "robots.txt" in mensaje
    inspector.limpiar_cache_robots()


def test_scrape_con_campos_del_usuario_deja_registros_como_principal(local):
    config = ScrapeConfig(
        url=f"{local}/completa", method=AcquisitionMethod.REQUESTS, item_selector="div.prod",
        fields=[FieldRule("nombre", "h2.nombre"), FieldRule("precio", "span.precio")],
    )
    resultado = scrape(config)
    nombres = {c.nombre: c for c in resultado.conjuntos}
    assert nombres["registros"].principal and nombres["registros"].tipo == "registros_html"
    assert sum(c.principal for c in resultado.conjuntos) == 1
    assert resultado.records == nombres["registros"].registros and len(resultado.records) == 4
    assert nombres["registros"].origen_campos == {"nombre": "h2.nombre", "precio": "span.precio"}
    assert nombres["registros"].selector_registros == "div.prod"
    assert nombres["tabla_1_codigo"].registros[1] == {"codigo": "B", "stock": "2"}
    assert {"metadatos", "documentos", "enlaces", "encabezados"} <= set(nombres)
    assert resultado.estructura is None


def test_scrape_auto_sin_campos_detecta_registros_y_se_queda_con_requests(local, monkeypatch):
    monkeypatch.setattr(extractor, "_abrir_sesion", lambda *a, **k: pytest.fail("no debía abrir un navegador"))
    resultado = scrape(ScrapeConfig(url=f"{local}/completa"))  # método por defecto: auto
    assert ScrapeConfig(url="https://a.example").method == AcquisitionMethod.AUTO
    assert resultado.methods_used == ["requests"] and resultado.avisos == []
    assert resultado.estructura is not None and resultado.principal.nombre == "registros"
    assert len(resultado.records) == 4 and resultado.records[0]["precio"] == "$1.00"


def test_scrape_api_sin_campos_aplana_el_json(site):
    resultado = scrape(ScrapeConfig(
        url=f"{site}/api/products", method=AcquisitionMethod.API, authorized_api=True,
    ))
    [conjunto] = resultado.conjuntos
    assert conjunto.tipo == "api_json" and conjunto.principal and conjunto.nombre == "api_products"
    assert conjunto.registros == [{"id": 1, "name": "Alpha"}, {"id": 2, "name": "Beta"}]
    assert conjunto.selector_registros == "items[]" and conjunto.origen_campos["name"] == "items[].name"


class _SesionFalsa:
    """Sustituye al navegador: devuelve el HTML de Angular y la respuesta JSON que 'capturó'."""

    def __init__(self, config, intervencion):
        self.capturas = [("https://www.redalyc.org/service/r2020/getArticles/IA/1/10/1/default/", REDALYC)]

    def adquirir(self, url):
        return ANGULAR.replace("{{t.redalyc.redalyc}}", "Redalyc")

    def html_seguro(self):
        return ""

    def cerrar(self):
        pass


def test_auto_cambia_a_navegador_con_spa_y_elige_la_api_como_principal(local, monkeypatch):
    monkeypatch.setattr(extractor, "navegador_disponible", lambda: AcquisitionMethod.SELENIUM)
    monkeypatch.setattr(extractor, "_abrir_sesion", _SesionFalsa)
    resultado = scrape(ScrapeConfig(url=f"{local}/spa", method=AcquisitionMethod.AUTO))
    assert resultado.methods_used == ["selenium"]
    assert any("Se cambió automáticamente a selenium" in a and "JavaScript" in a for a in resultado.avisos)
    assert resultado.principal.nombre == "api_getarticles" and len(resultado.records) == 5
    assert resultado.records[0]["nom_revista"] == "Revista de IA Aplicada"
    assert resultado.endpoints == ["https://www.redalyc.org/service/r2020/getArticles/IA/1/10/1/default/"]
    assert any("Endpoint JSON" in a for a in resultado.avisos)


def test_auto_sin_navegador_instalado_avisa_y_sigue_con_requests(local, monkeypatch):
    monkeypatch.setattr(extractor, "navegador_disponible", lambda: None)
    resultado = scrape(ScrapeConfig(url=f"{local}/spa"))
    assert resultado.methods_used == ["requests"]
    assert any("no hay Selenium ni Playwright" in a for a in resultado.avisos)


def test_auto_si_el_navegador_no_arranca_vuelve_a_requests(local, monkeypatch):
    def falla(*_a, **_k):
        raise RuntimeError("chrome no encontrado")

    monkeypatch.setattr(extractor, "navegador_disponible", lambda: AcquisitionMethod.SELENIUM)
    monkeypatch.setattr(extractor, "_abrir_sesion", falla)
    resultado = scrape(ScrapeConfig(url=f"{local}/spa"))
    assert resultado.methods_used == ["requests"]
    assert any("No se pudo abrir el navegador" in a for a in resultado.avisos)


def test_el_metodo_auto_se_valida_y_se_guarda_en_el_perfil(tmp_path):
    config = ScrapeConfig(url="https://a.example/x", load_more_selector="button.mas", load_more_clicks=2)
    config.validate()  # auto admite «cargar más» (cambia a un navegador)
    ruta = save_profile(config, tmp_path)
    assert json.loads(ruta.read_text(encoding="utf-8"))["method"] == "auto"
    assert load_profile(tmp_path, config.url).method == AcquisitionMethod.AUTO
    with pytest.raises(ValueError):
        ScrapeConfig(url="https://a.example/x", method=AcquisitionMethod.REQUESTS,
                     load_more_selector="button.mas", load_more_clicks=2).validate()


def test_reparar_mojibake_de_json_sin_charset():
    """Un JSON servido como text/plain sin charset llega decodificado como Latin-1."""
    from smart_scraper.fuentes import parsear_json_texto, reparar_texto

    original = "economía, Jurídicas, Diá-logos, ¿frontera? “IA” Español"
    roto = original.encode("utf-8").decode("latin-1")
    assert reparar_texto(roto) == original
    assert reparar_texto("formación correcta") == "formación correcta"
    assert parsear_json_texto('{"resultados": [{"titulo": "' + roto.replace('"', "") + '"}]}') == {
        "resultados": [{"titulo": original.replace('"', "")}]
    }


def test_apis_de_consentimiento_y_configuracion_no_son_principales():
    from smart_scraper.conjuntos import ConjuntoDatos
    from smart_scraper.fuentes import es_url_de_ruido, seleccionar_principal

    assert es_url_de_ruido("https://cdn.cookielaw.org/consent/abc/en.json")
    assert es_url_de_ruido("https://siteintercept.qualtrics.com/WRSiteInterceptEngine/Targeting.php")
    i18n = ConjuntoDatos("api_i18n", "api_json", "", [{"a": 1, "b": 2, "c": 3}] * 300,
                         url_origen="https://www.example.org/ext/en/siteconfig/i18n.json")
    tarjetas = ConjuntoDatos("registros", "registros_html", "", [{"titulo": "x", "texto": "y"}] * 8)
    assert seleccionar_principal([i18n, tarjetas]) is tarjetas


def test_bloques_de_configuracion_ocultos_no_se_eligen_como_datos():
    from smart_scraper.autoselect import detectar_estructura

    seccion = (
        "<div><div class='section-metadata'><div><div>sec-spacing</div><div>section-none</div></div>"
        "<div><div>style</div><div>bg-primary-blue</div></div></div>"
        "<h2>Programa {n}</h2><p>Descripción real del programa número {n} con suficiente texto.</p></div>"
    )
    html = "<main>" + "".join(seccion.format(n=n) for n in range(1, 6)) + "</main>"
    estructura = detectar_estructura(html)
    assert estructura is not None
    assert not any("metadata" in regla.name or "metadata" in regla.selector for regla in estructura.fields)
