"""Normalización, validación, deduplicación y linaje de datos extraídos.

Rol en la arquitectura: módulo de transformación. Limpia cada conjunto de datos
que entrega ``extractor``, descarta registros vacíos y duplicados, valida los
campos requeridos y produce un **linaje a nivel de columna**: una fila por
columna de cada conjunto que dice de dónde salió (selector CSS, ruta JSON,
meta tag), cuántos registros la tienen completa y un ejemplo de valor.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from .config import FieldRule
from .conjuntos import ConjuntoDatos

# Encabezados (en español) del linaje de columnas, en el orden de ``linaje.csv``.
COLUMNAS_LINAJE = [
    "conjunto", "columna", "archivo", "tipo_conjunto", "origen", "url_origen", "metodo",
    "fecha_extraccion", "registros_con_valor", "registros_vacios", "porcentaje_completo",
    "ejemplo_valor", "requerido", "transformaciones", "id_ejecucion",
]
MAX_EJEMPLO = 80
_TRANSFORMACIONES = "recortar espacios; colapsar espacios; vacíos a nulo; eliminar duplicados"


@dataclass
class ResultadoLimpieza:
    """Resultado de limpiar todos los conjuntos de una ejecución.

    Atributos:
        conjuntos: conjuntos ya limpios (copias; los originales no se modifican).
        linaje: filas de linaje por columna (``COLUMNAS_LINAJE``); ``archivo`` queda
            vacío hasta que el almacenamiento decide el nombre de cada archivo.
        calidad: conteos globales (del conjunto principal) y ``por_conjunto``.
        id_ejecucion: identificador de la ejecución.
    """
    conjuntos: list[ConjuntoDatos]
    linaje: list[dict[str, Any]]
    calidad: dict[str, Any]
    id_ejecucion: str
    por_conjunto: list[dict[str, Any]] = field(default_factory=list)


def _normalizar_valor(valor: Any) -> Any:
    """Recorta/colapsa espacios, vacío -> ``None`` y serializa listas/dicts a JSON."""
    if isinstance(valor, (list, tuple, dict, set)):
        valor = json.dumps(valor, ensure_ascii=False, default=str)
    if isinstance(valor, float) and math.isnan(valor):
        return None
    if isinstance(valor, str):
        valor = re.sub(r"\s+", " ", valor).strip()
        return valor or None
    return valor


def limpiar_registros(
    registros: list[dict[str, Any]],
    requeridos: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Limpia una lista de registros y cuenta lo que se descartó.

    Args:
        registros: registros crudos.
        requeridos: nombres de columnas obligatorias (se garantiza que existan,
            con ``None`` si faltan).

    Returns:
        ``(registros_limpios, conteos)`` con ``antes``, ``despues``,
        ``vacios_eliminados``, ``duplicados_eliminados`` y ``requeridos_ausentes``.
    """
    requeridos = requeridos or set()
    limpios: list[dict[str, Any]] = []
    vistos: set[tuple[tuple[str, str], ...]] = set()
    vacios = duplicados = 0
    for registro in registros:
        normal = {str(nombre): _normalizar_valor(valor) for nombre, valor in registro.items()}
        if not any(valor is not None for valor in normal.values()):
            vacios += 1
            continue
        huella = tuple(sorted((clave, repr(valor)) for clave, valor in normal.items()))
        if huella in vistos:
            duplicados += 1
            continue
        vistos.add(huella)
        limpios.append(normal)
    columnas: dict[str, None] = {}
    for registro in limpios:
        for clave in registro:
            columnas.setdefault(clave, None)
    for nombre in sorted(requeridos):
        columnas.setdefault(nombre, None)
    # Todas las filas con las mismas columnas y en el mismo orden.
    limpios = [{clave: registro.get(clave) for clave in columnas} for registro in limpios]
    ausentes = sum(1 for registro in limpios for nombre in requeridos if registro.get(nombre) is None)
    return limpios, {
        "antes": len(registros),
        "despues": len(limpios),
        "vacios_eliminados": vacios,
        "duplicados_eliminados": duplicados,
        "requeridos_ausentes": ausentes,
    }


