"""Base central SQLite con todas las extracciones.

Rol en la arquitectura: apoyo del módulo de almacenamiento. Además de los
archivos de cada carpeta de ejecución (CSV, Excel, JSON o SQLite según el
formato elegido), **toda** ejecución —completada, cancelada, bloqueada o
fallida— se agrega a ``<base>/extracciones.sqlite``. Así se pueden consultar
juntas todas las extracciones de todos los sitios con SQL o con DB Browser for
SQLite.

Tablas:

* ``ejecuciones``  una fila por ejecución (sitio, URL, método, estado, carpeta...).
* ``conjuntos``    una fila por conjunto de datos de cada ejecución (tipo,
                   descripción, origen, registros, columnas, principal).
* ``registros``    una fila por registro; ``datos`` es un objeto JSON
                   ``{columna: valor}`` (se consulta con ``json_extract``).
* ``linaje``       linaje por columna (las mismas columnas que ``linaje.csv``).

Vistas:

* ``v_ultimas_ejecuciones``   ejecuciones de la más reciente a la más antigua.
* ``v_registros_principales`` registros del conjunto principal de cada ejecución,
                              con sitio y fecha.
* ``v_ultima_por_sitio``      la ejecución más reciente de cada sitio.

Ejemplo::

    SELECT sitio, fecha_hora, json_extract(datos, '$.titulo') AS titulo
    FROM v_registros_principales WHERE sitio = 'redalyc.org';

Los registros de una ejecución se reemplazan si se vuelve a registrar el mismo
``id_ejecucion`` (operación idempotente).
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from .conjuntos import ConjuntoDatos

NOMBRE_BASE_CENTRAL = "extracciones.sqlite"

COLUMNAS_LINAJE_BD = [
    "conjunto", "columna", "archivo", "tipo_conjunto", "origen", "url_origen", "metodo",
    "fecha_extraccion", "registros_con_valor", "registros_vacios", "porcentaje_completo",
    "ejemplo_valor", "requerido", "transformaciones",
]

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS ejecuciones (
    id_ejecucion TEXT PRIMARY KEY,
    fecha_hora TEXT NOT NULL,
    sitio TEXT,
    url TEXT,
    metodo TEXT,
    metodos_usados TEXT,
    estado TEXT,
    carpeta TEXT,
    duracion_segundos REAL,
    paginas_visitadas INTEGER,
    num_conjuntos INTEGER,
    conjunto_principal TEXT,
    registros_principal INTEGER,
    registros_encontrados INTEGER,
    registros_guardados INTEGER,
    avisos TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS conjuntos (
    id_ejecucion TEXT NOT NULL REFERENCES ejecuciones(id_ejecucion) ON DELETE CASCADE,
    nombre TEXT NOT NULL,
    tipo TEXT,
    descripcion TEXT,
    url_origen TEXT,
    selector_registros TEXT,
    principal INTEGER NOT NULL DEFAULT 0,
    registros INTEGER,
    columnas TEXT,
    archivo TEXT,
    PRIMARY KEY (id_ejecucion, nombre)
);
CREATE TABLE IF NOT EXISTS registros (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    id_ejecucion TEXT NOT NULL REFERENCES ejecuciones(id_ejecucion) ON DELETE CASCADE,
    conjunto TEXT NOT NULL,
    indice INTEGER NOT NULL,
    datos TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_registros_ejecucion ON registros(id_ejecucion, conjunto);
CREATE TABLE IF NOT EXISTS linaje (
    id_ejecucion TEXT NOT NULL REFERENCES ejecuciones(id_ejecucion) ON DELETE CASCADE,
    conjunto TEXT, columna TEXT, archivo TEXT, tipo_conjunto TEXT, origen TEXT, url_origen TEXT,
    metodo TEXT, fecha_extraccion TEXT, registros_con_valor INTEGER, registros_vacios INTEGER,
    porcentaje_completo REAL, ejemplo_valor TEXT, requerido TEXT, transformaciones TEXT
);
CREATE INDEX IF NOT EXISTS idx_linaje_ejecucion ON linaje(id_ejecucion, conjunto);
CREATE VIEW IF NOT EXISTS v_ultimas_ejecuciones AS
    SELECT fecha_hora, sitio, estado, metodo, conjunto_principal, registros_principal,
           num_conjuntos, carpeta, url, id_ejecucion
    FROM ejecuciones ORDER BY fecha_hora DESC;
CREATE VIEW IF NOT EXISTS v_registros_principales AS
    SELECT e.sitio, e.fecha_hora, e.url, r.conjunto, r.indice, r.datos, e.id_ejecucion
    FROM registros r
    JOIN conjuntos c ON c.id_ejecucion = r.id_ejecucion AND c.nombre = r.conjunto AND c.principal = 1
    JOIN ejecuciones e ON e.id_ejecucion = r.id_ejecucion;
CREATE VIEW IF NOT EXISTS v_ultima_por_sitio AS
    SELECT e.* FROM ejecuciones e
    WHERE e.fecha_hora = (SELECT MAX(x.fecha_hora) FROM ejecuciones x WHERE x.sitio = e.sitio);
"""


