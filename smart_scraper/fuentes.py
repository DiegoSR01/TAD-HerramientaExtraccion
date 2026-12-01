"""Fuentes de datos de una página: tablas, JSON embebido, metadatos, enlaces y más.

Rol en la arquitectura: apoyo del motor de extracción. Dado el HTML de una
página (estática o ya renderizada por un navegador) y su URL, genera varios
``ConjuntoDatos`` (ver ``conjuntos``) en lugar de una sola tabla anónima:

* ``tabla_html``    cada ``<table>`` con al menos dos filas;
* ``json_embebido`` JSON-LD, ``__NEXT_DATA__``, ``window.__INITIAL_STATE__``...;
* ``metadatos``     título, descripción, Open Graph, idioma, canonical...;
* ``enlaces``, ``imagenes``, ``documentos``, ``encabezados`` y ``texto``.

También contiene el aplanador genérico de JSON (``json_a_registros``), que usan
tanto el JSON embebido como las respuestas XHR/Fetch capturadas del navegador
(``conjuntos_desde_capturas``) y el método API sin campos, además de la
detección de páginas generadas con JavaScript (``indicios_js``) y la elección
del conjunto principal (``seleccionar_principal``).

Son funciones puras: no hacen solicitudes de red ni escriben archivos.
"""

from __future__ import annotations

import html as html_lib
import json
import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from .autoselect import _en_navegacion as en_zona_navegacion
from .conjuntos import ConjuntoDatos

MAX_CELDA = 10_000  # caracteres por valor (Excel admite 32 767 por celda)
MAX_PROFUNDIDAD_JSON = 3  # niveles de objetos anidados que se aplanan
MAX_RESPUESTAS_JSON = 30  # respuestas XHR/Fetch que se examinan por página
MAX_BYTES_JSON = 2_000_000  # tamaño máximo de cada respuesta JSON capturada
MIN_LARGO_PARRAFO = 40

_TAG_RE = re.compile(r"</?\s*([A-Za-z][A-Za-z0-9]*)[^>]*>|<!--.*?-->", re.DOTALL)
_ETIQUETAS_EN_LINEA = {"b", "i", "em", "strong", "span", "a", "sup", "sub", "u", "mark", "small", "font", "s"}
_PLANTILLA_RE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|<%.*?%>", re.DOTALL)
_EXTENSIONES_DOC = (
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".ppt", ".pptx", ".zip", ".epub", ".xml",
)
# Servicios de analítica, publicidad y seguimiento: sus respuestas no son datos de la página.
_HOSTS_RUIDO = (
    "google-analytics", "googletagmanager", "doubleclick", "googlesyndication", "googleadservices",
    "facebook.", "facebook.net", "fbcdn", "hotjar", "clarity.ms", "sentry", "segment.", "mixpanel",
    "newrelic", "nr-data", "optimizely", "amplitude", "adobedtm", "omtrdc", "taboola", "outbrain",
    "criteo", "scorecardresearch", "cloudflareinsights", "intercom", "hubspot", "hs-analytics",
    "tiktok", "linkedin.com/px", "px.ads", "bat.bing", "stats.g", "gstatic", "fonts.googleapis",
    "datadoghq", "bugsnag", "fullstory", "crazyegg", "quantserve", "onesignal", "pusher", "twitter.com/i/",
    "analytics.", "matomo", "piwik", "gravatar",
    # consentimiento de cookies y encuestas emergentes (no son datos de la página)
    "cookielaw", "onetrust", "cookiebot", "didomi", "consensu", "trustarc", "usercentrics", "osano",
    "iubenda", "termly", "cookieyes", "qualtrics", "siteintercept", "privacy-mgmt", "sourcepoint",
)
# Endpoints de configuración de la página (traducciones, textos fijos, idioma): se guardan,
# pero nunca son el conjunto principal.
_RUTAS_CONFIGURACION = re.compile(
    r"i18n|translation|locale|placeholder|siteconfig|config|settings|langtoggler|language|"
    r"consent|targeting|feature-?flags?|manifest|navigation|menu|header|footer|"
    r"banner|countdown|popup|modal|alert|notification|cookie|toggler",
    re.IGNORECASE,
)
_RUTAS_RUIDO = ("/analytics", "/telemetry", "/beacon", "/collect", "/track", "/pixel", "/gtm", "/log-event")
_SEGMENTOS_GENERICOS = {
    "default", "index", "json", "api", "service", "services", "rest", "data", "list", "search",
    "get", "v1", "v2", "v3", "public", "ajax", "query", "all",
}


# ------------------------------------------------------------------ nombres
def slug_columna(texto: str, respaldo: str = "columna", largo: int = 40) -> str:
    """Nombre de columna legible: minúsculas, sin acentos, con guiones bajos.

    Las claves camelCase se separan (``nomRevista`` -> ``nom_revista``).
    """
    texto = str(texto)
    texto = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", texto)
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    texto = re.sub(r"[^A-Za-z0-9]+", "_", texto).strip("_").lower()
    if not texto:
        return respaldo
    if texto[0].isdigit():
        texto = f"c_{texto}"
    return texto[:largo].strip("_") or respaldo


def nombres_unicos(nombres: Iterable[str]) -> list[str]:
    """Hace únicos los nombres añadiendo ``_2``, ``_3``... a los repetidos."""
    usados: dict[str, int] = {}
    salida: list[str] = []
    for nombre in nombres:
        usados[nombre] = usados.get(nombre, 0) + 1
        salida.append(nombre if usados[nombre] == 1 else f"{nombre}_{usados[nombre]}")
    return salida


def es_plantilla(valor: object) -> bool:
    """``True`` si el texto es una plantilla sin renderizar (``{{ t.titulo }}``, ``{% x %}``)."""
    return isinstance(valor, str) and bool(_PLANTILLA_RE.search(valor))