def _truncar(valor: Any, limite: int = MAX_EJEMPLO) -> str:
    """Texto de ejemplo acotado a ``limite`` caracteres."""
    texto = str(valor)
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def linaje_de_conjunto(
    conjunto: ConjuntoDatos,
    metodo: str,
    id_ejecucion: str,
    fecha: str,
    requeridos: set[str] | None = None,
    archivo: str = "",
) -> list[dict[str, Any]]:
    """Genera una fila de linaje por columna de un conjunto ya limpio.

    Args:
        conjunto: conjunto limpio.
        metodo: método de adquisición usado.
        id_ejecucion: identificador de la ejecución.
        fecha: marca de tiempo ISO de la extracción.
        requeridos: columnas obligatorias.
        archivo: archivo donde se guardará el conjunto (puede completarse luego).

    Returns:
        Filas con las claves de ``COLUMNAS_LINAJE``.
    """
    requeridos = requeridos or set()
    total = len(conjunto.registros)
    filas = []
    for columna in conjunto.columnas:
        valores = [r.get(columna) for r in conjunto.registros]
        con_valor = [v for v in valores if v is not None]
        ejemplo = _truncar(con_valor[0]) if con_valor else ""
        transformaciones = _TRANSFORMACIONES + ("; validar requerido" if columna in requeridos else "")
        filas.append({
            "conjunto": conjunto.nombre,
            "columna": columna,
            "archivo": archivo,
            "tipo_conjunto": conjunto.tipo,
            "origen": conjunto.origen_campos.get(columna, "") or "(no documentado)",
            "url_origen": conjunto.url_origen,
            "metodo": metodo,
            "fecha_extraccion": fecha,
            "registros_con_valor": len(con_valor),
            "registros_vacios": total - len(con_valor),
            "porcentaje_completo": round(len(con_valor) * 100 / total, 1) if total else 0.0,
            "ejemplo_valor": ejemplo,
            "requerido": "sí" if columna in requeridos else "no",
            "transformaciones": transformaciones,
            "id_ejecucion": id_ejecucion,
        })
    return filas


def transformar_conjuntos(
    conjuntos: list[ConjuntoDatos],
    reglas: list[FieldRule],
    url: str,
    metodo: str,
    id_ejecucion: str | None = None,
) -> ResultadoLimpieza:
    """Limpia, valida y deduplica cada conjunto, generando su linaje por columna.

    Recorta y colapsa espacios, convierte cadenas vacías en ``None``, descarta
    registros totalmente vacíos o duplicados y cuenta los campos requeridos
    ausentes. Las reglas ``requerido`` se aplican al conjunto principal.

    Args:
        conjuntos: conjuntos crudos (uno es ``principal``).
        reglas: reglas de campos (indican cuáles son requeridos).
        url: URL de origen (se usa si el conjunto no trae ``url_origen``).
        metodo: método de adquisición.
        id_ejecucion: identificador existente; si es ``None`` se genera uno.

    Returns:
        ``ResultadoLimpieza`` con conjuntos limpios, linaje y conteos de calidad.
    """
    id_ejecucion = id_ejecucion or str(uuid4())
    fecha = datetime.now(timezone.utc).isoformat(timespec="seconds")
    requeridos_principal = {regla.name for regla in reglas if regla.required}
    limpios: list[ConjuntoDatos] = []
    linaje: list[dict[str, Any]] = []
    por_conjunto: list[dict[str, Any]] = []
    calidad: dict[str, Any] = {
        "registros_encontrados": 0, "registros_guardados": 0,
        "duplicados_eliminados": 0, "vacios_eliminados": 0, "requeridos_ausentes": 0,
    }
    for conjunto in conjuntos:
        requeridos = requeridos_principal if conjunto.principal else set()
        registros, conteos = limpiar_registros(conjunto.registros, requeridos)
        nuevo = replace(
            conjunto, registros=registros, url_origen=conjunto.url_origen or url,
            origen_campos=dict(conjunto.origen_campos),
        )
        limpios.append(nuevo)
        linaje.extend(linaje_de_conjunto(nuevo, metodo, id_ejecucion, fecha, requeridos))
        por_conjunto.append({
            "conjunto": nuevo.nombre,
            "registros_antes": conteos["antes"],
            "registros_despues": conteos["despues"],
            "duplicados_eliminados": conteos["duplicados_eliminados"],
            "vacios_eliminados": conteos["vacios_eliminados"],
            "requeridos_ausentes": conteos["requeridos_ausentes"],
        })
        if conjunto.principal:
            calidad.update({
                "registros_encontrados": conteos["antes"],
                "registros_guardados": conteos["despues"],
                "duplicados_eliminados": conteos["duplicados_eliminados"],
                "vacios_eliminados": conteos["vacios_eliminados"],
                "requeridos_ausentes": conteos["requeridos_ausentes"],
            })
    calidad["por_conjunto"] = por_conjunto
    return ResultadoLimpieza(limpios, linaje, calidad, id_ejecucion, por_conjunto)
