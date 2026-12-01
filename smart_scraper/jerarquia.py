"""Extracción de la jerarquía completa de elementos del DOM.

Rol en la arquitectura: apoyo del módulo de selección. En lugar de elegir
registros con selectores, convierte cada elemento HTML de la página en un
registro con su posición en el árbol, de modo que el resultado se puede
reconstruir, filtrar o analizar como una tabla (CSV, Excel, JSON o SQLite):

========== ==============================================================
Campo      Contenido
========== ==============================================================
url        página de la que salió el elemento
nodo_id    número del elemento en orden de documento (preorden), desde 1
padre_id   ``nodo_id`` del elemento padre (vacío en la raíz)
nivel      profundidad en el árbol (0 = ``<html>``)
etiqueta   nombre de la etiqueta (``div``, ``a``, ``img``...)
ruta_css   selector CSS único desde la raíz (``html > body > div:nth-of-type(2)``)
id         atributo ``id``
clases     atributo ``class`` (separadas por espacios)
atributos  resto de atributos en JSON (valores largos recortados)
texto      texto propio del elemento, sin el de sus hijos
num_hijos  cantidad de elementos hijos directos
========== ==============================================================

El texto de ``script``, ``style``, ``noscript`` y ``template`` y los
comentarios no se incluyen. No hace solicitudes de red.
"""

from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup, NavigableString, Tag

# Tope de elementos por página: protege la memoria y el tamaño de los archivos.
MAX_NODOS_DOM = 20_000
CAMPOS_DOM = (
    "url", "nodo_id", "padre_id", "nivel", "etiqueta", "ruta_css",
    "id", "clases", "atributos", "texto", "num_hijos",
)
_SIN_TEXTO = {"script", "style", "noscript", "template"}
_MAX_TEXTO = 1000
_MAX_VALOR_ATRIBUTO = 300


def _texto_propio(elemento: Tag) -> str:
    """Texto que el elemento contiene directamente (sin comentarios ni hijos)."""
    if elemento.name in _SIN_TEXTO:
        return ""
    partes = [
        str(nodo) for nodo in elemento.children
        if type(nodo) is NavigableString  # excluye Comment, Doctype, CData...
    ]
    texto = re.sub(r"\s+", " ", " ".join(partes)).strip()
    return texto[:_MAX_TEXTO]


def _atributos(elemento: Tag) -> str:
    """Atributos distintos de ``id`` y ``class`` como JSON compacto."""
    valores: dict[str, str] = {}
    for nombre, valor in elemento.attrs.items():
        if nombre in {"id", "class"}:
            continue
        if isinstance(valor, list):
            valor = " ".join(valor)
        valor = str(valor)
        if len(valor) > _MAX_VALOR_ATRIBUTO:
            valor = valor[:_MAX_VALOR_ATRIBUTO] + "…"
        valores[nombre] = valor
    return json.dumps(valores, ensure_ascii=False) if valores else ""


def _hijos(elemento: Tag) -> list[Tag]:
    return [hijo for hijo in elemento.children if isinstance(hijo, Tag)]


def _pasos_hijos(hijos: list[Tag]) -> list[str]:
    """Paso CSS de cada hijo; añade ``:nth-of-type`` si hay hermanos con la misma etiqueta."""
    totales: dict[str, int] = {}
    for hijo in hijos:
        totales[hijo.name] = totales.get(hijo.name, 0) + 1
    vistos: dict[str, int] = {}
    pasos = []
    for hijo in hijos:
        vistos[hijo.name] = vistos.get(hijo.name, 0) + 1
        paso = hijo.name
        if totales[hijo.name] > 1:
            paso += f":nth-of-type({vistos[hijo.name]})"
        pasos.append(paso)
    return pasos


def extraer_jerarquia_dom(
    html: str | bytes, url: str = "", limite: int = MAX_NODOS_DOM
) -> list[dict[str, Any]]:
    """Convierte cada elemento del documento en un registro de la jerarquía.

    Recorre el árbol en preorden (orden de aparición en el documento) sin
    recursión, así que también sirve con DOM muy profundos.

    Args:
        html: documento HTML (estático o renderizado por el navegador).
        url: página de origen, se copia en el campo ``url``.
        limite: máximo de elementos a devolver.

    Returns:
        Lista de registros con los campos de ``CAMPOS_DOM``.
    """
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")
    raices = [soup.html] if soup.html is not None else _hijos(soup)
    pila: list[tuple[Tag, int | None, int, str]] = [
        (raiz, None, 0, paso) for raiz, paso in reversed(list(zip(raices, _pasos_hijos(raices))))
    ]
    registros: list[dict[str, Any]] = []
    while pila and len(registros) < limite:
        elemento, padre_id, nivel, ruta = pila.pop()
        hijos = _hijos(elemento)
        nodo_id = len(registros) + 1
        registros.append({
            "url": url,
            "nodo_id": nodo_id,
            "padre_id": padre_id,
            "nivel": nivel,
            "etiqueta": elemento.name,
            "ruta_css": ruta,
            "id": elemento.get("id") or None,
            "clases": " ".join(elemento.get("class") or []) or None,
            "atributos": _atributos(elemento) or None,
            "texto": _texto_propio(elemento) or None,
            "num_hijos": len(hijos),
        })
        pasos = _pasos_hijos(hijos)
        for hijo, paso in reversed(list(zip(hijos, pasos))):
            pila.append((hijo, nodo_id, nivel + 1, f"{ruta} > {paso}"))
    return registros
