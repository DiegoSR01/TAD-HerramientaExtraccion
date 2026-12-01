"""Orquestación del flujo completo de una ejecución de scraping.

Rol en la arquitectura: capa coordinadora que une los siete módulos. Ejecuta
en orden inspección (``inspector``), adquisición (``extractor``), transformación
(``transform``), almacenamiento (``storage``) y monitoreo (``monitoring``),
guarda cada ejecución en su propia carpeta autodescriptiva (``<sitio>_<fecha>_<hhmm>``)
con **todos** los formatos (CSV, Excel, JSON, SQLite, linaje) y registra siempre un
reporte (``<sitio>_LEEME.md`` y ``<sitio>_reporte.json``), incluso cuando la ejecución
falla o es bloqueada por una restricción de acceso (CAPTCHA, 401, 403, 429).

El flujo se informa en nueve pasos mediante un callback opcional ``progress``
(ver ``STEP_TITLES``), pensado para mostrar el avance en la interfaz gráfica.
"""

from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .config import AcquisitionMethod, FieldRule, ScrapeConfig, format_field_rules, save_profile
from .base_central import NOMBRE_BASE_CENTRAL, registrar_en_base_central
from .conjuntos import ConjuntoDatos
from .estrategia import classify_scenario
from .extractor import AccessRestrictionError, captcha_atendible, scrape
from .inspector import InspectedPage, InspectionError, inspect_url
from .intervencion import CanalIntervencion, IntervencionHumana
from .jerarquia import MAX_NODOS_DOM
from .monitoring import (
    RunReport, abrir_log_ejecucion, cerrar_log_ejecucion, describir_archivos, registrar_indice,
    write_leeme, write_report,
)
from .selection import parse_json_body
from .storage import (
    CARPETA_PERFILES, NOMBRE_HISTORIAL, compare_and_store_snapshot, crear_carpeta_ejecucion,
    dominio_de_url, etiqueta_sitio, guardar_datos, guardar_en_bases_externas,
    json_structure_signature, nombres_salida,
)
from .transform import transformar_conjuntos

# Callback de progreso: progress(paso, total, titulo, detalle, estado)
# con estado en {"running", "done", "error", "blocked"}.
ProgressCallback = Callable[[int, int, str, str, str], None]

STEP_TITLES = [
    "Ingreso de URL y validación",
    "Diagnóstico automatizado",
    "Presentación de resultados",
    "Selección de datos",
    "Configuración de extracción",
    "Ejecución del motor",
    "Limpieza y validación",
    "Almacenamiento",
    "Reporte final",
]
TOTAL_STEPS = len(STEP_TITLES)


def _emit(progress: ProgressCallback | None, step: int, detail: str, status: str) -> None:
    """Notifica un evento de progreso; un fallo del callback nunca rompe la ejecución.

    Args:
        progress: callback opcional (``None`` no hace nada).
        step: número de paso (1 a 9).
        detail: texto descriptivo del evento.
        status: "running", "done", "error" o "blocked".
    """
    if progress is None:
        return
    try:
        progress(step, TOTAL_STEPS, STEP_TITLES[step - 1], detail, status)
    except Exception:  # la interfaz no debe interrumpir el scraping
        pass


@dataclass
class RunOutcome:
    """Resultado de una ejecución terminada.

    Atributos:
        report: informe de ejecución (estado, conteos, avisos, archivos).
        diagnostic: diagnóstico de la inspección en forma de diccionario.
        report_path: ruta de ``<sitio>_reporte.json`` dentro de la carpeta de la ejecución.
        carpeta: carpeta de la ejecución (``<base>/<sitio>_<fecha>_<hhmm>``).
    """
    report: RunReport
    diagnostic: dict
    report_path: Path
    carpeta: Path | None = None

    def _ruta(self, clave: str) -> Path | None:
        """Ruta de un archivo clave de la carpeta (``None`` sin carpeta)."""
        return self.carpeta / nombres_salida(self.report.etiqueta)[clave] if self.carpeta else None

    @property
    def leeme_path(self) -> Path | None:
        """Ruta de ``<sitio>_LEEME.md`` (el reporte legible), o ``None`` sin carpeta."""
        return self._ruta("leeme")

    @property
    def excel_path(self) -> Path | None:
        """Ruta de ``<sitio>_dataset.xlsx`` (puede no existir si la ejecución no guardó datos)."""
        return self._ruta("excel")

    @property
    def base_central_path(self) -> Path | None:
        """Ruta de la base central ``extracciones.sqlite`` (en la carpeta base)."""
        return self.carpeta.parent / NOMBRE_BASE_CENTRAL if self.carpeta else None