def limpiar_html(valor: str) -> str:
    """Quita etiquetas HTML de un texto (``<B>IA</B>`` -> ``IA``) y normaliza espacios."""
    if "<" in valor and ">" in valor:
        valor = _TAG_RE.sub(lambda m: "" if (m.group(1) or "").lower() in _ETIQUETAS_EN_LINEA else " ", valor)
    if "&" in valor:
        valor = html_lib.unescape(valor)
    return re.sub(r"\s+", " ", valor).strip()


def _texto(nodo: Tag) -> str:
    return re.sub(r"\s+", " ", nodo.get_text(" ", strip=True)).strip()


def _sopa(html: "str | bytes | BeautifulSoup") -> BeautifulSoup:
    if isinstance(html, BeautifulSoup):
        return html
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    return BeautifulSoup(html, "html.parser")


def _recortar(valor: str) -> str:
    return valor if len(valor) <= MAX_CELDA else valor[:MAX_CELDA] + "…"


def _conjunto(
    nombre: str, tipo: str, descripcion: str, registros: list[dict[str, Any]], url: str,
    origen: dict[str, str], selector: str = "", limite: int = 250,
) -> ConjuntoDatos | None:
    registros = registros[:limite]
    if not registros:
        return None
    return ConjuntoDatos(
        nombre=nombre, tipo=tipo, descripcion=descripcion, registros=registros,
        origen_campos={k: v for k, v in origen.items() if any(k in r for r in registros)},
        url_origen=url, selector_registros=selector,
    )


# ------------------------------------------------------------- JSON genérico
def _valor_escalar(valor: Any) -> Any:
    if isinstance(valor, str):
        texto = _recortar(limpiar_html(valor))
        return None if es_plantilla(texto) or texto == "" else texto
    if isinstance(valor, float) and not math.isfinite(valor):
        return None
    return valor


def _serializar_lista(valor: list) -> str | None:
    if not valor:
        return None
    if all(not isinstance(x, (dict, list)) for x in valor):
        partes = [limpiar_html(str(x)) if isinstance(x, str) else str(x) for x in valor if x is not None]
        return _recortar("; ".join(p for p in partes if p and not es_plantilla(p))) or None
    return _recortar(json.dumps(valor, ensure_ascii=False, default=str))


def _aplanar(
    valor: Any, prefijo: str, ruta: str, salida: dict[str, Any], origen: dict[str, str], profundidad: int = 0,
) -> None:
    """Aplana un objeto JSON en ``salida`` (columna -> valor escalar) y anota la ruta de cada columna."""
    if isinstance(valor, dict) and profundidad < MAX_PROFUNDIDAD_JSON:
        for clave, hijo in valor.items():
            nombre = slug_columna(clave, "campo")
            columna = f"{prefijo}_{nombre}" if prefijo else nombre
            _aplanar(hijo, columna, f"{ruta}.{clave}", salida, origen, profundidad + 1)
        return
    if isinstance(valor, dict):
        valor = _recortar(json.dumps(valor, ensure_ascii=False, default=str))
    elif isinstance(valor, list):
        valor = _serializar_lista(valor)
    else:
        valor = _valor_escalar(valor)
    columna = prefijo or "valor"
    base, n = columna, 2
    while columna in salida:  # dos claves distintas con el mismo nombre normalizado
        columna, n = f"{base}_{n}", n + 1
    salida[columna] = valor
    origen.setdefault(columna, ruta)


def _listas_de_dicts(valor: Any, ruta: str, profundidad: int, salida: list[tuple[str, list[dict]]]) -> None:
    if profundidad > 6:
        return
    if isinstance(valor, list):
        dicts = [x for x in valor if isinstance(x, dict)]
        if dicts and len(dicts) >= 0.6 * len(valor):
            salida.append((f"{ruta}[]", dicts))
    elif isinstance(valor, dict):
        for clave, hijo in valor.items():
            _listas_de_dicts(hijo, f"{ruta}.{clave}" if ruta else str(clave), profundidad + 1, salida)


def _aplanar_registro(item: dict, ruta: str) -> tuple[dict[str, Any], dict[str, str]]:
    salida: dict[str, Any] = {}
    origen: dict[str, str] = {}
    _aplanar(item, "", ruta, salida, origen)
    return salida, origen


def json_a_registros(
    payload: Any, max_records: int = 250
) -> tuple[list[dict[str, Any]], dict[str, str], str]:
    """Convierte cualquier JSON en registros planos.

    Busca recursivamente la lista de objetos más significativa (más elementos y
    más claves escalares: puntaje ``sqrt(elementos) × claves``), aplana los objetos
    anidados con nombres ``padre_hijo``, une las listas de escalares con "; ",
    serializa las listas de objetos a JSON y quita las etiquetas HTML de los textos.
    Las claves originales (en snake_case) son los nombres de columna.

    Returns:
        ``(registros, origen_campos, ruta)``: ``origen_campos`` mapea cada columna a
        su ruta JSON (``resultados[].autores``) y ``ruta`` es la de la lista elegida
        (``resultados[]``; ``""`` si el propio documento es el único registro).
    """
    candidatas: list[tuple[str, list[dict]]] = []
    _listas_de_dicts(payload, "", 0, candidatas)
    if not candidatas:
        if isinstance(payload, dict):
            fila, origen = _aplanar_registro(payload, "")
            return [fila], origen, ""
        if isinstance(payload, list) and payload:
            fila_ruta = "[]"
            filas = [{"valor": _valor_escalar(x) if not isinstance(x, (dict, list)) else _serializar_lista([x])}
                     for x in payload[:max_records]]
            return filas, {"valor": fila_ruta}, fila_ruta
        return [], {}, ""

    def puntaje(candidata: tuple[str, list[dict]]) -> float:
        claves: set[str] = set()
        for item in candidata[1][:20]:
            claves.update(_aplanar_registro(item, "")[0].keys())
        return math.sqrt(len(candidata[1])) * len(claves)

    ruta, dicts = max(candidatas, key=puntaje)
    registros: list[dict[str, Any]] = []
    origen_total: dict[str, str] = {}
    for item in dicts[:max_records]:
        fila, origen = _aplanar_registro(item, ruta)
        registros.append(fila)
        for columna, camino in origen.items():
            origen_total.setdefault(columna, camino)
    return registros, origen_total, ruta


