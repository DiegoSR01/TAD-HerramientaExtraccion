"""Pruebas de la base central ``extracciones.sqlite`` (todas las ejecuciones juntas).

Usan el servidor local de ``conftest.py``; no se hacen solicitudes a sitios públicos.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from smart_scraper.app import RunFailure, run_job
from smart_scraper.base_central import NOMBRE_BASE_CENTRAL, leer_conjunto
from smart_scraper.config import AcquisitionMethod, FieldRule, ScrapeConfig


def _config(site):
    return ScrapeConfig(
        url=f"{site}/catalogo", method=AcquisitionMethod.REQUESTS, item_selector="div.card",
        fields=[FieldRule("nombre", "h2.nombre", required=True), FieldRule("precio", "span.precio")],
    )


def _consulta(base, sql, *params):
    with closing(sqlite3.connect(base / NOMBRE_BASE_CENTRAL)) as conexion:
        return conexion.execute(sql, params).fetchall()


@pytest.mark.parametrize("formato", ["csv", "excel", "json"])
def test_toda_ejecucion_queda_en_la_base_central_sin_importar_el_formato(site, tmp_path, formato):
    outcome = run_job(_config(site), tmp_path, formato)
    rep = outcome.report
    filas = _consulta(tmp_path, "SELECT sitio, estado, carpeta, conjunto_principal, registros_principal "
                                "FROM ejecuciones WHERE id_ejecucion = ?", rep.execution_id)
    assert filas == [("127.0.0.1", "completada", outcome.carpeta.name, "registros", rep.records_saved)]
    conjuntos = dict(_consulta(tmp_path, "SELECT nombre, registros FROM conjuntos WHERE id_ejecucion = ?",
                               rep.execution_id))
    assert conjuntos["registros"] == rep.records_saved
    total = _consulta(tmp_path, "SELECT COUNT(*) FROM registros WHERE id_ejecucion = ?", rep.execution_id)[0][0]
    assert total == sum(conjuntos.values())
    origenes = dict(_consulta(tmp_path, "SELECT columna, origen FROM linaje WHERE id_ejecucion = ? "
                                        "AND conjunto = 'registros'", rep.execution_id))
    assert origenes["nombre"].startswith("h2.nombre")
    assert "Base central" in outcome.leeme_path.read_text(encoding="utf-8")


def test_vistas_y_json_extract_sobre_varias_ejecuciones(site, tmp_path):
    primera = run_job(_config(site), tmp_path, "csv")
    segunda = run_job(_config(site), tmp_path, "csv")
    assert len(_consulta(tmp_path, "SELECT * FROM v_ultimas_ejecuciones")) == 2
    assert _consulta(tmp_path, "SELECT id_ejecucion FROM v_ultima_por_sitio")[0][0] in {
        primera.report.execution_id, segunda.report.execution_id}
    nombres = _consulta(
        tmp_path, "SELECT json_extract(datos, '$.nombre') FROM v_registros_principales "
                  "WHERE id_ejecucion = ? ORDER BY indice", primera.report.execution_id)
    assert [n for (n,) in nombres] and all(n for (n,) in nombres)
    frame = leer_conjunto(tmp_path, primera.report.execution_id, "registros")
    assert list(frame.columns)[:2] == ["nombre", "precio"]
    assert len(frame) == primera.report.records_saved


def test_ejecucion_bloqueada_tambien_se_registra(site, tmp_path):
    with pytest.raises(RunFailure) as error:
        run_job(ScrapeConfig(f"{site}/captcha", method=AcquisitionMethod.REQUESTS), tmp_path)
    rep = error.value.outcome.report
    estado, avisos = _consulta(tmp_path, "SELECT estado, avisos FROM ejecuciones WHERE id_ejecucion = ?",
                               rep.execution_id)[0]
    assert estado == "bloqueada"
    assert isinstance(json.loads(avisos), list)
    assert _consulta(tmp_path, "SELECT COUNT(*) FROM registros")[0][0] == 0