class RunFailure(RuntimeError):
    """Error de ejecución que conserva el resultado parcial.

    Se lanza cuando ``run_job`` no pudo completarse; el atributo ``outcome``
    permite a la interfaz mostrar el informe con el error registrado.
    """
    def __init__(self, message: str, outcome: RunOutcome):
        """Crea el error.

        Args:
            message: descripción del fallo.
            outcome: resultado (con informe fallido) asociado a la ejecución.
        """
        super().__init__(message)
        self.outcome = outcome


def _announce_inspection(
    page: InspectedPage, progress: ProgressCallback | None, reused: bool = False,
    atendible: bool = False,
) -> None:
    """Emite los pasos 2 y 3 (diagnóstico y escenario detectado) de una inspección.

    Si el sitio restringe el acceso, el paso 3 se emite con estado "blocked",
    salvo que el bloqueo sea un CAPTCHA que se atenderá con intervención humana.

    Args:
        page: página ya inspeccionada.
        progress: callback de progreso opcional.
        reused: ``True`` si la inspección se reutilizó sin nueva solicitud.
        atendible: ``True`` si el CAPTCHA se resolverá a mano en el navegador.
    """
    report = page.report
    origin = "inspección previa reutilizada" if reused else "solicitud GET acotada"
    _emit(progress, 2, f"HTTP {report.status_code} ({origin}); {report.rendering}", "done")
    scenario = classify_scenario(report, intervencion_humana=atendible)
    detail = f"{scenario.summary()}\n{scenario.reason}"
    if report.blocked and atendible:
        _emit(progress, 3, detail, "done")
    elif report.blocked:
        reasons = "; ".join(report.warnings) or "El servidor restringió el acceso."
        _emit(progress, 3, f"{detail}\nIncidencia: {reasons}", "blocked")
    else:
        _emit(progress, 3, detail, "done")


def diagnose_config(
    config: ScrapeConfig,
    progress: ProgressCallback | None = None,
    intervencion_disponible: bool = False,
) -> InspectedPage:
    """Valida la configuración e inspecciona la URL con una sola solicitud GET.

    Si se entrega ``progress`` emite los pasos 1 a 3 del flujo.

    Args:
        config: configuración de scraping.
        progress: callback de progreso opcional.
        intervencion_disponible: ``True`` si hay una interfaz que atenderá el
            CAPTCHA a mano (la GUI); entonces el paso 3 anuncia la pausa en vez
            de "detener" cuando el método es Selenium/Playwright.

    Returns:
        Página inspeccionada con su informe de diagnóstico.

    Raises:
        ValueError: si la configuración no es válida.
        InspectionError: si la solicitud falla o la respuesta excede el límite.
    """
    _emit(progress, 1, f"Validando configuración de {config.url}", "running")
    try:
        config.validate()
    except Exception as exc:
        _emit(progress, 1, str(exc), "error")
        raise
    _emit(progress, 1, f"URL válida: {config.url}", "done")
    _emit(progress, 2, "Inspeccionando la URL (una sola solicitud GET)...", "running")
    try:
        page = inspect_url(config.url, config.timeout_seconds, config.headers)
    except Exception as exc:
        _emit(progress, 2, str(exc), "error")
        raise
    atendible = captcha_atendible(page.report, config.method, intervencion_disponible)
    _announce_inspection(page, progress, atendible=atendible)
    return page


def _regla_origen(regla: FieldRule) -> str:
    """Origen documentado de un campo: selector/ruta más ``::atributo`` si lo hay."""
    return regla.selector + (f"::{regla.attribute}" if regla.attribute else "")