def conjunto_desde_json(
    payload: Any,
    url: str,
    nombre: str,
    tipo: str = "api_json",
    descripcion: str = "",
    max_records: int = 250,
    minimo_registros: int = 2,
    principal: bool = False,
) -> ConjuntoDatos | None:
    """``ConjuntoDatos`` con el JSON aplanado, o ``None`` si hay menos de ``minimo_registros``."""
    registros, origen, ruta = json_a_registros(payload, max_records)
    if len(registros) < minimo_registros:
        return None
    columnas = {c for r in registros for c in r}
    if len(columnas) < 2 and minimo_registros > 1:
        return None
    return ConjuntoDatos(
        nombre=nombre, tipo=tipo,
        descripcion=descripcion or f"Datos JSON de {url}",
        registros=registros, origen_campos=origen, url_origen=url,
        selector_registros=ruta, principal=principal,
    )


def parsear_json_texto(cuerpo: "str | bytes", maximo: int = MAX_BYTES_JSON) -> Any | None:
    """Interpreta un cuerpo como JSON (acepta el prefijo anti-XSSI ``)]}',``); ``None`` si no lo es."""
    if isinstance(cuerpo, bytes):
        if len(cuerpo) > maximo:
            return None
        cuerpo = cuerpo.decode("utf-8", errors="replace")
    elif len(cuerpo) > maximo:
        return None
    cuerpo = cuerpo.lstrip("﻿ \t\r\n")
    if cuerpo.startswith(")]}'"):
        cuerpo = cuerpo.split("\n", 1)[-1]
    if not cuerpo or cuerpo[0] not in "[{":
        return None
    try:
        return reparar_mojibake(json.loads(cuerpo))
    except ValueError:
        return None


_MARCAS_MOJIBAKE = re.compile("[ÂÃ][-¿]|â€")


def reparar_texto(texto: str) -> str:
    """Corrige UTF-8 leído como Latin-1/Windows-1252 (``economÃ­a`` → ``economía``).

    Pasa cuando un servidor no declara el charset (p. ej. ``Content-Type:
    text/plain``) y el navegador decodifica el cuerpo como Latin-1. Solo se toca
    el texto con marcas típicas de mojibake y que se reinterpreta sin errores.
    """
    if not _MARCAS_MOJIBAKE.search(texto):
        return texto
    for codificacion in ("cp1252", "latin-1"):
        try:
            return texto.encode(codificacion).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return texto


def reparar_mojibake(valor: Any) -> Any:
    """Aplica ``reparar_texto`` a todas las cadenas (y claves) de un JSON ya interpretado."""
    if isinstance(valor, str):
        return reparar_texto(valor)
    if isinstance(valor, list):
        return [reparar_mojibake(v) for v in valor]
    if isinstance(valor, dict):
        return {reparar_texto(k) if isinstance(k, str) else k: reparar_mojibake(v) for k, v in valor.items()}
    return valor


# --------------------------------------------------------- tráfico capturado
def es_url_de_ruido(url: str) -> bool:
    """``True`` para analítica, publicidad y seguimiento (no son datos de la página)."""
    bajo = url.lower()
    if any(token in bajo.split("?", 1)[0] for token in _HOSTS_RUIDO):
        return True
    ruta = urlparse(bajo).path
    return any(token in ruta for token in _RUTAS_RUIDO)


def nombre_api(url: str) -> str:
    """Nombre de conjunto a partir del último segmento significativo de la ruta.

    ``/service/r2020/getArticles/IA/1/10/1/default/`` -> ``api_getarticles``.
    """
    segmentos = [s for s in urlparse(url).path.split("/") if s]
    for segmento in reversed(segmentos):
        bajo = segmento.lower()
        sin_extension = re.sub(r"\.(json|php|aspx?|do|oa|action)$", "", bajo)
        if (
            re.fullmatch(r"v?\d+(\.\d+)*|r?\d{4}", sin_extension)
            or sin_extension in _SEGMENTOS_GENERICOS
            or len(sin_extension) < 3
        ):
            continue
        nombre = slug_columna(sin_extension.replace("-", "_"), "datos", 30).replace("_", "")
        return f"api_{nombre}" if nombre else "api_datos"
    return "api_datos"


