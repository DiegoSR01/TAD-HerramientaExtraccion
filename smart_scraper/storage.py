"""Persistencia de resultados y detección de cambios entre ejecuciones.

Rol en la arquitectura: módulo de almacenamiento. Cada ejecución escribe en una
**carpeta propia y autodescriptiva** (``<sitio>_<fecha>_<hhmm>``) dentro de la
carpeta base ``extracciones`` y **siempre genera todos los formatos**: un CSV por
conjunto de datos (carpeta ``csv/``), un libro Excel con todo, un JSON, una base
SQLite propia de la ejecución, el linaje por columna y el reporte. Cada archivo
lleva por prefijo la etiqueta del sitio (``redalyc_dataset.xlsx``) para que se
identifique solo aunque se copie a otra carpeta. PostgreSQL o MongoDB se usan
además, de forma opcional, solo si sus variables de entorno están definidas
(credenciales por entorno, nunca en la configuración). También compara cada
ejecución con la anterior del mismo host en ``<base>/.historial_cambios.sqlite3``.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pandas as pd

from .conjuntos import ConjuntoDatos
from .transform import COLUMNAS_LINAJE

NOMBRE_HISTORIAL = ".historial_cambios.sqlite3"
CARPETA_PERFILES = "perfiles"
CARPETA_CSV = "csv"
_EXCEL_MAX_CELDA = 32000
_ANCHO_MAX_COLUMNA = 60
_ILEGAL_EXCEL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

# Sufijos públicos de dos partes más comunes (se quitan enteros del nombre del sitio).
_SUFIJOS_DOBLES = frozenset(
    f"{a}.{b}"
    for b, grupo in {
        "mx": ("com", "gob", "edu", "org", "net"),
        "uk": ("co", "org", "ac", "gov", "ltd", "me", "net"),
        "br": ("com", "gov", "org", "edu", "net"),
        "ar": ("com", "gob", "gov", "org", "edu", "net"),
        "co": ("com", "gov", "org", "edu", "net"),
        "pe": ("com", "gob", "org", "edu", "net"),
        "cl": ("gob", "com", "org"),
        "ve": ("com", "gob", "org", "edu"),
        "ec": ("com", "gob", "org", "edu"),
        "uy": ("com", "gub", "org", "edu"),
        "gt": ("com", "gob", "org", "edu"),
        "es": ("com", "gob", "org", "nom"),
        "au": ("com", "gov", "org", "edu", "net"),
        "nz": ("co", "org", "govt", "ac"),
        "jp": ("co", "or", "go", "ac", "ne"),
        "in": ("co", "gov", "org", "ac", "net"),
        "za": ("co", "org", "gov", "ac"),
        "cn": ("com", "gov", "org", "edu", "net"),
        "tr": ("com", "gov", "org", "edu"),
        "sg": ("com", "gov", "org", "edu"),
        "do": ("com", "gob", "org", "edu"),
        "pa": ("com", "gob", "org"),
    }.items()
    for a in grupo
)
_ES_IP = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


def dominio_de_url(url: str) -> str:
    """Dominio legible de ``url`` sin ``www.`` y apto como nombre de carpeta."""
    host = (urlparse(url).hostname or "sitio").lower()
    host = host.removeprefix("www.")
    return re.sub(r"[^a-z0-9._-]", "_", host) or "sitio"


def _slug(texto: str) -> str:
    """Minúsculas ASCII con ``_`` en lugar de cualquier separador (sin acentos)."""
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", texto.lower()).strip("_")


def etiqueta_sitio(url: str) -> str:
    """Etiqueta corta del sitio para nombrar carpetas y archivos.

    Se quita ``www.``/``m.`` y el sufijo público (``.com``, ``.org.mx``,
    ``.co.uk``...). Si queda un subdominio con significado se agrega al final:
    ``<dominio>_<subdominio>``. Todo en minúsculas con ``_``.

    Ejemplos: ``www.youtube.com`` -> ``youtube``; ``data.worldbank.org`` ->
    ``worldbank_data``; ``books.toscrape.com`` -> ``toscrape_books``;
    ``www.inegi.org.mx`` -> ``inegi``; ``127.0.0.1:8765`` -> ``127_0_0_1``.

    Args:
        url: URL de origen (o solo el host).

    Returns:
        Etiqueta no vacía (``"sitio"`` si no hay host).
    """
    host = (urlparse(url).hostname or "").lower().strip(".")
    if not host and "//" not in url:
        host = (urlparse("//" + url).hostname or "").lower().strip(".")
    if not host:
        return "sitio"
    if _ES_IP.match(host) or ":" in host:  # IPv4 o IPv6
        return _slug(host) or "sitio"
    etiquetas = host.split(".")
    while len(etiquetas) > 1 and (etiquetas[0] == "m" or re.fullmatch(r"www\d*", etiquetas[0])):
        etiquetas = etiquetas[1:]
    if len(etiquetas) == 1:
        return _slug(etiquetas[0]) or "sitio"
    largo_sufijo = 2 if ".".join(etiquetas[-2:]) in _SUFIJOS_DOBLES and len(etiquetas) > 2 else 1
    nucleo = etiquetas[: len(etiquetas) - largo_sufijo]
    dominio, subdominios = nucleo[-1], list(reversed(nucleo[:-1]))
    return _slug("_".join([dominio, *subdominios])) or "sitio"


def nombres_salida(etiqueta: str) -> dict[str, str]:
    """Nombres de los archivos de una carpeta de extracción, prefijados con la etiqueta del sitio."""
    return {
        "leeme": f"{etiqueta}_LEEME.md",
        "excel": f"{etiqueta}_dataset.xlsx",
        "json": f"{etiqueta}_datos.json",
        "sqlite": f"{etiqueta}_base_datos.sqlite",
        "linaje": f"{etiqueta}_linaje.csv",
        "reporte": f"{etiqueta}_reporte.json",
        "perfil": f"{etiqueta}_perfil.json",
        "log": f"{etiqueta}_ejecucion.log",
    }


def crear_carpeta_ejecucion(base: Path, url: str, ahora: datetime | None = None) -> Path:
    """Crea la carpeta de una ejecución: ``<sitio>_<AAAA-MM-DD>_<HHMM>[_<n>]``.

    Si ya existe una carpeta con ese nombre (misma URL en el mismo minuto) se
    añade un sufijo numérico ``_2``, ``_3``...

    Args:
        base: carpeta base de extracciones (se crea si no existe).
        url: URL de origen (de ahí sale la etiqueta del sitio).
        ahora: fecha y hora local; por defecto la actual.

    Returns:
        Ruta de la carpeta recién creada.
    """
    base.mkdir(parents=True, exist_ok=True)
    ahora = ahora or datetime.now()
    nombre = f"{etiqueta_sitio(url)}_{ahora:%Y-%m-%d_%H%M}"
    candidata, numero = base / nombre, 1
    while True:
        try:
            candidata.mkdir()
            return candidata
        except FileExistsError:
            numero += 1
            candidata = base / f"{nombre}_{numero}"


def _seguro(nombre: str) -> str:
    """Nombre apto para archivo o tabla: letras, números, ``_``, ``-`` y ``.``."""
    return re.sub(r"[^\w.-]", "_", nombre.strip()) or "conjunto"


def _nombre_hoja(nombre: str, usadas: set[str]) -> str:
    """Nombre de hoja Excel válido (máx. 31 caracteres, sin ``[]:*?/\\``, único)."""
    base = re.sub(r"[\[\]:*?/\\]", "_", nombre)[:31] or "hoja"
    candidato, n = base, 1
    while candidato.lower() in usadas:
        n += 1
        sufijo = f"_{n}"
        candidato = base[: 31 - len(sufijo)] + sufijo
    usadas.add(candidato.lower())
    return candidato


def planificar_archivos(conjuntos: list[ConjuntoDatos], url: str) -> dict[str, dict[str, str]]:
    """Decide dónde se guardará cada conjunto en cada formato.

    Returns:
        ``{nombre_conjunto: {"archivo", "detalle", "hoja", "tabla"}}``: ``archivo``
        es la ruta relativa del CSV (``csv/<sitio>_<conjunto>.csv``; es la que se
        anota en el linaje), ``detalle`` lo mismo, ``hoja`` la hoja del libro Excel
        y ``tabla`` la tabla de la base SQLite de la ejecución.
    """
    etiqueta = etiqueta_sitio(url)
    plan: dict[str, dict[str, str]] = {}
    hojas: set[str] = {"resumen", "linaje"}
    tablas: set[str] = {"linaje", "ejecucion", "conjuntos"}
    archivos: set[str] = set()
    for conjunto in conjuntos:
        nombre = _seguro(conjunto.nombre)
        archivo = f"{CARPETA_CSV}/{etiqueta}_{nombre}.csv"
        while archivo.lower() in archivos:
            archivo = archivo[: -len(".csv")] + "_.csv"
        archivos.add(archivo.lower())
        tabla = nombre
        while tabla.lower() in tablas:
            tabla += "_"
        tablas.add(tabla.lower())
        plan[conjunto.nombre] = {
            "archivo": archivo,
            "detalle": archivo,
            "hoja": _nombre_hoja(conjunto.nombre, hojas),
            "tabla": tabla,
        }
    return plan


def _frame(conjunto: ConjuntoDatos) -> pd.DataFrame:
    """DataFrame del conjunto con las columnas en su orden (sin inferir tipos)."""
    return pd.DataFrame(conjunto.registros, columns=conjunto.columnas, dtype=object)


def _para_excel(frame: pd.DataFrame) -> pd.DataFrame:
    """Quita caracteres ilegales y recorta celdas que superan el límite de Excel."""
    def limpiar(valor: Any) -> Any:
        if isinstance(valor, str):
            return _ILEGAL_EXCEL.sub("", valor)[:_EXCEL_MAX_CELDA]
        return valor
    return frame.map(limpiar)


_ENTERO = re.compile(r"-?(0|[1-9]\d{0,17})")
_DECIMAL = re.compile(r"-?(0|[1-9]\d{0,17})\.\d{1,15}")


def tipo_sqlite(valores: list[Any]) -> str:
    """Tipo SQLite de una columna: ``INTEGER``/``REAL`` si todos los valores lo cumplen, si no ``TEXT``.

    Los vacíos (``None`` o texto en blanco) no cuentan. Los textos con ceros a la
    izquierda (``007``), con separadores de miles o con notación científica se
    quedan como ``TEXT`` para no alterar el dato.
    """
    hay_decimal = False
    visto = False
    for valor in valores:
        if valor is None or (isinstance(valor, str) and not valor.strip()):
            continue
        visto = True
        if isinstance(valor, int):  # incluye bool
            continue
        if isinstance(valor, float):
            if valor != valor or valor in (float("inf"), float("-inf")):
                return "TEXT"
            hay_decimal = True
            continue
        if not isinstance(valor, str):
            return "TEXT"
        texto = valor.strip()
        if _ENTERO.fullmatch(texto):
            continue
        if _DECIMAL.fullmatch(texto):
            hay_decimal = True
            continue
        return "TEXT"
    if not visto:
        return "TEXT"
    return "REAL" if hay_decimal else "INTEGER"


def _valor_sqlite(valor: Any, tipo: str) -> Any:
    """Convierte un valor al tipo de su columna SQLite (``None`` para vacíos)."""
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return None
    if tipo == "INTEGER":
        return int(valor.strip()) if isinstance(valor, str) else int(valor)
    if tipo == "REAL":
        return float(valor.strip()) if isinstance(valor, str) else float(valor)
    if isinstance(valor, (str, int, float)):
        return valor
    if isinstance(valor, (list, dict)):
        return json.dumps(valor, ensure_ascii=False, default=str)
    return str(valor)


def _comillas(identificador: str) -> str:
    """Identificador SQL entre comillas dobles."""
    return '"' + identificador.replace('"', '""') + '"'


def _escribir_tabla(
    conexion: sqlite3.Connection, tabla: str, columnas: list[str], filas: list[list[Any]],
    tipos: list[str] | None = None,
) -> None:
    """Crea ``tabla`` con columnas tipadas e inserta ``filas`` (tipos inferidos si no se dan)."""
    if tipos is None:
        tipos = [tipo_sqlite([fila[i] for fila in filas]) for i in range(len(columnas))]
    vistos: set[str] = set()
    nombres: list[str] = []
    for columna in columnas:
        nombre = columna.strip() or "columna"
        candidato, n = nombre, 1
        while candidato.lower() in vistos:
            n += 1
            candidato = f"{nombre}_{n}"
        vistos.add(candidato.lower())
        nombres.append(candidato)
    definicion = ", ".join(f"{_comillas(n)} {t}" for n, t in zip(nombres, tipos))
    conexion.execute(f"CREATE TABLE {_comillas(tabla)} ({definicion})")
    if filas:
        marcas = ",".join("?" * len(nombres))
        conexion.executemany(
            f"INSERT INTO {_comillas(tabla)} VALUES ({marcas})",
            ([_valor_sqlite(v, t) for v, t in zip(fila, tipos)] for fila in filas),
        )


def _escribir_sqlite(
    ruta: Path, conjuntos: list[ConjuntoDatos], plan: dict[str, dict[str, str]],
    linaje: list[dict[str, Any]], resumen: dict[str, Any],
) -> None:
    """Base SQLite de la ejecución: una tabla por conjunto, más ``linaje``, ``ejecucion`` y ``conjuntos``."""
    ruta.unlink(missing_ok=True)
    with closing(sqlite3.connect(ruta)) as conexion:
        for conjunto in conjuntos:
            columnas = conjunto.columnas
            _escribir_tabla(
                conexion, plan[conjunto.nombre]["tabla"], columnas,
                [[r.get(c) for c in columnas] for r in conjunto.registros],
            )
        tipos_linaje = [
            "INTEGER" if c in {"registros_con_valor", "registros_vacios"}
            else "REAL" if c == "porcentaje_completo" else "TEXT"
            for c in COLUMNAS_LINAJE
        ]
        _escribir_tabla(
            conexion, "linaje", COLUMNAS_LINAJE,
            [[f.get(c) for c in COLUMNAS_LINAJE] for f in linaje], tipos_linaje,
        )
        _escribir_tabla(
            conexion, "ejecucion", ["clave", "valor"],
            [[clave, str(valor)] for clave, valor in resumen.items()], ["TEXT", "TEXT"],
        )
        _escribir_tabla(
            conexion, "conjuntos",
            ["nombre", "tipo", "descripcion", "principal", "registros", "columnas", "tabla",
             "archivo_csv", "url_origen"],
            [[c.nombre, c.tipo, c.descripcion, int(c.principal), len(c.registros), len(c.columnas),
              plan[c.nombre]["tabla"], plan[c.nombre]["archivo"], c.url_origen] for c in conjuntos],
            ["TEXT", "TEXT", "TEXT", "INTEGER", "INTEGER", "INTEGER", "TEXT", "TEXT", "TEXT"],
        )
        conexion.commit()


def _dar_formato_excel(hoja: Any) -> None:
    """Encabezado en negrita y congelado, autofiltro y anchos de columna razonables (tope 60)."""
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    if hoja.max_row < 1 or hoja.max_column < 1:
        return
    for celda in hoja[1]:
        celda.font = Font(bold=True)
    hoja.freeze_panes = "A2"
    hoja.auto_filter.ref = hoja.dimensions
    for indice, columna in enumerate(hoja.iter_cols(min_row=1, max_row=min(hoja.max_row, 200)), start=1):
        ancho = max((len(str(c.value)) for c in columna if c.value is not None), default=8)
        hoja.column_dimensions[get_column_letter(indice)].width = max(8, min(_ANCHO_MAX_COLUMNA, ancho + 2))


def _escribir_excel(
    ruta: Path, conjuntos: list[ConjuntoDatos], plan: dict[str, dict[str, str]],
    linaje_frame: pd.DataFrame, resumen: dict[str, Any],
) -> None:
    """Libro Excel: ``resumen``, una hoja por conjunto (principal primero) y ``linaje``."""
    filas = [(clave, str(valor)) for clave, valor in resumen.items()]
    for conjunto in conjuntos:
        filas.append((
            f"conjunto: {conjunto.nombre}" + (" (principal)" if conjunto.principal else ""),
            f"hoja «{plan[conjunto.nombre]['hoja']}»: {len(conjunto.registros)} registros, "
            f"{len(conjunto.columnas)} columnas. {conjunto.descripcion}",
        ))
    resumen_frame = pd.DataFrame(filas, columns=["clave", "valor"])
    with pd.ExcelWriter(ruta, engine="openpyxl") as escritor:
        _para_excel(resumen_frame).to_excel(escritor, sheet_name="resumen", index=False)
        for conjunto in conjuntos:
            _para_excel(_frame(conjunto)).to_excel(
                escritor, sheet_name=plan[conjunto.nombre]["hoja"], index=False
            )
        _para_excel(linaje_frame).to_excel(escritor, sheet_name="linaje", index=False)
        for hoja in escritor.book.worksheets:
            _dar_formato_excel(hoja)


def guardar_datos(
    carpeta: Path,
    conjuntos: list[ConjuntoDatos],
    linaje: list[dict[str, Any]],
    formato: str | None,
    url: str,
    metodo: str,
    id_ejecucion: str,
    resumen: dict[str, Any] | None = None,
) -> tuple[list[Path], dict[str, dict[str, str]]]:
    """Guarda **todos** los formatos de una ejecución en ``carpeta``.

    Escribe un CSV por conjunto (``csv/<sitio>_<conjunto>.csv``), el libro
    ``<sitio>_dataset.xlsx``, ``<sitio>_datos.json``, la base
    ``<sitio>_base_datos.sqlite`` y ``<sitio>_linaje.csv``. El principal va primero.
    Las filas de ``linaje`` reciben en ``archivo`` la ruta del CSV de su conjunto.

    Args:
        carpeta: carpeta de la ejecución (se crea si no existe).
        conjuntos: conjuntos limpios.
        linaje: filas de linaje por columna (se completa ``archivo``).
        formato: obsoleto; se ignora (siempre se guardan todos los formatos).
        url: URL de origen (de ahí sale la etiqueta del sitio).
        metodo: método de adquisición usado.
        id_ejecucion: identificador de la ejecución.
        resumen: pares clave/valor para la hoja ``resumen`` (Excel) y la tabla
            ``ejecucion`` (SQLite).

    Returns:
        ``(rutas, plan)``: archivos creados y el plan de ``planificar_archivos``.
    """
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / CARPETA_CSV).mkdir(exist_ok=True)
    etiqueta = etiqueta_sitio(url)
    nombres = nombres_salida(etiqueta)
    conjuntos = sorted(conjuntos, key=lambda c: not c.principal)  # estable: principal primero
    plan = planificar_archivos(conjuntos, url)
    for fila in linaje:
        fila["archivo"] = plan.get(fila["conjunto"], {}).get("detalle", "")
    resumen = dict(resumen or {})
    resumen.setdefault("sitio", etiqueta)
    resumen.setdefault("url", url)
    resumen.setdefault("metodo", metodo)
    resumen.setdefault("id_ejecucion", id_ejecucion)
    rutas: list[Path] = []
    linaje_frame = pd.DataFrame(linaje, columns=COLUMNAS_LINAJE)

    for conjunto in conjuntos:
        ruta = carpeta / plan[conjunto.nombre]["archivo"]
        _frame(conjunto).to_csv(ruta, index=False, encoding="utf-8-sig")
        rutas.append(ruta)

    ruta = carpeta / nombres["excel"]
    _escribir_excel(ruta, conjuntos, plan, linaje_frame, resumen)
    rutas.append(ruta)

    ruta = carpeta / nombres["json"]
    contenido = {
        "sitio": etiqueta,
        "url": url,
        "fecha": datetime.now().isoformat(timespec="seconds"),
        "metodo": metodo,
        "id_ejecucion": id_ejecucion,
        "conjuntos": {
            conjunto.nombre: {
                "descripcion": conjunto.descripcion,
                "tipo": conjunto.tipo,
                "principal": conjunto.principal,
                "origen_campos": {c: conjunto.origen_campos.get(c, "") for c in conjunto.columnas},
                "registros": conjunto.registros,
            }
            for conjunto in conjuntos
        },
    }
    ruta.write_text(json.dumps(contenido, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    rutas.append(ruta)

    ruta = carpeta / nombres["sqlite"]
    _escribir_sqlite(ruta, conjuntos, plan, linaje, resumen)
    rutas.append(ruta)

    ruta = carpeta / nombres["linaje"]
    linaje_frame.to_csv(ruta, index=False, encoding="utf-8-sig")
    rutas.append(ruta)
    return rutas, plan


def guardar_en_bases_externas(
    conjuntos: list[ConjuntoDatos], linaje: list[dict[str, Any]], url: str, metodo: str, id_ejecucion: str,
) -> tuple[list[str], list[str]]:
    """Guarda en PostgreSQL y/o MongoDB **solo** si sus variables de entorno están definidas.

    Sin ``SCRAPER_POSTGRES_DSN`` / ``SCRAPER_MONGODB_URI`` no hace nada (en
    silencio). Si la variable existe pero falta el controlador o la conexión
    falla, el error se devuelve como aviso y nunca interrumpe la ejecución.

    Returns:
        ``(guardados, avisos)``: nombres de las bases donde se guardó y avisos de fallo.
    """
    principal = next((c for c in conjuntos if c.principal), conjuntos[0] if conjuntos else None)
    guardados: list[str] = []
    avisos: list[str] = []
    for variable, nombre, funcion in (
        ("SCRAPER_POSTGRES_DSN", "PostgreSQL", _save_postgres),
        ("SCRAPER_MONGODB_URI", "MongoDB", _save_mongodb),
    ):
        if not os.environ.get(variable):
            continue
        try:
            funcion(principal, linaje, url, metodo, id_ejecucion)
            guardados.append(nombre)
        except Exception as exc:  # una base externa caída no debe romper la extracción
            avisos.append(f"No se pudo guardar en {nombre} ({variable} está definida): {exc}")
    return guardados, avisos


_SNAPSHOT_TABLE = """CREATE TABLE IF NOT EXISTS run_snapshots (
    host TEXT PRIMARY KEY, execution_id TEXT NOT NULL, field_names TEXT NOT NULL,
    endpoints TEXT NOT NULL, record_count INTEGER NOT NULL, captured_at TEXT NOT NULL,
    selectors TEXT, json_structure TEXT)"""


def _ensure_snapshot_table(connection: sqlite3.Connection) -> None:
    """Crea ``run_snapshots`` y migra tablas antiguas añadiendo columnas nuevas.

    Si la tabla existía sin ``selectors`` o ``json_structure`` se agregan con
    ``ALTER TABLE`` (valores NULL en las filas previas), sin perder datos.
    """
    connection.execute(_SNAPSHOT_TABLE)
    existing = {row[1] for row in connection.execute("PRAGMA table_info(run_snapshots)")}
    for column in ("selectors", "json_structure"):
        if column not in existing:
            connection.execute(f"ALTER TABLE run_snapshots ADD COLUMN {column} TEXT")


def json_structure_signature(value: Any, max_paths: int = 500) -> list[str]:
    """Calcula la firma estructural de un valor JSON como rutas de claves.

    Los diccionarios anidados usan rutas con puntos (``a.b``) y las listas se
    marcan con ``[]`` (``items[].id``). Si ``value`` es una lista de registros
    se analizan todos y se unen sus rutas.

    Args:
        value: documento JSON ya interpretado, o lista de registros.
        max_paths: tope de rutas para acotar el tamaño de la firma.

    Returns:
        Lista ordenada de rutas únicas.
    """
    paths: set[str] = set()

    def walk(node: Any, prefix: str) -> None:
        if len(paths) >= max_paths:
            return
        if isinstance(node, dict):
            for key, child in node.items():
                path = f"{prefix}.{key}" if prefix else str(key)
                paths.add(path)
                walk(child, path)
        elif isinstance(node, list):
            for child in node:
                walk(child, f"{prefix}[]")

    walk(value, "")
    return sorted(paths)


def compare_and_store_snapshot(
    database: Path,
    execution_id: str,
    records: list[dict],
    endpoints: list[str],
    source_url: str,
    *,
    selectors: dict[str, str] | None = None,
    json_structure: list[str] | None = None,
) -> dict:
    """Compara la ejecución actual con la anterior del mismo host y guarda la nueva.

    Sin ``selectors`` ni ``json_structure`` devuelve el conjunto original de
    cambios (compatibilidad). Si se pasa alguno, el resultado incluye además
    ``new_columns``, ``selector_changes``, ``json_structure_added/removed``,
    ``record_count_previous``, ``record_count_percent`` y ``changes_detected``.
    La tabla SQLite se migra automáticamente si es de una versión anterior.

    Args:
        database: archivo SQLite de historial.
        execution_id: identificador de la ejecución actual.
        records: registros guardados.
        endpoints: endpoints sugeridos por la inspección.
        source_url: URL de origen (su host identifica el historial).
        selectors: selectores CSS/rutas por campo (y ``_item_selector``).
        json_structure: firma de rutas JSON (ver ``json_structure_signature``).

    Returns:
        Diccionario de cambios o ``{"baseline_created": True}`` si no hay
        ejecución previa.
    """
    host = urlparse(source_url).netloc.lower()
    fields = sorted({str(name) for record in records for name in record})
    captured_at = datetime.now(timezone.utc).isoformat()
    extended = selectors is not None or json_structure is not None
    with closing(sqlite3.connect(database)) as connection, connection:
        _ensure_snapshot_table(connection)
        previous = connection.execute(
            "SELECT field_names, endpoints, record_count, selectors, json_structure "
            "FROM run_snapshots WHERE host = ?",
            (host,),
        ).fetchone()
        current_endpoints = sorted(set(endpoints))
        changes: dict[str, Any] = {}
        if previous:
            old_fields, old_endpoints, old_count, old_selectors, old_structure = previous
            old_fields_set = set(json.loads(old_fields))
            old_endpoints_set = set(json.loads(old_endpoints))
            added = sorted(set(fields) - old_fields_set)
            changes = {
                "added_fields": added,
                "missing_fields": sorted(old_fields_set - set(fields)),
                "new_endpoints": sorted(set(current_endpoints) - old_endpoints_set),
                "removed_endpoints": sorted(old_endpoints_set - set(current_endpoints)),
                "record_count_delta": len(records) - old_count,
            }
            if extended:
                changes["new_columns"] = added
                changes["record_count_previous"] = old_count
                changes["record_count_percent"] = (
                    round((len(records) - old_count) * 100 / old_count, 2) if old_count else None
                )
                changes["selector_changes"] = {}
                if selectors is not None and old_selectors:
                    before = json.loads(old_selectors)
                    for name in sorted(set(before) | set(selectors)):
                        if before.get(name) != selectors.get(name):
                            changes["selector_changes"][name] = {
                                "before": before.get(name), "after": selectors.get(name),
                            }
                changes["json_structure_added"] = []
                changes["json_structure_removed"] = []
                if json_structure is not None and old_structure:
                    before_paths = set(json.loads(old_structure))
                    changes["json_structure_added"] = sorted(set(json_structure) - before_paths)
                    changes["json_structure_removed"] = sorted(before_paths - set(json_structure))
                changes["changes_detected"] = any(
                    bool(changes[key]) for key in (
                        "added_fields", "missing_fields", "new_endpoints", "removed_endpoints",
                        "record_count_delta", "selector_changes",
                        "json_structure_added", "json_structure_removed",
                    )
                )
        else:
            changes = {"baseline_created": True}
        connection.execute(
            """INSERT OR REPLACE INTO run_snapshots
                (host, execution_id, field_names, endpoints, record_count, captured_at,
                 selectors, json_structure)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                host,
                execution_id,
                json.dumps(fields),
                json.dumps(current_endpoints),
                len(records),
                captured_at,
                json.dumps(selectors, ensure_ascii=False) if selectors is not None else None,
                json.dumps(sorted(json_structure)) if json_structure is not None else None,
            ),
        )
    return changes