def _escalar(valor: Any) -> Any:
    """Valor apto para JSON (fechas y objetos raros pasan a texto)."""
    if valor is None or isinstance(valor, (str, int, float, bool)):
        return valor
    if isinstance(valor, (list, dict)):
        return valor
    return str(valor)


def abrir_base_central(base: Path) -> sqlite3.Connection:
    """Abre (y crea si no existe) la base central dentro de la carpeta base."""
    base.mkdir(parents=True, exist_ok=True)
    conexion = sqlite3.connect(base / NOMBRE_BASE_CENTRAL)
    conexion.execute("PRAGMA foreign_keys = ON")
    conexion.executescript(_ESQUEMA)
    return conexion


def registrar_en_base_central(
    base: Path,
    report: Any,
    carpeta: Path | None,
    conjuntos: list[ConjuntoDatos],
    linaje: list[dict],
) -> Path:
    """Agrega una ejecución completa (metadatos, conjuntos, registros y linaje).

    Args:
        base: carpeta base de extracciones.
        report: ``monitoring.RunReport`` de la ejecución.
        carpeta: carpeta de la ejecución (puede ser ``None``).
        conjuntos: conjuntos ya limpios (vacío si la ejecución falló antes de extraer).
        linaje: filas de linaje por columna.

    Returns:
        Ruta de ``extracciones.sqlite``.
    """
    from .storage import dominio_de_url  # importación diferida: evita ciclos

    try:
        fecha = datetime.fromisoformat(report.started_at).astimezone()
    except (TypeError, ValueError):
        fecha = datetime.now()
    principal = report.principal() or {}
    calidad = report.quality or {}
    archivos = {c["nombre"]: c.get("archivo", "") for c in report.conjuntos}
    id_ejecucion = report.execution_id
    with closing(abrir_base_central(base)) as conexion, conexion:
        conexion.execute("DELETE FROM ejecuciones WHERE id_ejecucion = ?", (id_ejecucion,))
        conexion.execute(
            "INSERT INTO ejecuciones VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                id_ejecucion,
                f"{fecha:%Y-%m-%d %H:%M:%S}",
                dominio_de_url(report.source_url) if report.source_url else "",
                report.source_url,
                report.method,
                ", ".join(report.methods_used),
                report.estado,
                carpeta.name if carpeta else "",
                report.duration_seconds,
                report.pages_visited,
                len(report.conjuntos),
                principal.get("nombre", ""),
                principal.get("registros", 0),
                calidad.get("registros_encontrados", report.records_found),
                calidad.get("registros_guardados", report.records_saved),
                json.dumps(report.warnings, ensure_ascii=False),
                report.error,
            ),
        )
        for conjunto in conjuntos:
            conexion.execute(
                "INSERT INTO conjuntos VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    id_ejecucion, conjunto.nombre, conjunto.tipo, conjunto.descripcion,
                    conjunto.url_origen, conjunto.selector_registros, int(conjunto.principal),
                    len(conjunto.registros), json.dumps(conjunto.columnas, ensure_ascii=False),
                    archivos.get(conjunto.nombre, ""),
                ),
            )
            conexion.executemany(
                "INSERT INTO registros (id_ejecucion, conjunto, indice, datos) VALUES (?,?,?,?)",
                (
                    (
                        id_ejecucion, conjunto.nombre, indice,
                        json.dumps({k: _escalar(v) for k, v in registro.items()},
                                   ensure_ascii=False, default=str),
                    )
                    for indice, registro in enumerate(conjunto.registros)
                ),
            )
        conexion.executemany(
            f"INSERT INTO linaje VALUES (?,{','.join('?' * len(COLUMNAS_LINAJE_BD))})",
            (
                (id_ejecucion, *(_texto_o_valor(fila.get(col)) for col in COLUMNAS_LINAJE_BD))
                for fila in linaje
            ),
        )
    return base / NOMBRE_BASE_CENTRAL


def _texto_o_valor(valor: Any) -> Any:
    if valor is None or isinstance(valor, (str, int, float)):
        return valor
    if isinstance(valor, bool):
        return "sí" if valor else "no"
    return str(valor)


def leer_conjunto(base: Path, id_ejecucion: str, conjunto: str):
    """Reconstruye un conjunto como ``pandas.DataFrame`` (columnas en su orden original).

    Args:
        base: carpeta base de extracciones.
        id_ejecucion: identificador de la ejecución.
        conjunto: nombre del conjunto.

    Returns:
        DataFrame con los registros (vacío si no existe).
    """
    import pandas as pd

    with closing(abrir_base_central(base)) as conexion:
        fila = conexion.execute(
            "SELECT columnas FROM conjuntos WHERE id_ejecucion = ? AND nombre = ?",
            (id_ejecucion, conjunto),
        ).fetchone()
        datos = conexion.execute(
            "SELECT datos FROM registros WHERE id_ejecucion = ? AND conjunto = ? ORDER BY indice",
            (id_ejecucion, conjunto),
        ).fetchall()
    columnas = json.loads(fila[0]) if fila else None
    return pd.DataFrame([json.loads(d[0]) for d in datos], columns=columnas)