def candidatas_log_performance(entradas: Iterable[dict], maximo: int = MAX_RESPUESTAS_JSON) -> list[dict[str, Any]]:
    """Respuestas XHR/Fetch con pinta de JSON dentro del log ``performance`` de Chrome.

    Cada entrada es ``{"message": "<json>"}`` (formato de Selenium). Devuelve
    diccionarios ``{"request_id", "url", "mime", "status", "tipo"}`` en orden de aparición,
    sin duplicados de URL, sin analítica/publicidad y acotado a ``maximo``.
    """
    candidatas: list[dict[str, Any]] = []
    vistas: set[str] = set()
    for entrada in entradas:
        try:
            mensaje = json.loads(entrada["message"])["message"]
        except (KeyError, TypeError, ValueError):
            continue
        if mensaje.get("method") != "Network.responseReceived":
            continue
        params = mensaje.get("params") or {}
        respuesta = params.get("response") or {}
        url = respuesta.get("url") or ""
        tipo = params.get("type") or ""
        mime = (respuesta.get("mimeType") or "").lower()
        estado = int(respuesta.get("status") or 0)
        if not url.startswith(("http://", "https://")) or not 200 <= estado < 300:
            continue
        es_json = "json" in mime
        probable = tipo in {"XHR", "Fetch"} and (
            es_json or mime in {"", "text/plain", "application/octet-stream", "text/html"}
        )
        if not (es_json or probable) or es_url_de_ruido(url):
            continue
        if url in vistas or not params.get("requestId"):
            continue
        vistas.add(url)
        candidatas.append({
            "request_id": params["requestId"], "url": url, "mime": mime, "status": estado, "tipo": tipo,
        })
        if len(candidatas) >= maximo:
            break
    return candidatas


def conjuntos_desde_capturas(
    capturas: Iterable[tuple[str, Any]], max_records: int = 250
) -> list[ConjuntoDatos]:
    """Un conjunto ``api_json`` por cada respuesta JSON capturada con al menos 2 registros."""
    conjuntos: list[ConjuntoDatos] = []
    for url, payload in capturas:
        if es_url_de_ruido(url):
            continue
        conjunto = conjunto_desde_json(
            payload, url, nombre_api(url), "api_json", max_records=max_records,
        )
        if conjunto is None:
            continue
        conjunto.descripcion = (
            f"Respuesta JSON del endpoint {url}, que la página consulta mientras se carga (XHR/Fetch); "
            f"registros tomados de «{conjunto.selector_registros or 'la raíz'}»."
        )
        conjuntos.append(conjunto)
    return conjuntos


# ------------------------------------------------------------------- tablas
_NUMERICO = re.compile(r"^[\s\d.,%$€£+\-–/]*$")


def _filas_de_tabla(tabla: Tag) -> list[tuple[list[str], bool, bool]]:
    """(celdas, todas_son_th, está_en_thead) de cada fila propia de la tabla."""
    filas = []
    for tr in tabla.find_all("tr"):
        if tr.find_parent("table") is not tabla:
            continue
        celdas, textos = [c for c in tr.find_all(["th", "td"]) if c.find_parent("tr") is tr], []
        for celda in celdas:
            textos.append(_texto(celda))
            try:
                extra = int(celda.get("colspan", 1)) - 1
            except ValueError:
                extra = 0
            textos.extend([""] * max(0, min(extra, 20)))
        if not any(textos):
            continue
        filas.append((
            textos,
            bool(celdas) and all(c.name == "th" for c in celdas),
            tr.find_parent("thead") is not None,
        ))
    return filas


def tabla_html(
    html: "str | bytes | BeautifulSoup", url: str = "", max_records: int = 250
) -> list[ConjuntoDatos]:
    """Un conjunto por cada ``<table>`` con al menos dos filas.

    Las columnas salen de los ``<th>`` (o de la primera fila si ninguna celda es
    ``<th>`` y parece de encabezados); si no, ``columna_1``, ``columna_2``...
    Nombre: ``tabla_<n>_<caption o primer encabezado>``.
    """
    soup = _sopa(html)
    conjuntos: list[ConjuntoDatos] = []
    for tabla in soup.find_all("table"):
        if tabla.find("table"):
            continue  # tabla de maquetación que contiene otras tablas
        filas = _filas_de_tabla(tabla)
        if len(filas) < 2:
            continue
        hay_th = tabla.find("th") is not None
        primera, primera_th, primera_thead = filas[0]
        if primera_th or primera_thead:
            cabecera, datos = primera, filas[1:]
        elif not hay_th and all(primera) and not any(_NUMERICO.match(c) for c in primera):
            cabecera, datos = primera, filas[1:]
        else:
            cabecera, datos = None, filas
        if not datos:
            continue
        ancho = max(len(f[0]) for f in filas)
        textos_cabecera = list(cabecera) if cabecera else []
        textos_cabecera += [""] * (ancho - len(textos_cabecera))
        nombres = nombres_unicos(
            slug_columna(t, f"columna_{i + 1}") if t else f"columna_{i + 1}"
            for i, t in enumerate(textos_cabecera)
        )
        registros = []
        for celdas, _th, _thead in datos[:max_records]:
            celdas = celdas + [""] * (ancho - len(celdas))
            registros.append({nombres[i]: (celdas[i] or None) for i in range(ancho)})
        indice = len(conjuntos) + 1
        caption = tabla.find("caption")
        etiqueta = slug_columna(_texto(caption), "", 30) if caption else ""
        if not etiqueta and cabecera and cabecera[0]:
            etiqueta = slug_columna(cabecera[0], "", 30)
        nombre = f"tabla_{indice}_{etiqueta}" if etiqueta else f"tabla_{indice}"
        hermanas = tabla.parent.find_all("table", recursive=False) if tabla.parent else [tabla]
        posicion = next((i for i, t in enumerate(hermanas, 1) if t is tabla), 1)
        selector = f"table#{tabla['id']} tr" if tabla.get("id") else f"table:nth-of-type({posicion}) tr"
        origen = {
            nombres[i]: f"tabla {indice}, columna {i + 1}" + (f" («{textos_cabecera[i]}»)" if textos_cabecera[i] else "")
            for i in range(ancho)
        }
        descripcion = (
            f"Tabla HTML n.º {indice} de la página"
            + (f" («{_texto(caption)}»)" if caption and _texto(caption) else "")
            + f": {len(datos)} filas y {ancho} columnas."
        )
        conjunto = _conjunto(nombre, "tabla_html", descripcion, registros, url, origen, selector, max_records)
        if conjunto:
            conjuntos.append(conjunto)
    return conjuntos


