"""Trazabilidad y reportes legibles de cada ejecución.

Rol en la arquitectura: módulo de monitoreo. Cada ejecución deja en su carpeta
tres piezas de trazabilidad, todas con el prefijo del sitio (``<sitio>_``):
``<sitio>_ejecucion.log`` (solo las líneas de esa ejecución),
``<sitio>_reporte.json`` (reporte estructurado con claves en español) y
``<sitio>_LEEME.md`` (reporte legible para personas: qué archivos hay y qué es cada
uno, qué se extrajo, de dónde salió cada columna, calidad, diagnóstico del sitio,
cambios y avisos). Se escriben también
cuando la ejecución falla o es bloqueada por CAPTCHA, 401, 403 o 429. Además
mantiene ``indice_extracciones.csv`` con una fila por ejecución.
"""

from __future__ import annotations

import csv
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .conjuntos import ConjuntoDatos
from .storage import CARPETA_CSV, dominio_de_url, etiqueta_sitio, nombres_salida

NOMBRE_INDICE = "indice_extracciones.csv"
COLUMNAS_INDICE = [
    "fecha_hora", "carpeta", "sitio", "url", "metodo", "estado",
    "conjuntos", "registros_principal", "archivo_principal",
]
_LOGGER = "smart_scraper"
MAX_CELDA_VISTA = 40
FILAS_VISTA_PREVIA = 5


