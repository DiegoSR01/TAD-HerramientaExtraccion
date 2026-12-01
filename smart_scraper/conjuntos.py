"""Contrato común entre el motor de extracción y el almacenamiento.

Una ejecución ya no produce una sola tabla anónima: produce varios
**conjuntos de datos** con nombre, cada uno con su origen documentado. El motor
(``extractor`` / ``fuentes``) los genera y el almacenamiento (``storage``) los
guarda, uno por archivo, junto con su linaje y un reporte legible.

Tipos de conjunto (``ConjuntoDatos.tipo``):

* ``registros_html``  grupo de elementos repetidos (tarjetas, filas, artículos).
* ``tabla_html``      una ``<table>`` de la página, con sus encabezados.
* ``api_json``        respuesta JSON capturada del tráfico XHR/Fetch del navegador
                      (o del endpoint autorizado en modo API).
* ``json_embebido``   JSON-LD, ``__NEXT_DATA__``, estado inicial embebido en el HTML.
* ``metadatos``       título, descripción, Open Graph, idioma, canonical (un registro).
* ``enlaces``         enlaces de la página (texto, URL, interno/externo).
* ``imagenes``        imágenes (src, alt).
* ``documentos``      enlaces a archivos descargables (PDF, DOCX, XLSX, CSV...).
* ``encabezados``     jerarquía de títulos h1-h6 (estructura del contenido).
* ``texto``           párrafos de texto principal.
* ``dom``             jerarquía DOM completa (un registro por elemento).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

TIPOS_CONJUNTO = {
    "registros_html": "Elementos repetidos de la página (tarjetas, filas, artículos)",
    "tabla_html": "Tabla HTML de la página",
    "api_json": "Respuesta JSON de una API usada por la página",
    "json_embebido": "Datos estructurados embebidos en el HTML (JSON-LD, estado inicial)",
    "metadatos": "Metadatos de la página (título, descripción, Open Graph)",
    "enlaces": "Enlaces encontrados en la página",
    "imagenes": "Imágenes encontradas en la página",
    "documentos": "Enlaces a documentos descargables (PDF, Office, CSV)",
    "encabezados": "Títulos h1-h6 de la página",
    "texto": "Párrafos de texto principal",
    "dom": "Jerarquía DOM completa (un registro por elemento)",
}


@dataclass
class ConjuntoDatos:
    """Un conjunto de datos extraído, con su procedencia.

    Atributos:
        nombre: identificador corto en minúsculas y sin espacios, único en la
            ejecución; se usa como nombre de archivo (``articulos``, ``tabla_1_poblacion``,
            ``api_getarticles``, ``enlaces``).
        tipo: una clave de ``TIPOS_CONJUNTO``.
        descripcion: frase en español para el reporte (qué es y de dónde salió).
        registros: filas (dict columna -> valor). Valores escalares (str, int,
            float, bool o None); listas/dicts anidados se serializan a JSON antes.
        origen_campos: columna -> cómo se obtuvo (selector CSS con atributo,
            ruta JSON ``resultados[].autores``, "meta[property=og:title]"...).
        url_origen: URL de la página o del endpoint de donde salió.
        selector_registros: selector CSS o ruta JSON de cada registro ("" si no aplica).
        principal: ``True`` para el conjunto que mejor representa el contenido
            de la página (solo uno por ejecución).
    """

    nombre: str
    tipo: str
    descripcion: str
    registros: list[dict[str, Any]] = field(default_factory=list)
    origen_campos: dict[str, str] = field(default_factory=dict)
    url_origen: str = ""
    selector_registros: str = ""
    principal: bool = False

    @property
    def columnas(self) -> list[str]:
        """Columnas en orden de aparición."""
        vistas: dict[str, None] = {}
        for registro in self.registros:
            for clave in registro:
                vistas.setdefault(clave, None)
        return list(vistas)

    def resumen(self) -> str:
        """Línea breve para el log y el panel de progreso."""
        marca = " [principal]" if self.principal else ""
        return f"{self.nombre}{marca}: {len(self.registros)} registros, {len(self.columnas)} columnas ({self.tipo})"