# ------------------------------------------------------------ JSON embebido
_ESTADOS_JS = {
    "__INITIAL_STATE__": "estado_inicial", "__NUXT__": "nuxt",
    "__APOLLO_STATE__": "apollo", "__PRELOADED_STATE__": "estado_precargado",
}
_ASIGNACION_ESTADO = re.compile(
    r"window\.(__INITIAL_STATE__|__NUXT__|__APOLLO_STATE__|__PRELOADED_STATE__)\s*=\s*"
)


def _nodos_jsonld(dato: Any) -> list[dict]:
    if isinstance(dato, list):
        return [n for x in dato for n in _nodos_jsonld(x)]
    if not isinstance(dato, dict):
        return []
    nodos: list[dict] = []
    if "@graph" in dato:
        nodos.extend(_nodos_jsonld(dato["@graph"]))
        resto = {k: v for k, v in dato.items() if k not in {"@graph", "@context"}}
        if resto.get("@type"):
            nodos.append(resto)
    elif dato.get("@type"):
        nodos.append(dato)
    return nodos


def _tipo_jsonld(nodo: dict) -> str:
    tipo = nodo.get("@type")
    if isinstance(tipo, list):
        tipo = next((t for t in tipo if isinstance(t, str)), "")
    return str(tipo or "objeto")


def json_embebido(
    html: "str | bytes | BeautifulSoup", url: str = "", max_records: int = 250
) -> list[ConjuntoDatos]:
    """JSON-LD (un conjunto por ``@type``), ``__NEXT_DATA__`` y estados iniciales de JavaScript."""
    soup = _sopa(html)
    conjuntos: list[ConjuntoDatos] = []
    por_tipo: dict[str, list[dict]] = {}
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            dato = json.loads(script.string or script.get_text() or "")
        except ValueError:
            continue
        for nodo in _nodos_jsonld(dato):
            por_tipo.setdefault(_tipo_jsonld(nodo), []).append(nodo)
    for tipo, nodos in por_tipo.items():
        registros, origen = [], {}
        for nodo in nodos[:max_records]:
            limpio = {k: v for k, v in nodo.items() if k != "@context"}
            fila, org = _aplanar_registro(limpio, f"jsonld[{tipo}]")
            registros.append(fila)
            for k, v in org.items():
                origen.setdefault(k, v)
        conjunto = _conjunto(
            f"jsonld_{slug_columna(tipo, 'objeto', 30)}", "json_embebido",
            f"Datos estructurados JSON-LD de tipo «{tipo}» incrustados en la página ({len(registros)} objeto(s)).",
            registros, url, origen, f'script[type="application/ld+json"] @type={tipo}', max_records,
        )
        if conjunto:
            conjuntos.append(conjunto)
        for nodo in nodos:  # listas de resultados (ItemList, catálogos...)
            elementos = nodo.get("itemListElement")
            if isinstance(elementos, list) and len(elementos) >= 2:
                extra = conjunto_desde_json(
                    elementos, url, f"jsonld_{slug_columna(tipo, 'objeto', 20)}_elementos", "json_embebido",
                    f"Elementos de la lista JSON-LD «{tipo}» (itemListElement).", max_records,
                )
                if extra:
                    conjuntos.append(extra)
                break

    bloques: list[tuple[str, str, str]] = []  # (nombre, texto, descripcion)
    for script in soup.find_all("script", attrs={"id": "__NEXT_DATA__"}):
        bloques.append(("next_data", script.string or script.get_text(), "Estado de Next.js (__NEXT_DATA__)"))
    for numero, script in enumerate(
        soup.find_all("script", attrs={"type": "application/json"}), start=1
    ):
        texto = script.string or script.get_text() or ""
        if script.get("id") != "__NEXT_DATA__" and len(texto) >= 200 and numero <= 5:
            nombre = slug_columna(script.get("id") or f"json_{numero}", "json", 30)
            bloques.append((nombre, texto, f"Bloque JSON incrustado (script#{script.get('id') or numero})"))
    for script in soup.find_all("script"):
        texto = script.string or ""
        for m in _ASIGNACION_ESTADO.finditer(texto):
            try:
                dato, _fin = json.JSONDecoder().raw_decode(texto[m.end():].lstrip())
            except ValueError:
                continue
            bloques.append((_ESTADOS_JS[m.group(1)], json.dumps(dato), f"Estado inicial de JavaScript (window.{m.group(1)})"))
    for nombre, texto, descripcion in bloques:
        try:
            dato = json.loads(texto)
        except ValueError:
            continue
        conjunto = conjunto_desde_json(dato, url, nombre, "json_embebido", f"{descripcion} incrustado en la página.", max_records)
        if conjunto:
            conjuntos.append(conjunto)
    return conjuntos