def _save_postgres(
    conjunto: ConjuntoDatos | None, linaje: list[dict], source_url: str, method: str, execution_id: str
) -> None:
    """Guarda el conjunto principal y el linaje en PostgreSQL (``SCRAPER_POSTGRES_DSN``).

    Raises:
        RuntimeError: si falta la variable de entorno o el extra ``psycopg``.
    """
    dsn = os.environ.get("SCRAPER_POSTGRES_DSN")
    if not dsn:
        raise RuntimeError("Define SCRAPER_POSTGRES_DSN para guardar en PostgreSQL.")
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError("Instala el extra PostgreSQL: `pip install '.[postgres]'`.") from exc
    with psycopg.connect(dsn) as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS scraper_records (
                execution_id text, record_index integer, source_url text, acquired_at timestamptz,
                method text, conjunto text, data jsonb, PRIMARY KEY (execution_id, record_index))"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS scraper_linaje (
                execution_id text, conjunto text, columna text, datos jsonb)"""
        )
        acquired = datetime.now(timezone.utc)
        nombre = conjunto.nombre if conjunto else ""
        for index, record in enumerate(conjunto.registros if conjunto else []):
            connection.execute(
                "INSERT INTO scraper_records VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (execution_id, index, source_url, acquired, method, nombre, json.dumps(record, default=str)),
            )
        for item in linaje:
            connection.execute(
                "INSERT INTO scraper_linaje VALUES (%s, %s, %s, %s)",
                (execution_id, item["conjunto"], item["columna"], json.dumps(item, default=str)),
            )


def _save_mongodb(
    conjunto: ConjuntoDatos | None, linaje: list[dict], source_url: str, method: str, execution_id: str
) -> None:
    """Guarda el conjunto principal y el linaje en MongoDB (``SCRAPER_MONGODB_URI``).

    Raises:
        RuntimeError: si falta la variable de entorno o el extra ``pymongo``.
    """
    uri = os.environ.get("SCRAPER_MONGODB_URI")
    if not uri:
        raise RuntimeError("Define SCRAPER_MONGODB_URI para guardar en MongoDB.")
    try:
        from pymongo import MongoClient
    except ImportError as exc:
        raise RuntimeError("Instala el extra MongoDB: `pip install '.[mongodb]'`.") from exc
    with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
        database = client["smart_scraper"]
        if conjunto and conjunto.registros:
            database.records.insert_many(
                [
                    {
                        "execution_id": execution_id,
                        "record_index": index,
                        "source_url": source_url,
                        "acquired_at": datetime.now(timezone.utc),
                        "method": method,
                        "conjunto": conjunto.nombre,
                        "data": record,
                    }
                    for index, record in enumerate(conjunto.registros)
                ]
            )
        if linaje:
            database.linaje.insert_many([dict(item, execution_id=execution_id) for item in linaje])