def _conjuntos_del_motor(acquisition, config: ScrapeConfig) -> list[ConjuntoDatos]:
    """Conjuntos de datos de la adquisición, con exactamente uno principal.

    Si el motor no entrega ``conjuntos`` (versión anterior o vacío) se construye
    un único conjunto principal ``registros`` con los registros y los campos de
    la configuración.
    """
    conjuntos = list(getattr(acquisition, "conjuntos", None) or [])
    if not conjuntos:
        if config.extraer_dom:
            tipo, descripcion = "dom", "Jerarquía DOM de la página (un registro por elemento)"
        elif config.method == AcquisitionMethod.API:
            tipo, descripcion = "api_json", "Registros de la respuesta JSON de la API"
        else:
            tipo, descripcion = "registros_html", "Registros extraídos de la página con los selectores indicados"
        conjuntos = [
            ConjuntoDatos(
                nombre="registros",
                tipo=tipo,
                descripcion=descripcion,
                registros=list(acquisition.records),
                origen_campos={regla.name: _regla_origen(regla) for regla in config.fields},
                url_origen=config.url,
                selector_registros=config.json_records_path or config.item_selector,
                principal=True,
            )
        ]
    principales = [c for c in conjuntos if c.principal]
    elegido = principales[0] if principales else conjuntos[0]
    return [replace(c, principal=c is elegido) for c in conjuntos]