# --------------------------------------------------------------- metadatos
def metadatos(html: "str | bytes | BeautifulSoup", url: str = "") -> list[ConjuntoDatos]:
    """Un solo registro con título, descripción, idioma, canonical, autor, Open Graph y Twitter."""
    soup = _sopa(html)
    fila: dict[str, Any] = {"url": url or None}
    origen: dict[str, str] = {"url": "URL de la página"}

    def poner(columna: str, valor: object, fuente: str) -> None:
        if not isinstance(valor, str):
            return
        valor = limpiar_html(valor)
        if not valor or es_plantilla(valor) or fila.get(columna) is not None:
            return
        fila[columna] = _recortar(valor)
        origen[columna] = fuente

    def meta(**atributos: str) -> str | None:
        nodo = soup.find("meta", attrs=atributos)
        return nodo.get("content") if nodo else None

    if soup.title:
        poner("titulo", soup.title.get_text(), "title")
    poner("descripcion", meta(name="description"), "meta[name=description]")
    html_tag = soup.find("html")
    if html_tag is not None:
        poner("idioma", html_tag.get("lang") or html_tag.get("xml:lang"), "html[lang]")
    canonical = soup.find("link", rel=lambda v: v and "canonical" in (v if isinstance(v, list) else [v]))
    if canonical and canonical.get("href"):
        poner("canonical", urljoin(url, canonical["href"]), "link[rel=canonical]")
    poner("autor", meta(name="author") or meta(property="article:author"), "meta[name=author]")
    poner("palabras_clave", meta(name="keywords"), "meta[name=keywords]")
    for columna, fuentes in (
        ("fecha_publicacion", [("property", "article:published_time"), ("name", "date"),
                               ("name", "dc.date"), ("itemprop", "datePublished"),
                               ("name", "citation_publication_date")]),
        ("fecha_modificacion", [("property", "article:modified_time"), ("itemprop", "dateModified")]),
    ):
        for atributo, valor in fuentes:
            contenido = meta(**{atributo: valor})
            if contenido:
                poner(columna, contenido, f"meta[{atributo}={valor}]")
                break
    poner("generador", meta(name="generator"), "meta[name=generator]")
    icono = soup.find("link", rel=lambda v: v and "icon" in " ".join(v if isinstance(v, list) else [v]).lower())
    if icono and icono.get("href"):
        poner("icono", urljoin(url, icono["href"]), "link[rel=icon]")
    for nodo in soup.find_all("meta"):
        clave = nodo.get("property") or nodo.get("name") or ""
        if clave.lower().startswith(("og:", "twitter:")) and nodo.get("content"):
            columna = slug_columna(clave.replace(":", "_"), "meta")
            poner(columna, nodo["content"], f"meta[{'property' if nodo.get('property') else 'name'}={clave}]")
    if len([v for v in fila.values() if v is not None]) <= 1:
        return []  # solo la URL: sin metadatos útiles
    return [ConjuntoDatos(
        nombre="metadatos", tipo="metadatos",
        descripcion="Metadatos de la página: título, descripción, idioma, canonical, Open Graph y Twitter.",
        registros=[fila], origen_campos=origen, url_origen=url,
    )]