def abrir_log_ejecucion(carpeta: Path, nombre: str = "ejecucion.log") -> logging.Handler:
    """Añade al logger ``smart_scraper`` un manejador que escribe el log de la ejecución.

    Solo recoge las líneas de la ejecución en curso; ciérralo con
    ``cerrar_log_ejecucion`` al terminar.

    Args:
        carpeta: carpeta de la ejecución.
        nombre: nombre del archivo de log (``<sitio>_ejecucion.log`` en las ejecuciones normales).

    Returns:
        El manejador creado.
    """
    carpeta.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(_LOGGER)
    logger.setLevel(logging.INFO)
    handler = logging.FileHandler(carpeta / nombre, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return handler


def cerrar_log_ejecucion(handler: logging.Handler) -> None:
    """Quita y cierra el manejador de ``abrir_log_ejecucion`` (libera el archivo)."""
    logging.getLogger(_LOGGER).removeHandler(handler)
    handler.close()


@dataclass
class RunReport:
    """Informe de una ejecución.

    Los atributos conservan nombres en inglés por compatibilidad; ``to_dict``
    produce el reporte con claves en español que se guarda en ``reporte.json``.

    Atributos:
        execution_id: identificador único (UUID).
        started_at / finished_at: marcas de tiempo UTC ISO 8601.
        duration_seconds: duración total.
        status: "started", "completed", "cancelled" (el usuario canceló ante un
            CAPTCHA; se guardó lo extraído) o "failed".
        records_found, records_saved, invalid_fields, pages_visited: conteos
            (del conjunto principal; ``invalid_fields`` = valores ausentes en
            campos requeridos).
        methods_used: métodos de adquisición que se emplearon realmente.
        skipped_urls: páginas omitidas por CAPTCHA (usuario o tiempo agotado).
        captcha_events: eventos de CAPTCHA (hora, evento, url, detalle).
        auto_selection: selectores detectados automáticamente.
        diagnostic: resultado de la inspección.
        conjuntos: resumen de cada conjunto guardado (nombre, tipo, descripcion,
            archivo, registros, columnas, principal).
        quality: conteos de limpieza (``transform.ResultadoLimpieza.calidad``).
        files: archivos de la carpeta (``archivo``, ``tipo``, ``contenido``).
        bases_externas: bases PostgreSQL/MongoDB donde además se guardó (solo si
            sus variables de entorno estaban definidas).
        output_paths: rutas completas de los archivos generados.
        folder: ruta de la carpeta de la ejecución.
        changes: diferencias respecto a la ejecución anterior.
        warnings, error: avisos y error para el usuario.
    """
    execution_id: str = field(default_factory=lambda: str(uuid4()))
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    finished_at: str = ""
    duration_seconds: float = 0.0
    source_url: str = ""
    method: str = ""
    methods_used: list[str] = field(default_factory=list)
    status: str = "started"
    records_found: int = 0
    records_saved: int = 0
    invalid_fields: int = 0
    pages_visited: int = 0
    skipped_urls: list[str] = field(default_factory=list)
    captcha_events: list[dict] = field(default_factory=list)
    auto_selection: dict = field(default_factory=dict)
    diagnostic: dict = field(default_factory=dict)
    conjuntos: list[dict] = field(default_factory=list)
    quality: dict = field(default_factory=dict)
    files: list[dict] = field(default_factory=list)
    output_paths: list[str] = field(default_factory=list)
    bases_externas: list[str] = field(default_factory=list)
    folder: str = ""
    changes: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def estado(self) -> str:
        """Estado en español: completada, cancelada, bloqueada, fallida o iniciada."""
        if self.status == "completed":
            return "completada"
        if self.status == "cancelled":
            return "cancelada"
        if self.status == "failed":
            return "bloqueada" if self.diagnostic.get("blocked") else "fallida"
        return "iniciada"

    @property
    def etiqueta(self) -> str:
        """Etiqueta del sitio (prefijo de los archivos), p. ej. ``redalyc``."""
        return etiqueta_sitio(self.source_url) if self.source_url else "sitio"

    def principal(self) -> dict | None:
        """Resumen del conjunto principal, o ``None`` si no se guardó ninguno."""
        return next((c for c in self.conjuntos if c.get("principal")), None)

    def to_dict(self) -> dict:
        """Devuelve el reporte como diccionario con claves en español (para ``reporte.json``)."""
        return {
            "id_ejecucion": self.execution_id,
            "url": self.source_url,
            "sitio": dominio_de_url(self.source_url) if self.source_url else "",
            "etiqueta": self.etiqueta,
            "metodo": self.method,
            "metodos_usados": self.methods_used,
            "estado": self.estado,
            "inicio": self.started_at,
            "fin": self.finished_at,
            "duracion_segundos": self.duration_seconds,
            "paginas_visitadas": self.pages_visited,
            "conjuntos": self.conjuntos,
            "calidad": self.quality,
            "diagnostico": self.diagnostic,
            "cambios": self.changes,
            "avisos": self.warnings,
            "error": self.error,
            "carpeta": self.folder,
            "archivos": self.files,
            "archivos_clave": nombres_salida(self.etiqueta),
            "bases_externas": self.bases_externas,
            "urls_omitidas": self.skipped_urls,
            "eventos_captcha": self.captcha_events,
            "seleccion_automatica": self.auto_selection,
        }


def describir_archivos(
    etiqueta: str,
    plan: dict[str, dict[str, str]],
    conjuntos: list[ConjuntoDatos],
    con_datos: bool = True,
    bases_externas: list[str] | None = None,
) -> list[dict]:
    """Lista de archivos de una carpeta de extracción, cada uno con qué es y qué contiene.

    Args:
        etiqueta: etiqueta del sitio (prefijo de los archivos).
        plan: plan de ``storage.planificar_archivos`` (ruta del CSV de cada conjunto).
        conjuntos: conjuntos guardados (el principal primero).
        con_datos: ``False`` si la ejecución no guardó datos (bloqueada o fallida):
            solo se listan el LEEME, el reporte, el log y la base central.
        bases_externas: PostgreSQL/MongoDB donde además se guardó.

    Returns:
        Entradas ``{"archivo", "tipo", "contenido"}`` en el orden en que se explican en el LEEME.
    """
    n = nombres_salida(etiqueta)
    archivos = [{
        "archivo": n["leeme"], "tipo": "Reporte para leer (empieza aquí)",
        "contenido": "Este documento: qué se extrajo, de dónde sale cada columna, calidad, cambios y avisos",
    }]
    if con_datos:
        archivos += [
            {"archivo": n["excel"], "tipo": "Datos en Excel (dataset)",
             "contenido": "Libro con la hoja «resumen», una hoja por conjunto de datos (el principal primero) "
                          "y la hoja «linaje»"},
            {"archivo": n["json"], "tipo": "Datos en JSON",
             "contenido": "Todos los conjuntos con su descripción, tipo, origen de cada campo y registros"},
            {"archivo": n["sqlite"], "tipo": "Base de datos SQLite de esta extracción",
             "contenido": "Una tabla por conjunto (columnas numéricas tipadas) más las tablas «linaje», "
                          "«ejecucion» y «conjuntos»; se abre con DB Browser for SQLite o con SQL"},
        ]
        for conjunto in conjuntos:
            archivos.append({
                "archivo": plan[conjunto.nombre]["archivo"], "tipo": "Datos en CSV",
                "contenido": conjunto.descripcion + (" (conjunto principal)" if conjunto.principal else ""),
            })
        archivos.append({
            "archivo": n["linaje"], "tipo": "Linaje de datos",
            "contenido": "Una fila por columna: de dónde sale, qué tan completa está y qué limpieza recibió",
        })
    archivos.append({
        "archivo": n["reporte"], "tipo": "Reporte técnico (JSON)",
        "contenido": "El mismo informe en formato estructurado para otros programas",
    })
    if con_datos:
        archivos.append({
            "archivo": n["perfil"], "tipo": "Perfil de configuración",
            "contenido": "Configuración usada (sin credenciales) para repetir la extracción",
        })
    archivos += [
        {"archivo": n["log"], "tipo": "Registro de la ejecución", "contenido": "Registro técnico de esta corrida"},
        {"archivo": "../extracciones.sqlite", "tipo": "Base central (todas las extracciones)",
         "contenido": "Base SQLite compartida con todas las ejecuciones de todos los sitios"},
    ]
    for nombre in bases_externas or []:
        archivos.append({
            "archivo": f"({nombre})", "tipo": f"Base de datos {nombre}",
            "contenido": "Copia del conjunto principal y del linaje, guardada porque la variable de entorno está definida",
        })
    return archivos


def write_report(report: RunReport, carpeta: Path) -> Path:
    """Escribe el reporte estructurado como ``<sitio>_reporte.json`` (claves en español).

    Args:
        report: informe a guardar.
        carpeta: carpeta de la ejecución; se crea si no existe.

    Returns:
        Ruta del archivo escrito.
    """
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / nombres_salida(report.etiqueta)["reporte"]
    ruta.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return ruta


# --------------------------------------------------------------------- LEEME
def _celda(valor: Any, limite: int | None = None) -> str:
    """Texto seguro para una celda de tabla Markdown (sin ``|`` ni saltos de línea)."""
    texto = "" if valor is None else str(valor)
    texto = " ".join(texto.split())
    if limite is not None and len(texto) > limite:
        texto = texto[: limite - 1] + "…"
    return texto.replace("|", "\\|")


def _tabla(encabezados: list[str], filas: list[list[Any]], limite: int | None = None) -> list[str]:
    """Líneas de una tabla Markdown."""
    lineas = ["| " + " | ".join(encabezados) + " |", "|" + "|".join(" --- " for _ in encabezados) + "|"]
    for fila in filas:
        lineas.append("| " + " | ".join(_celda(valor, limite) for valor in fila) + " |")
    return lineas


def describir_cambios(cambios: dict) -> list[str]:
    """Explica en lenguaje simple el resultado de ``compare_and_store_snapshot``."""
    if not cambios:
        return ["No se comparó con una extracción anterior."]
    if cambios.get("baseline_created"):
        return [
            "Es la primera extracción de este sitio con esta herramienta: se guardó como "
            "punto de comparación. La próxima vez se te dirá qué cambió."
        ]
    lineas: list[str] = []
    if cambios.get("added_fields"):
        lineas.append("Columnas nuevas: " + ", ".join(cambios["added_fields"]) + ".")
    if cambios.get("missing_fields"):
        lineas.append("Columnas que ya no aparecen: " + ", ".join(cambios["missing_fields"]) + ".")
    for nombre, cambio in (cambios.get("selector_changes") or {}).items():
        etiqueta = "el selector de registros" if nombre == "_item_selector" else f"el selector de «{nombre}»"
        lineas.append(f"Cambió {etiqueta}: antes `{cambio.get('before')}`, ahora `{cambio.get('after')}`.")
    if cambios.get("new_endpoints"):
        lineas.append("Endpoints nuevos: " + ", ".join(cambios["new_endpoints"]) + ".")
    if cambios.get("removed_endpoints"):
        lineas.append("Endpoints que ya no aparecen: " + ", ".join(cambios["removed_endpoints"]) + ".")
    for etiqueta, clave in (("Campos JSON nuevos", "json_structure_added"), ("Campos JSON que desaparecieron", "json_structure_removed")):
        if cambios.get(clave):
            lineas.append(f"{etiqueta}: " + ", ".join(cambios[clave][:10]) + ("…" if len(cambios[clave]) > 10 else "") + ".")
    delta = cambios.get("record_count_delta", 0)
    if delta:
        previo = cambios.get("record_count_previous")
        porcentaje = cambios.get("record_count_percent")
        extra = ""
        if previo is not None:
            extra = f" (antes {previo}" + (f", {porcentaje:+}%" if porcentaje is not None else "") + ")"
        lineas.append(f"Cantidad de registros: {delta:+d} respecto a la vez anterior{extra}.")
    return lineas or ["Sin cambios respecto a la extracción anterior: mismas columnas, selectores y cantidad de registros."]


def _diagnostico_lineas(diag: dict) -> list[str]:
    """Resumen del diagnóstico de inspección en viñetas."""
    if not diag:
        return ["No hay diagnóstico (la inspección no llegó a completarse)."]
    si_no = lambda valor: "sí" if valor else "no"  # noqa: E731
    lineas = [
        f"Respuesta HTTP: {diag.get('status_code', '?')} ({diag.get('content_type', '') or 'tipo desconocido'})",
        f"Título de la página: {diag.get('title') or '(sin título)'}",
        f"Renderizado: {diag.get('rendering', 'desconocido')}",
        "Paginación detectada: " + si_no(diag.get("pagination_detected"))
        + "; botón «cargar más»: " + si_no(diag.get("load_more_detected"))
        + "; scroll infinito: " + si_no(diag.get("infinite_scroll_suspected")),
        "Tablas HTML: " + si_no(diag.get("tables_detected")),
        "CAPTCHA: " + si_no(diag.get("captcha_detected"))
        + "; requiere autenticación: " + si_no(diag.get("authentication_detected"))
        + "; acceso bloqueado: " + si_no(diag.get("blocked")),
    ]
    hints = diag.get("api_hints") or []
    lineas.append(
        "Endpoints de API detectados: " + (", ".join(f"`{h}`" for h in hints[:8]) + ("…" if len(hints) > 8 else "") if hints else "ninguno")
    )
    for clave, valor in diag.items():
        if "robots" in clave.lower():
            lineas.append(f"robots.txt ({clave}): {valor}")
    return lineas


def render_leeme(
    report: RunReport,
    conjuntos: list[ConjuntoDatos] | None = None,
    linaje: list[dict] | None = None,
) -> str:
    """Construye el texto de ``LEEME.md`` a partir del reporte, los conjuntos y el linaje.

    Args:
        report: informe de la ejecución.
        conjuntos: conjuntos limpios (para la vista previa); opcional.
        linaje: filas de linaje por columna (origen y % completo); opcional.

    Returns:
        Documento Markdown en español.
    """
    sitio = dominio_de_url(report.source_url) if report.source_url else "sitio"
    try:
        inicio = datetime.fromisoformat(report.started_at).astimezone()
    except ValueError:
        inicio = datetime.now()
    s: list[str] = [f"# Extracción de {sitio} — {inicio:%Y-%m-%d %H:%M}", ""]
    s += [
        f"- **URL:** {report.source_url}",
        f"- **Método:** {report.method}"
        + (f" (usados: {', '.join(report.methods_used)})" if len(set(report.methods_used)) > 1 else ""),
        f"- **Estado:** {report.estado}",
        f"- **Duración:** {report.duration_seconds:.1f} s",
        f"- **Páginas visitadas:** {report.pages_visited}",
        f"- **ID de ejecución:** `{report.execution_id}`",
    ]
    cambios_metodo = [a for a in report.warnings if "método" in a.lower() or "metodo" in a.lower()]
    for aviso in cambios_metodo:
        s.append(f"- **Cambio de método:** {aviso}")
    if report.error:
        s += ["", f"> **Qué pasó:** {report.error}"]
    s.append("")

    s += ["## Archivos de esta extracción", ""]
    principal_resumen = report.principal()
    if principal_resumen:
        s += [
            f"Todos los archivos llevan el prefijo `{report.etiqueta}_` (el sitio de origen). "
            f"El conjunto principal es **{principal_resumen['nombre']}** "
            f"({principal_resumen['registros']} registros, {len(principal_resumen['columnas'])} columnas): "
            f"{principal_resumen['descripcion']}",
            "",
        ]
    else:
        s += ["En esta ejecución no se guardaron datos; solo quedan el reporte y el registro.", ""]
    if report.files:
        s += _tabla(
            ["Archivo", "Qué es", "Contenido"],
            [[f"`{f['archivo']}`", f.get("tipo", ""), f["contenido"]] for f in report.files],
        )
    s.append("")

    s += ["## Qué se extrajo", ""]
    if report.conjuntos:
        filas = [
            [
                c["archivo"] or "(base de datos)",
                c["descripcion"] + (" **(principal)**" if c["principal"] else ""),
                c["registros"],
                len(c["columnas"]),
            ]
            for c in report.conjuntos
        ]
        s += _tabla(["Archivo", "Contenido", "Registros", "Columnas"], filas)
    else:
        s.append("No se guardaron datos en esta ejecución.")
    s.append("")

    principal = next((c for c in conjuntos or [] if c.principal), None)
    if principal is not None:
        s += [f"## Conjunto principal: {principal.nombre}", "", principal.descripcion, ""]
        por_columna = {f["columna"]: f for f in (linaje or []) if f["conjunto"] == principal.nombre}
        filas = [
            [
                col,
                por_columna.get(col, {}).get("origen", principal.origen_campos.get(col, "")),
                f"{por_columna[col]['porcentaje_completo']}%" if col in por_columna else "",
            ]
            for col in principal.columnas
        ]
        if filas:
            s += _tabla(["Columna", "De dónde sale", "% completo"], filas, limite=80) + [""]
        if principal.registros:
            s += [f"Vista previa (primeras {min(FILAS_VISTA_PREVIA, len(principal.registros))} filas):", ""]
            columnas = principal.columnas
            s += _tabla(
                columnas,
                [[r.get(c) for c in columnas] for r in principal.registros[:FILAS_VISTA_PREVIA]],
                limite=MAX_CELDA_VISTA,
            )
            s.append("")

    calidad = report.quality or {}
    s += ["## Limpieza y calidad", ""]
    if calidad:
        s += [
            f"- Registros encontrados: {calidad.get('registros_encontrados', 0)}",
            f"- Registros guardados: {calidad.get('registros_guardados', 0)}",
            f"- Duplicados eliminados: {calidad.get('duplicados_eliminados', 0)}",
            f"- Registros vacíos eliminados: {calidad.get('vacios_eliminados', 0)}",
            f"- Valores ausentes en campos requeridos: {calidad.get('requeridos_ausentes', 0)}",
        ]
        otros = [c for c in calidad.get("por_conjunto", []) if c["conjunto"] != (principal.nombre if principal else "")]
        if otros:
            s += ["", "Otros conjuntos:", ""] + _tabla(
                ["Conjunto", "Antes", "Después", "Duplicados", "Vacíos"],
                [[c["conjunto"], c["registros_antes"], c["registros_despues"],
                  c["duplicados_eliminados"], c["vacios_eliminados"]] for c in otros],
            )
    else:
        s.append("No hubo limpieza porque no se llegó a extraer datos.")
    s.append("")

    s += ["## Diagnóstico del sitio", ""] + [f"- {linea}" for linea in _diagnostico_lineas(report.diagnostic)] + [""]
    s += ["## Cambios respecto a la extracción anterior", ""] + [f"- {l}" for l in describir_cambios(report.changes)] + [""]
    s += ["## Avisos", ""]
    s += [f"- {a}" for a in report.warnings] or ["Sin avisos."]
    s.append("")

    s += [
        "## Base central",
        "",
        "Esta ejecución también quedó en `../extracciones.sqlite`, la base SQLite que junta todas las "
        "extracciones (tablas `ejecuciones`, `conjuntos`, `registros` y `linaje`; vistas "
        "`v_ultimas_ejecuciones`, `v_registros_principales` y `v_ultima_por_sitio`). Ejemplo:",
        "",
        "```sql",
        "SELECT r.indice, r.datos FROM registros r",
        f"WHERE r.id_ejecucion = '{report.execution_id}' AND r.conjunto = '{(report.principal() or {}).get('nombre', '')}';",
        "```",
        "",
    ]
    n = nombres_salida(report.etiqueta)
    s += [
        "## Cómo leer estos archivos",
        "",
        f"- `{n['excel']}` es la forma más cómoda de revisar los datos: la hoja «resumen» va primero, "
        "después una hoja por conjunto (el principal primero) y al final «linaje». "
        f"Los mismos datos están en `{CARPETA_CSV}/` (un CSV por conjunto, UTF-8 con BOM, abre bien en Excel), "
        f"en `{n['json']}` y en `{n['sqlite']}` (una tabla por conjunto, con columnas numéricas tipadas).",
        f"- `{n['linaje']}` tiene **una fila por columna** de cada conjunto: `conjunto` y `columna` la identifican; "
        "`archivo` dice dónde está guardada; `origen` es el selector CSS, la ruta JSON o la meta etiqueta "
        "de donde salió; `url_origen` y `metodo` indican de dónde y cómo se obtuvo; `fecha_extraccion` cuándo; "
        "`registros_con_valor`, `registros_vacios` y `porcentaje_completo` miden qué tan llena está la columna; "
        "`ejemplo_valor` es el primer valor no vacío; `requerido` indica si era obligatoria; "
        "`transformaciones` lista la limpieza aplicada; `id_ejecucion` identifica esta corrida.",
        f"- `{n['reporte']}` es este mismo informe en formato estructurado para otros programas.",
        f"- `{n['perfil']}` guarda la configuración usada (sin credenciales) para repetir la extracción; "
        f"`{n['log']}` es el registro técnico de esta corrida.",
        "",
    ]
    return "\n".join(s)


def write_leeme(
    report: RunReport,
    carpeta: Path,
    conjuntos: list[ConjuntoDatos] | None = None,
    linaje: list[dict] | None = None,
) -> Path:
    """Escribe ``<sitio>_LEEME.md`` en la carpeta de la ejecución y devuelve su ruta."""
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / nombres_salida(report.etiqueta)["leeme"]
    ruta.write_text(render_leeme(report, conjuntos, linaje), encoding="utf-8")
    return ruta


def registrar_indice(base: Path, report: RunReport, carpeta: Path) -> Path:
    """Añade una fila de esta ejecución a ``indice_extracciones.csv`` (en la carpeta base).

    El archivo se crea con encabezados la primera vez (UTF-8 con BOM para Excel)
    y después solo se agregan filas.

    Returns:
        Ruta del índice.
    """
    base.mkdir(parents=True, exist_ok=True)
    ruta = base / NOMBRE_INDICE
    nuevo = not ruta.exists()
    principal = report.principal() or {}
    try:
        fecha = datetime.fromisoformat(report.started_at).astimezone()
    except ValueError:
        fecha = datetime.now()
    fila = {
        "fecha_hora": f"{fecha:%Y-%m-%d %H:%M:%S}",
        "carpeta": carpeta.name,
        "sitio": dominio_de_url(report.source_url) if report.source_url else "",
        "url": report.source_url,
        "metodo": report.method,
        "estado": report.estado,
        "conjuntos": len(report.conjuntos),
        "registros_principal": principal.get("registros", 0),
        "archivo_principal": (principal.get("archivo") or "(base de datos)").split(" (")[0] if principal else "",
    }
    with ruta.open("w" if nuevo else "a", newline="", encoding="utf-8-sig" if nuevo else "utf-8") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=COLUMNAS_INDICE)
        if nuevo:
            escritor.writeheader()
        escritor.writerow(fila)
    return ruta