def run_job(
    config: ScrapeConfig,
    output_directory: Path,
    format_name: str | None = None,
    inspected_page: InspectedPage | None = None,
    progress: ProgressCallback | None = None,
    canal_captcha: CanalIntervencion | None = None,
) -> RunOutcome:
    """Ejecuta una tarea acotada; registra incluso los errores y restricciones.

    Flujo: validar, crear la carpeta de la ejecución, inspeccionar (o reutilizar
    ``inspected_page``), detenerse si el sitio restringe el acceso
    (401/403/429/CAPTCHA), adquirir, limpiar cada conjunto de datos, guardar
    resultados en **todos** los formatos (CSV, Excel, JSON, SQLite y linaje), el
    perfil, la base central, comparar con la ejecución anterior y escribir
    ``<sitio>_LEEME.md`` y ``<sitio>_reporte.json``. Cualquier excepción se registra en el
    reporte (que se escribe igualmente) antes de relanzarse como ``RunFailure``.

    Args:
        config: configuración de scraping (se valida al inicio).
        output_directory: carpeta base de extracciones; dentro se crea una
            carpeta por ejecución (``<sitio>_<fecha>_<hhmm>``).
        format_name: obsoleto; se ignora. Siempre se generan todos los formatos.
            (PostgreSQL/MongoDB se usan además solo si ``SCRAPER_POSTGRES_DSN`` /
            ``SCRAPER_MONGODB_URI`` están definidas.)
        inspected_page: inspección previa reutilizable para evitar otra solicitud.
        progress: callback opcional ``progress(paso, total, titulo, detalle, estado)``
            que recibe los 9 pasos del flujo (estado: running, done, error o
            blocked). Sus excepciones se ignoran.
        canal_captcha: canal hacia la interfaz para resolver CAPTCHA a mano.
            Solo se usa con Selenium/Playwright; sin canal (o con Requests/API)
            un CAPTCHA detiene la ejecución como antes.

    Returns:
        ``RunOutcome`` con el informe, el diagnóstico, la carpeta de la
        ejecución y la ruta de ``reporte.json``. Si el usuario canceló ante un
        CAPTCHA, el estado es "cancelled" y se guardó lo extraído hasta ese momento.

    Raises:
        ValueError: si la configuración inicial no es válida.
        RunFailure: si la ejecución falló o fue bloqueada; contiene el informe.
    """
    _emit(progress, 1, f"Validando configuración de {config.url}", "running")
    try:
        config.validate()
    except Exception as exc:
        _emit(progress, 1, str(exc), "error")
        raise
    _emit(progress, 1, f"URL válida: {config.url}", "done")
    base = Path(output_directory)
    carpeta = crear_carpeta_ejecucion(base, config.url)
    etiqueta = etiqueta_sitio(config.url)
    nombres = nombres_salida(etiqueta)
    log_handler = abrir_log_ejecucion(carpeta, nombres["log"])
    logger = logging.getLogger("smart_scraper")
    inicio = time.monotonic()
    report = RunReport(source_url=config.url, method=config.method.value, folder=str(carpeta))
    diagnostic: dict = {}
    conjuntos_limpios: list[ConjuntoDatos] = []
    linaje: list[dict] = []
    intervencion = None
    if canal_captcha is not None:
        intervencion = IntervencionHumana(
            canal_captcha, config.captcha_timeout_seconds, logger,
            notificar=lambda texto, estado: _emit(progress, 6, texto, estado),
        )
    step = 2  # paso en curso, para informar en qué etapa ocurrió un error
    incident_reported = False
    plan: dict[str, dict[str, str]] = {}
    try:
        logger.info("Ejecución %s de %s (método %s) en %s",
                    report.execution_id, config.url, config.method.value, carpeta)
        if inspected_page is not None:
            page = inspected_page
        else:
            _emit(progress, 2, "Inspeccionando la URL (una sola solicitud GET)...", "running")
            page = inspect_url(config.url, config.timeout_seconds, config.headers)
        atendible = captcha_atendible(page.report, config.method, intervencion is not None)
        _announce_inspection(page, progress, reused=inspected_page is not None, atendible=atendible)
        step = 3
        diagnostic = page.report.to_dict()
        report.diagnostic = diagnostic
        report.warnings.extend(page.report.warnings)
        if page.report.blocked and not atendible:
            incident_reported = True  # ya se emitió "blocked" en el paso 3
            raise AccessRestrictionError(
                "; ".join(page.report.warnings) or "El servidor restringió el acceso."
            )
        step = 4
        automatico = config.method != AcquisitionMethod.API and not config.fields
        if config.extraer_dom:
            _emit(
                progress, 4,
                "Jerarquía DOM completa: un registro por elemento (nodo, padre, nivel, "
                "etiqueta, ruta CSS, atributos y texto propio).",
                "done",
            )
        elif automatico:
            _emit(
                progress, 4,
                "Selección automática: se detectarán registros, campos y paginación "
                "al cargar la primera página.",
                "done",
            )
        else:
            names = ", ".join(rule.name for rule in config.fields)
            where = config.json_records_path or config.item_selector or "página completa"
            _emit(progress, 4, f"Registros: {where}\nCampos: {names}", "done")
        step = 5
        _emit(
            progress, 5,
            f"Método {config.method.value}; máx. "
            + (f"{MAX_NODOS_DOM} elementos por página, " if config.extraer_dom
               else f"{config.max_records} registros, ")
            + f"{config.max_pages} página(s), pausa {config.delay_seconds}s",
            "done",
        )
        step = 6
        _emit(progress, 6, "Ejecutando el motor de extracción...", "running")

        def on_page(number: int, url: str, total: int) -> None:
            _emit(progress, 6, f"Página {number} visitada: {url}\n{total} registros acumulados", "running")

        def on_detect(estructura) -> None:
            if estructura is None:
                texto = (
                    "Selección automática: no se encontró un grupo repetido; "
                    "se usarán tablas o encabezados."
                )
            else:
                texto = f"{estructura.resumen()}\n{format_field_rules(estructura.fields)}"
            logger.info(texto.replace("\n", " | "))
            _emit(progress, 6, texto, "running")

        acquisition = scrape(
            config, page, on_page=on_page, intervencion=intervencion, on_detect=on_detect,
        )
        if acquisition.estructura is not None:
            config = acquisition.estructura.aplicar(config)  # perfil y linaje con lo detectado
            report.auto_selection = acquisition.estructura.to_dict()
            report.warnings.append(
                "Selectores detectados automáticamente; quedan en el perfil guardado para revisarlos."
            )
        report.warnings.extend(getattr(acquisition, "avisos", None) or [])
        report.methods_used = list(getattr(acquisition, "methods_used", None) or [])
        if {"selenium", "playwright"} & set(report.methods_used):
            # Con navegador sí se inspeccionó el tráfico: el aviso de la inspección inicial ya no aplica.
            report.warnings = [
                aviso for aviso in report.warnings
                if "no se inspeccionó el tráfico del navegador" not in aviso
            ]
        report.skipped_urls = list(acquisition.skipped_urls)
        if acquisition.skipped_urls:
            report.warnings.append(
                f"{len(acquisition.skipped_urls)} página(s) omitida(s) por CAPTCHA: "
                + ", ".join(acquisition.skipped_urls)
            )
        if acquisition.cancelled:
            report.warnings.append(
                "Extracción cancelada por el usuario ante un CAPTCHA; se guardó lo extraído hasta ese momento."
            )
            _emit(
                progress, 6,
                f"Cancelada por el usuario: {acquisition.pages_visited} página(s), "
                f"{len(acquisition.records)} registros crudos (se guardarán)",
                "blocked",
            )
        else:
            _emit(
                progress, 6,
                f"{acquisition.pages_visited} página(s) visitada(s); {len(acquisition.records)} registros crudos",
                "done",
            )
        step = 7
        _emit(progress, 7, "Limpiando, normalizando y validando registros...", "running")
        crudos = _conjuntos_del_motor(acquisition, config)
        limpieza = transformar_conjuntos(
            crudos, config.fields, config.url, config.method.value, report.execution_id,
        )
        report.execution_id = limpieza.id_ejecucion
        linaje = limpieza.linaje
        report.quality = limpieza.calidad
        report.records_found = limpieza.calidad["registros_encontrados"]
        report.records_saved = limpieza.calidad["registros_guardados"]
        report.invalid_fields = limpieza.calidad["requeridos_ausentes"]
        # Los conjuntos secundarios vacíos no generan archivo; el principal siempre se guarda.
        conjuntos_limpios = [c for c in limpieza.conjuntos if c.principal or c.registros]
        principal = next(c for c in conjuntos_limpios if c.principal)
        if not principal.registros:
            report.warnings.append(
                "No se seleccionaron registros; verifica los selectores y el contenido de la respuesta."
            )
        if report.invalid_fields:
            report.warnings.append(
                f"Se detectaron {report.invalid_fields} valores ausentes en campos requeridos."
            )
        report.pages_visited = acquisition.pages_visited
        if config.extraer_dom and any(
            sum(1 for registro in acquisition.records if registro.get("url") == url) >= MAX_NODOS_DOM
            for url in {registro.get("url") for registro in acquisition.records}
        ):
            report.warnings.append(
                f"La página tiene más de {MAX_NODOS_DOM} elementos; se guardaron los primeros {MAX_NODOS_DOM}."
            )
        _emit(
            progress, 7,
            f"{len(conjuntos_limpios)} conjunto(s) de datos; principal «{principal.nombre}»: "
            f"{report.records_saved} registros válidos de {report.records_found}; "
            f"{report.invalid_fields} valores requeridos ausentes",
            "done",
        )
        step = 8
        _emit(progress, 8, f"Guardando CSV, Excel, JSON, SQLite y linaje en {carpeta}...", "running")
        resumen = {
            "sitio": etiqueta, "dominio": dominio_de_url(config.url), "url": config.url,
            "fecha": datetime.now().strftime("%Y-%m-%d %H:%M"), "metodo": config.method.value,
            "id_ejecucion": report.execution_id, "paginas_visitadas": acquisition.pages_visited,
            "conjunto_principal": principal.nombre, "registros_principal": report.records_saved,
            "carpeta": carpeta.name,
        }
        rutas, plan = guardar_datos(
            carpeta, conjuntos_limpios, linaje, None, config.url,
            config.method.value, report.execution_id, resumen,
        )
        report.output_paths.extend(str(ruta) for ruta in rutas)
        report.bases_externas, avisos_externos = guardar_en_bases_externas(
            conjuntos_limpios, linaje, config.url, config.method.value, report.execution_id,
        )
        report.warnings.extend(avisos_externos)
        report.conjuntos = [
            {
                "nombre": c.nombre,
                "tipo": c.tipo,
                "descripcion": c.descripcion,
                "archivo": plan[c.nombre]["detalle"],
                "registros": len(c.registros),
                "columnas": c.columnas,
                "principal": c.principal,
            }
            for c in sorted(conjuntos_limpios, key=lambda c: not c.principal)
        ]
        perfil = save_profile(config, base / CARPETA_PERFILES)
        perfil_local = carpeta / nombres["perfil"]
        shutil.copyfile(perfil, perfil_local)
        report.output_paths.append(str(perfil_local))
        if config.fields:
            selectors = {rule.name: _regla_origen(rule) for rule in config.fields}
        else:
            selectors = dict(principal.origen_campos)
        selectors["_item_selector"] = (
            config.json_records_path or config.item_selector or principal.selector_registros
        )
        structure = None
        if config.method.value == "api":
            try:
                structure = json_structure_signature(parse_json_body(page.body, page.encoding))
            except (ValueError, UnicodeDecodeError):
                structure = None
        if structure is None:
            structure = json_structure_signature(principal.registros)
        report.changes = compare_and_store_snapshot(
            base / NOMBRE_HISTORIAL, report.execution_id, principal.registros,
            page.report.api_hints, config.url, selectors=selectors, json_structure=structure,
        )
        if report.changes.get("baseline_created"):
            change_text = "línea base de cambios creada para este sitio"
        elif report.changes.get("changes_detected"):
            change_text = "cambios detectados respecto a la ejecución anterior"
        else:
            change_text = "sin cambios respecto a la ejecución anterior"
        _emit(
            progress, 8,
            f"Carpeta de la extracción: {carpeta}\n{len(rutas)} archivo(s) de datos (CSV, Excel, JSON, SQLite) "
            f"y linaje; {change_text}",
            "done",
        )
        report.status = "cancelled" if acquisition.cancelled else "completed"
        logger.info(
            "Ejecución %s %s: %s registros, método %s",
            report.execution_id,
            "cancelada por el usuario" if acquisition.cancelled else "completada",
            report.records_saved,
            report.method,
        )
    except Exception as exc:
        report.status = "failed"
        report.error = str(exc)
        logger.error("Ejecución %s fallida: %s", report.execution_id, exc)
        if not incident_reported:
            blocked = isinstance(exc, AccessRestrictionError)
            _emit(progress, step, str(exc), "blocked" if blocked else "error")
    if intervencion is not None:
        report.captcha_events = list(intervencion.eventos)
    report_path = carpeta / nombres["reporte"]
    leeme_path = carpeta / nombres["leeme"]
    _emit(progress, 9, f"Generando informe final ({leeme_path.name} y {report_path.name})...", "running")
    report.files = describir_archivos(
        etiqueta, plan, sorted(conjuntos_limpios, key=lambda c: not c.principal),
        con_datos=bool(plan), bases_externas=report.bases_externas,
    )
    report.output_paths += [str(report_path), str(leeme_path), str(carpeta / nombres["log"])]
    report.finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report.duration_seconds = round(time.monotonic() - inicio, 2)
    try:
        try:
            registrar_en_base_central(base, report, carpeta, conjuntos_limpios, linaje)
            logger.info("Ejecución agregada a la base central %s", base / NOMBRE_BASE_CENTRAL)
        except Exception as exc:  # la base central nunca debe romper la ejecución
            report.warnings.append(f"No se pudo agregar la ejecución a la base central: {exc}")
            logger.warning("Base central: %s", exc)
        write_leeme(report, carpeta, conjuntos_limpios, linaje)
        write_report(report, carpeta)
        registrar_indice(base, report, carpeta)
    finally:
        cerrar_log_ejecucion(log_handler)
    _emit(
        progress, 9,
        f"Estado: {report.estado}; carpeta: {carpeta}\nLEEME: {leeme_path}",
        "done" if report.status in {"completed", "cancelled"} else "error",
    )
    outcome = RunOutcome(report, diagnostic, report_path, carpeta)
    if report.status not in {"completed", "cancelled"}:
        raise RunFailure(report.error or "La ejecución no pudo completarse.", outcome)
    return outcome


def load_profile_for_url(directory: Path, url: str) -> ScrapeConfig | None:
    """Carga el perfil guardado para el host de ``url``.

    Se importa ``load_profile`` de forma diferida. El perfil nunca incluye
    encabezados ni autorización API, que deben ingresarse de nuevo.

    Args:
        directory: carpeta de perfiles.
        url: URL cuyo host identifica el perfil.

    Returns:
        Configuración reconstruida, o ``None`` si no hay perfil.
    """
    from .config import load_profile

    return load_profile(directory, url)