# ------------------------------------------------- enlaces, imágenes, docs...
def _host(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _enlaces_validos(soup: BeautifulSoup, url: str) -> Iterable[tuple[Tag, str]]:
    for a in soup.find_all("a", href=True):
        href = (a["href"] or "").strip()
        if not href or href.startswith("#") or es_plantilla(href):
            continue
        if re.match(r"^(javascript|mailto|tel|data|sms):", href, re.I):
            continue
        absoluta = urljoin(url, href).split("#", 1)[0]
        if urlparse(absoluta).scheme in {"http", "https"}:
            yield a, absoluta


def _texto_de_enlace(a: Tag) -> str:
    texto = _texto(a)
    if not texto:
        img = a.find("img")
        texto = a.get("aria-label") or a.get("title") or (img.get("alt") if img else "") or ""
    texto = limpiar_html(str(texto))
    return "" if es_plantilla(texto) else texto


def enlaces(html: "str | bytes | BeautifulSoup", url: str = "", max_records: int = 250) -> list[ConjuntoDatos]:
    """Enlaces ``http(s)``: texto, URL absoluta, tipo (interno/externo) y si están en la navegación.

    No se recopilan enlaces ``mailto:`` ni ``tel:``.
    """
    soup = _sopa(html)
    vistos: set[tuple[str, str]] = set()
    registros = []
    propio = _host(url)
    for a, absoluta in _enlaces_validos(soup, url):
        texto = _texto_de_enlace(a)
        if (absoluta, texto) in vistos:
            continue
        vistos.add((absoluta, texto))
        registros.append({
            "texto": texto or None,
            "url": absoluta,
            "tipo": "interno" if _host(absoluta) == propio else "externo",
            "en_navegacion": en_zona_navegacion(a),
        })
        if len(registros) >= max_records:
            break
    origen = {"texto": "a (texto)", "url": "a[href] (absoluta)", "tipo": "host del enlace frente al de la página",
              "en_navegacion": "ancestro nav/header/footer/menú"}
    conjunto = _conjunto("enlaces", "enlaces", "Enlaces http(s) encontrados en la página.", registros, url, origen, "a[href]", max_records)
    return [conjunto] if conjunto else []


def imagenes(html: "str | bytes | BeautifulSoup", url: str = "", max_records: int = 250) -> list[ConjuntoDatos]:
    """Imágenes: ``src`` absoluto, texto alternativo y dimensiones declaradas."""
    soup = _sopa(html)
    vistas: set[str] = set()
    registros = []

    def entero(valor: object) -> int | None:
        m = re.match(r"\s*(\d+)", str(valor or ""))
        return int(m.group(1)) if m else None

    for img in soup.find_all("img"):
        src = next((img.get(a) for a in ("src", "data-src", "data-original", "data-lazy-src") if img.get(a)), None)
        if not src or src.strip().startswith("data:") or es_plantilla(src):
            continue
        absoluta = urljoin(url, src.strip())
        if absoluta in vistas:
            continue
        vistas.add(absoluta)
        registros.append({
            "src": absoluta, "alt": (limpiar_html(img.get("alt") or "") or None),
            "ancho": entero(img.get("width")), "alto": entero(img.get("height")),
        })
        if len(registros) >= max_records:
            break
    origen = {"src": "img[src]", "alt": "img[alt]", "ancho": "img[width]", "alto": "img[height]"}
    conjunto = _conjunto("imagenes", "imagenes", "Imágenes de la página.", registros, url, origen, "img", max_records)
    return [conjunto] if conjunto else []


def documentos(html: "str | bytes | BeautifulSoup", url: str = "", max_records: int = 250) -> list[ConjuntoDatos]:
    """Enlaces a archivos descargables (PDF, Office, CSV, ZIP, EPUB, XML). No se descargan."""
    soup = _sopa(html)
    vistos: set[str] = set()
    registros = []
    for a, absoluta in _enlaces_validos(soup, url):
        ruta = urlparse(absoluta).path.lower()
        extension = next((e for e in _EXTENSIONES_DOC if ruta.endswith(e)), None)
        if not extension or absoluta in vistos:
            continue
        vistos.add(absoluta)
        registros.append({"texto": _texto_de_enlace(a) or None, "url": absoluta, "extension": extension.lstrip(".")})
        if len(registros) >= max_records:
            break
    origen = {"texto": "a (texto)", "url": "a[href] (absoluta)", "extension": "extensión de la ruta"}
    conjunto = _conjunto(
        "documentos", "documentos",
        "Enlaces a documentos descargables (no se descargan; solo se listan).", registros, url, origen,
        ", ".join(f'a[href$="{e}"]' for e in _EXTENSIONES_DOC[:4]) + ", ...", max_records,
    )
    return [conjunto] if conjunto else []


def encabezados(html: "str | bytes | BeautifulSoup", url: str = "", max_records: int = 250) -> list[ConjuntoDatos]:
    """Títulos h1-h6 en orden de aparición (estructura del contenido)."""
    soup = _sopa(html)
    registros = []
    for nodo in soup.find_all(re.compile(r"^h[1-6]$")):
        texto = _texto(nodo)
        if not texto or es_plantilla(texto):
            continue
        registros.append({"orden": len(registros) + 1, "nivel": int(nodo.name[1]), "texto": texto})
        if len(registros) >= max_records:
            break
    origen = {"orden": "posición en el documento", "nivel": "número de la etiqueta hN", "texto": "h1..h6 (texto)"}
    conjunto = _conjunto("encabezados", "encabezados", "Jerarquía de títulos h1-h6.", registros, url, origen, "h1, h2, h3, h4, h5, h6", max_records)
    return [conjunto] if conjunto else []


def texto(
    html: "str | bytes | BeautifulSoup", url: str = "", max_records: int = 250,
    largo_minimo: int = MIN_LARGO_PARRAFO,
) -> list[ConjuntoDatos]:
    """Párrafos del contenido principal (sin navegación, cabecera ni pie) de al menos ``largo_minimo`` caracteres."""
    soup = _sopa(html)
    for basura in soup.find_all(["script", "style", "noscript", "template"]):
        basura.decompose()
    raiz = soup.find("main") or soup.find("article") or soup.body or soup
    vistos: set[str] = set()
    registros = []
    for p in raiz.find_all("p"):
        contenido = _texto(p)
        if len(contenido) < largo_minimo or es_plantilla(contenido) or contenido in vistos or en_zona_navegacion(p):
            continue
        vistos.add(contenido)
        registros.append({"orden": len(registros) + 1, "texto": _recortar(contenido)})
        if len(registros) >= max_records:
            break
    origen = {"orden": "posición entre los párrafos", "texto": "p (texto)"}
    conjunto = _conjunto("texto", "texto", "Párrafos del contenido principal de la página.", registros, url, origen, "main p, article p, p", max_records)
    return [conjunto] if conjunto else []


def extraer_todo(
    html: "str | bytes | BeautifulSoup", url: str = "", max_records: int = 250
) -> list[ConjuntoDatos]:
    """Todos los conjuntos que se pueden sacar del HTML (sin ``registros_html`` ni ``api_json``)."""
    soup = _sopa(html)
    conjuntos: list[ConjuntoDatos] = []
    conjuntos.extend(json_embebido(soup, url, max_records))
    conjuntos.extend(tabla_html(soup, url, max_records))
    conjuntos.extend(metadatos(soup, url))
    # ``texto`` modifica el árbol (quita scripts): va al final.
    for funcion in (enlaces, imagenes, documentos, encabezados, texto):
        conjuntos.extend(funcion(soup, url, max_records))
    return conjuntos


# ------------------------------------------------- JavaScript y principal
def indicios_js(html: "str | bytes", sin_estructura: bool = False) -> list[str]:
    """Razones (en español) por las que el HTML parece generarse con JavaScript.

    Señales: marcadores ``{{ }}`` de Angular/Vue sin renderizar, ``ng-app``,
    contenedores vacíos (``#root``, ``#app``, ``#__next``, ``<app-root>``), muy
    poco texto visible con muchos scripts y, si ``sin_estructura``, ausencia de
    datos repetidos o tablas en una página con poco texto y scripts.
    """
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")
    scripts = soup.find_all("script")
    con_src = [s for s in scripts if s.get("src")]
    noscript_js = " ".join(_texto(n) for n in soup.find_all("noscript")).lower()
    for basura in soup.find_all(["script", "style", "noscript", "template"]):
        basura.decompose()
    visible = _texto(soup.body or soup)
    razones: list[str] = []
    if len(_PLANTILLA_RE.findall(visible)) >= 2:
        razones.append("la página contiene marcadores de plantilla sin renderizar ({{ }}), típicos de Angular/Vue")
    if soup.find(attrs={"ng-app": True}) or soup.find(attrs={"data-ng-app": True}):
        razones.append("usa AngularJS (ng-app)")
    for selector in ("#root", "#app", "#__next", "#__nuxt", "#app-root", "app-root", "#svelte"):
        contenedor = soup.select_one(selector)
        if contenedor is not None and len(_texto(contenedor)) < 20 and (scripts or contenedor.name == "app-root"):
            razones.append(f"el contenedor «{selector}» está vacío (se rellena con JavaScript)")
            break
    if len(visible) < 200 and len(con_src) >= 3:
        razones.append("hay muy poco texto visible y muchos scripts")
    if len(visible) < 200 and "javascript" in noscript_js:
        razones.append("el sitio pide activar JavaScript")
    if sin_estructura and not razones and len(visible) < 600 and len(scripts) >= 2 and not soup.find("table"):
        razones.append("no se encontraron datos repetidos ni tablas y la página usa scripts")
    return razones


def indicios_bloques_js(html: "str | bytes") -> list[str]:
    """Razones para renderizar cuando el HTML crudo solo trae párrafos sueltos.

    Señales de plantillas que arman tarjetas y bloques con JavaScript al cargar
    (Adobe Edge Delivery/Franklin, AEM, componentes web): bloques
    ``section-metadata``, scripts ``aem.js``/``lib-franklin``, elementos
    personalizados con guion (``<wb-card>``) o varios scripts de tipo módulo.
    """
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")
    razones: list[str] = []
    fuentes_js = " ".join(s.get("src") or "" for s in soup.find_all("script")).lower()
    if soup.select_one(".section-metadata") or any(t in fuentes_js for t in ("aem.js", "lib-franklin", "/scripts/scripts.js")):
        razones.append("la plantilla arma sus bloques con JavaScript (bloques decorados al cargar)")
    personalizados = {t.name for t in soup.find_all(True) if "-" in t.name}
    if len(personalizados) >= 2:
        razones.append("usa componentes web que se dibujan con JavaScript")
    if len(soup.find_all("script", attrs={"type": "module"})) >= 2 and not razones:
        razones.append("la página se arma con varios módulos de JavaScript")
    if razones:
        razones.append("en el HTML crudo solo se encontraron párrafos o bloques genéricos")
    return razones


_TIERS = {
    "registros_html": 5.0, "tabla_html": 3.0, "dom": 2.0, "texto": 1.0, "documentos": 0.9,
    "encabezados": 0.8, "enlaces": 0.7, "metadatos": 0.6, "imagenes": 0.5,
}


def _variantes_de_idioma(conjunto: ConjuntoDatos) -> bool:
    """``True`` si cada registro es la misma cosa en otro idioma (columna language/lang/locale distinta en cada fila)."""
    for columna in ("language", "lang", "locale", "idioma", "language_code"):
        valores = [r.get(columna) for r in conjunto.registros if r.get(columna)]
        if len(valores) >= 2 and len(valores) == len(conjunto.registros) and len(set(valores)) == len(valores):
            return True
    return False


def puntuar(conjunto: ConjuntoDatos) -> float:
    """Puntaje para elegir el conjunto principal.

    Orden de prioridad: ``api_json`` con ≥3 registros y ≥3 campos > ``registros_html`` >
    ``json_embebido`` con varios registros > ``api_json`` pequeño > tabla más grande >
    jerarquía DOM > texto > documentos/encabezados/enlaces/metadatos/imágenes.
    Dentro de un mismo nivel manda ``registros × min(columnas, 12)``.
    """
    n, columnas = len(conjunto.registros), len(conjunto.columnas)
    if n == 0:
        return 0.0
    if conjunto.tipo == "api_json":
        if _RUTAS_CONFIGURACION.search(urlparse(conjunto.url_origen or "").path) or _variantes_de_idioma(conjunto):
            nivel = 1.0  # traducciones, configuración, idioma: no es el contenido
        else:
            nivel = 6.0 if n >= 3 and columnas >= 3 else 3.6
    elif conjunto.tipo == "json_embebido":
        nivel = 4.0 if n >= 2 and columnas >= 2 else 2.5
    elif conjunto.tipo == "registros_html":
        nivel = 5.0 if n >= 2 else 2.2
    elif conjunto.tipo == "tabla_html":
        nivel = 3.0 if n >= 2 else 2.4
    else:
        nivel = _TIERS.get(conjunto.tipo, 0.4)
    return nivel * 1_000_000 + n * min(columnas, 12)


def seleccionar_principal(
    conjuntos: list[ConjuntoDatos], preferido: str | None = None
) -> ConjuntoDatos | None:
    """Marca como ``principal`` exactamente un conjunto con datos y lo devuelve.

    ``preferido`` (nombre) se respeta si existe y tiene registros (selectores del usuario).
    """
    con_datos = [c for c in conjuntos if c.registros]
    for c in conjuntos:
        c.principal = False
    if not con_datos:
        return None
    elegido = next((c for c in con_datos if c.nombre == preferido), None) if preferido else None
    if elegido is None:
        elegido = max(con_datos, key=puntuar)
    elegido.principal = True
    return elegido


def fusionar(
    listas: Iterable[Iterable[ConjuntoDatos]], limite: int = 250
) -> list[ConjuntoDatos]:
    """Une conjuntos del mismo nombre (p. ej. de varias páginas) y limita cada uno a ``limite`` registros."""
    por_nombre: dict[str, ConjuntoDatos] = {}
    for lista in listas:
        for conjunto in lista:
            existente = por_nombre.get(conjunto.nombre)
            if existente is None:
                por_nombre[conjunto.nombre] = ConjuntoDatos(
                    nombre=conjunto.nombre, tipo=conjunto.tipo, descripcion=conjunto.descripcion,
                    registros=list(conjunto.registros), origen_campos=dict(conjunto.origen_campos),
                    url_origen=conjunto.url_origen, selector_registros=conjunto.selector_registros,
                    principal=conjunto.principal,
                )
            else:
                existente.registros.extend(conjunto.registros)
                for k, v in conjunto.origen_campos.items():
                    existente.origen_campos.setdefault(k, v)
    resultado = list(por_nombre.values())
    for conjunto in resultado:
        del conjunto.registros[limite:]
    return resultado
