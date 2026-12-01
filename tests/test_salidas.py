"""Pruebas de las salidas: carpeta por ejecución con nombre del sitio, todos los formatos siempre,
linaje por columna y LEEME.

Usan el servidor local de ``conftest.py``; no se hacen solicitudes a sitios públicos.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from contextlib import closing
from datetime import datetime

import pandas as pd
import pytest

from smart_scraper.app import RunFailure, run_job
from smart_scraper.config import AcquisitionMethod, FieldRule, ScrapeConfig, config_extraer_todo
from smart_scraper.conjuntos import ConjuntoDatos
from smart_scraper.storage import (
    crear_carpeta_ejecucion, etiqueta_sitio, guardar_datos, nombres_salida, tipo_sqlite,
)
from smart_scraper.transform import COLUMNAS_LINAJE, transformar_conjuntos


def _config(site, **extra):
    return ScrapeConfig(
        url=f"{site}/catalogo", method=AcquisitionMethod.REQUESTS, item_selector="div.card",
        fields=[FieldRule("nombre", "h2.nombre", required=True), FieldRule("precio", "span.precio"),
                FieldRule("enlace", "a", attribute="href")],
        **extra,
    )


def _conjuntos():
    principal = ConjuntoDatos(
        "articulos", "registros_html", "Artículos de la página",
        [{"titulo": "A | B", "precio": "10"}, {"titulo": "C", "precio": None}, {"titulo": "C", "precio": None}],
        origen_campos={"titulo": "h2.t", "precio": "span.p"}, url_origen="https://x.test/",
        selector_registros="div.card", principal=True,
    )
    enlaces = ConjuntoDatos(
        "enlaces", "enlaces", "Enlaces de la página", [{"texto": "Inicio", "url": "/"}],
        origen_campos={"texto": "a", "url": "a::href"}, url_origen="https://x.test/",
    )
    return [principal, enlaces]


# ------------------------------------------------------------------ etiqueta del sitio
@pytest.mark.parametrize("url, esperada", [
    ("https://www.youtube.com/watch?v=1", "youtube"),
    ("https://www.worldbank.org/en/home", "worldbank"),
    ("https://data.worldbank.org/", "worldbank_data"),
    ("https://www.redalyc.org/busqueda", "redalyc"),
    ("https://books.toscrape.com/", "toscrape_books"),
    ("http://127.0.0.1:8765/", "127_0_0_1"),
    ("https://www.inegi.org.mx/", "inegi"),
    ("https://m.facebook.com/x", "facebook"),
    ("https://www.bbc.co.uk/news", "bbc"),
    ("https://datos.gob.mx/busca", "datos"),
    ("https://transparencia.gob.mx/", "transparencia"),
    ("https://www.mercadolibre.com.ar/", "mercadolibre"),
    ("http://localhost:8000/", "localhost"),
    ("", "sitio"),
])
def test_etiqueta_sitio(url, esperada):
    assert etiqueta_sitio(url) == esperada


# ------------------------------------------------------------------ carpeta
def test_carpeta_por_ejecucion_con_sitio_fecha_y_sufijo_si_existe(tmp_path):
    ahora = datetime(2026, 12, 1, 14, 30)
    primera = crear_carpeta_ejecucion(tmp_path, "https://www.redalyc.org/busqueda?q=1", ahora)
    segunda = crear_carpeta_ejecucion(tmp_path, "https://www.redalyc.org/otra", ahora)
    tercera = crear_carpeta_ejecucion(tmp_path, "https://redalyc.org", ahora)
    assert primera.name == "redalyc_2026-12-01_1430"
    assert segunda.name == "redalyc_2026-12-01_1430_2"
    assert tercera.name == "redalyc_2026-12-01_1430_3"
    assert all(carpeta.is_dir() for carpeta in (primera, segunda, tercera))


# ------------------------------------------------------------------ linaje
def test_linaje_por_columna_con_origen_porcentaje_y_conteos():
    resultado = transformar_conjuntos(
        _conjuntos(), [FieldRule("precio", "span.p", required=True)], "https://x.test/", "requests", "id-1"
    )
    assert resultado.calidad["registros_encontrados"] == 3
    assert resultado.calidad["registros_guardados"] == 2
    assert resultado.calidad["duplicados_eliminados"] == 1
    assert resultado.calidad["requeridos_ausentes"] == 1
    assert [c["conjunto"] for c in resultado.calidad["por_conjunto"]] == ["articulos", "enlaces"]
    assert set(resultado.linaje[0]) == set(COLUMNAS_LINAJE)
    por = {(f["conjunto"], f["columna"]): f for f in resultado.linaje}
    precio = por[("articulos", "precio")]
    assert precio["origen"] == "span.p" and precio["porcentaje_completo"] == 50.0
    assert precio["registros_con_valor"] == 1 and precio["registros_vacios"] == 1
    assert precio["requerido"] == "sí" and precio["ejemplo_valor"] == "10"
    assert "eliminar duplicados" in precio["transformaciones"]
    assert por[("enlaces", "url")]["origen"] == "a::href"
    assert por[("enlaces", "url")]["requerido"] == "no"


def test_ejemplo_se_trunca_a_80_caracteres():
    largo = ConjuntoDatos("a", "texto", "d", [{"t": "x" * 200}], principal=True)
    fila = transformar_conjuntos([largo], [], "https://x.test", "requests").linaje[0]
    assert len(fila["ejemplo_valor"]) == 80 and fila["origen"] == "(no documentado)"


# ------------------------------------------------------------------ guardar_datos
def test_guardar_datos_escribe_todos_los_formatos_con_prefijo_del_sitio(tmp_path):
    resultado = transformar_conjuntos(_conjuntos(), [], "https://www.x.test/", "requests", "id-2")
    # El argumento ``formato`` es obsoleto: se acepta y se ignora.
    rutas, plan = guardar_datos(
        tmp_path, resultado.conjuntos, resultado.linaje, "csv", "https://www.x.test/", "requests", "id-2",
        {"sitio": "x"},
    )
    nombres = {ruta.relative_to(tmp_path).as_posix() for ruta in rutas}
    assert nombres == {
        "csv/x_articulos.csv", "csv/x_enlaces.csv", "x_dataset.xlsx", "x_datos.json",
        "x_base_datos.sqlite", "x_linaje.csv",
    }
    with (tmp_path / "csv" / "x_articulos.csv").open(encoding="utf-8-sig") as handle:
        filas = list(csv.DictReader(handle))
    assert list(filas[0]) == ["titulo", "precio"]  # sin columnas uuid
    # el linaje apunta al CSV real
    with (tmp_path / "x_linaje.csv").open(encoding="utf-8-sig") as handle:
        linaje = list(csv.DictReader(handle))
    assert list(linaje[0]) == COLUMNAS_LINAJE
    assert {f["archivo"] for f in linaje if f["conjunto"] == "articulos"} == {plan["articulos"]["archivo"]}
    assert plan["articulos"]["archivo"] == "csv/x_articulos.csv"


def test_excel_tiene_resumen_primero_hoja_por_conjunto_y_linaje_con_formato(tmp_path):
    resultado = transformar_conjuntos(_conjuntos(), [], "https://x.test/", "requests", "id-3")
    guardar_datos(tmp_path, resultado.conjuntos, resultado.linaje, None, "https://x.test/", "requests", "id-3",
                  {"sitio": "x"})
    libro = tmp_path / "x_dataset.xlsx"
    assert pd.ExcelFile(libro).sheet_names == ["resumen", "articulos", "enlaces", "linaje"]
    from openpyxl import load_workbook

    hoja = load_workbook(libro)["articulos"]
    assert hoja["A1"].font.bold and hoja.freeze_panes == "A2" and hoja.auto_filter.ref
    assert 8 <= hoja.column_dimensions["A"].width <= 60
    resumen = pd.read_excel(libro, sheet_name="resumen")
    assert list(resumen.columns) == ["clave", "valor"]
    assert any(str(c).startswith("conjunto: articulos (principal)") for c in resumen["clave"])


def test_sqlite_por_ejecucion_tiene_tablas_tipadas_linaje_ejecucion_y_conjuntos(tmp_path):
    conjuntos = [
        ConjuntoDatos("libros", "registros_html", "Libros", [
            {"titulo": "A", "paginas": "120", "precio": "10.5", "codigo": "007"},
            {"titulo": "B", "paginas": "80", "precio": "7", "codigo": "012"},
        ], principal=True),
    ]
    resultado = transformar_conjuntos(conjuntos, [], "https://x.test/", "requests", "id-4")
    guardar_datos(tmp_path, resultado.conjuntos, resultado.linaje, None, "https://x.test/", "requests", "id-4",
                  {"sitio": "x", "registros_principal": 2})
    with closing(sqlite3.connect(tmp_path / "x_base_datos.sqlite")) as con:
        tablas = {f[0] for f in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tablas == {"libros", "linaje", "ejecucion", "conjuntos"}
        tipos = {f[1]: f[2] for f in con.execute("PRAGMA table_info(libros)")}
        assert tipos == {"titulo": "TEXT", "paginas": "INTEGER", "precio": "REAL", "codigo": "TEXT"}
        assert con.execute("SELECT SUM(paginas) FROM libros").fetchone()[0] == 200
        assert con.execute("SELECT codigo FROM libros ORDER BY codigo").fetchall() == [("007",), ("012",)]
        assert dict(con.execute("SELECT clave, valor FROM ejecucion"))["registros_principal"] == "2"
        assert con.execute("SELECT nombre, principal, registros FROM conjuntos").fetchall() == [("libros", 1, 2)]
        assert con.execute("SELECT COUNT(*) FROM linaje").fetchone()[0] == 4


def test_tipo_sqlite():
    assert tipo_sqlite(["1", "2", None, ""]) == "INTEGER"
    assert tipo_sqlite(["1", "2.5"]) == "REAL"
    assert tipo_sqlite([1, 2.5]) == "REAL"
    assert tipo_sqlite(["007"]) == "TEXT"
    assert tipo_sqlite(["1,000"]) == "TEXT"
    assert tipo_sqlite(["1", "x"]) == "TEXT"
    assert tipo_sqlite([None, ""]) == "TEXT"


def test_json_tiene_la_estructura_documentada(tmp_path):
    resultado = transformar_conjuntos(_conjuntos(), [], "https://www.x.test/", "requests", "id-5")
    guardar_datos(tmp_path, resultado.conjuntos, resultado.linaje, None, "https://www.x.test/", "requests", "id-5")
    datos = json.loads((tmp_path / "x_datos.json").read_text(encoding="utf-8"))
    assert {"sitio", "url", "fecha", "conjuntos"} <= set(datos)
    assert datos["sitio"] == "x" and list(datos["conjuntos"]) == ["articulos", "enlaces"]
    articulos = datos["conjuntos"]["articulos"]
    assert {"descripcion", "tipo", "origen_campos", "registros"} <= set(articulos)
    assert articulos["origen_campos"] == {"titulo": "h2.t", "precio": "span.p"}


def test_nombres_de_hoja_excel_largos_y_repetidos(tmp_path):
    conjuntos = [
        ConjuntoDatos("tabla_" + "x" * 40 + "_uno", "tabla_html", "d", [{"a": 1}], principal=True),
        ConjuntoDatos("tabla_" + "x" * 40 + "_dos", "tabla_html", "d", [{"a": 2}]),
    ]
    resultado = transformar_conjuntos(conjuntos, [], "https://x.test", "requests")
    guardar_datos(tmp_path, resultado.conjuntos, resultado.linaje, None, "https://x.test", "requests", "i")
    hojas = pd.ExcelFile(next(tmp_path.glob("*.xlsx"))).sheet_names
    assert len(hojas) == 4 and all(len(h) <= 31 for h in hojas) and len(set(hojas)) == 4


# ------------------------------------------------------------------ ejecución completa
def test_una_ejecucion_genera_todos_los_formatos_con_nombres_del_sitio(site, tmp_path):
    base = tmp_path / "extracciones"
    outcome = run_job(_config(site), base)
    carpeta = outcome.carpeta
    assert carpeta.parent == base and carpeta.name.startswith("127_0_0_1_")
    n = nombres_salida("127_0_0_1")
    for clave in ("leeme", "excel", "json", "sqlite", "linaje", "reporte", "perfil", "log"):
        assert (carpeta / n[clave]).exists(), n[clave]
    assert (carpeta / "csv" / "127_0_0_1_registros.csv").exists()
    assert (base / "extracciones.sqlite").exists() and (base / "perfiles" / "127.0.0.1.json").exists()
    assert outcome.leeme_path == carpeta / n["leeme"] and outcome.report_path == carpeta / n["reporte"]
    assert outcome.excel_path == carpeta / n["excel"]
    # los archivos nuevos y los viejos no conviven: no existen nombres sin prefijo
    assert not (carpeta / "LEEME.md").exists() and not (carpeta / "linaje.csv").exists()


def test_run_job_acepta_el_argumento_formato_obsoleto_y_lo_ignora(site, tmp_path):
    outcome = run_job(_config(site), tmp_path, "csv")
    assert outcome.excel_path.exists() and (outcome.carpeta / "127_0_0_1_base_datos.sqlite").exists()


def test_leeme_lista_cada_archivo_con_su_explicacion(site, tmp_path):
    outcome = run_job(_config(site), tmp_path)
    leeme = outcome.leeme_path.read_text(encoding="utf-8")
    assert "## Archivos de esta extracción" in leeme and "conjunto principal es **registros**" in leeme
    lista = leeme.split("## Archivos de esta extracción")[1].split("## Qué se extrajo")[0]
    for archivo in sorted(p.relative_to(outcome.carpeta).as_posix()
                          for p in outcome.carpeta.rglob("*") if p.is_file()):
        assert f"`{archivo}`" in lista, archivo
    for etiqueta in ("Datos en Excel", "Base de datos SQLite", "Linaje", "Reporte técnico", "Base central"):
        assert etiqueta in lista, etiqueta


def test_ejecucion_completa_escribe_leeme_reporte_indice_y_log(site, tmp_path):
    base = tmp_path / "extracciones"
    primera = run_job(_config(site), base)
    carpeta = primera.carpeta
    leeme = primera.leeme_path.read_text(encoding="utf-8")
    for seccion in ("# Extracción de 127.0.0.1", "## Qué se extrajo", "## Conjunto principal",
                    "## Limpieza y calidad", "## Diagnóstico del sitio",
                    "## Cambios respecto a la extracción anterior", "## Avisos", "## Cómo leer estos archivos"):
        assert seccion in leeme, seccion
    assert "| Producto 1 |" in leeme and "h2.nombre" in leeme  # vista previa y origen
    assert "100.0%" in leeme and "primera extracción" in leeme

    reporte = json.loads(primera.report_path.read_text(encoding="utf-8"))
    assert {"id_ejecucion", "url", "sitio", "etiqueta", "metodo", "estado", "inicio", "fin",
            "duracion_segundos", "paginas_visitadas", "conjuntos", "calidad", "diagnostico", "cambios",
            "avisos", "error", "archivos", "archivos_clave"} <= set(reporte)
    assert reporte["estado"] == "completada" and reporte["sitio"] == "127.0.0.1"
    assert reporte["archivos_clave"]["excel"] == "127_0_0_1_dataset.xlsx"
    principal = reporte["conjuntos"][0]
    assert principal["principal"] and principal["registros"] == 4
    assert principal["archivo"] == "csv/127_0_0_1_registros.csv"
    assert principal["columnas"] == ["nombre", "precio", "enlace"]

    segunda = run_job(_config(site), base)
    assert segunda.carpeta != carpeta
    with (base / "indice_extracciones.csv").open(encoding="utf-8-sig", newline="") as handle:
        filas = list(csv.DictReader(handle))
    assert [f["carpeta"] for f in filas] == [carpeta.name, segunda.carpeta.name]
    assert list(filas[0]) == ["fecha_hora", "carpeta", "sitio", "url", "metodo", "estado",
                              "conjuntos", "registros_principal", "archivo_principal"]
    assert filas[0]["estado"] == "completada" and filas[0]["registros_principal"] == "4"
    assert filas[0]["archivo_principal"] == "csv/127_0_0_1_registros.csv"
    assert "Sin cambios" in segunda.leeme_path.read_text(encoding="utf-8")
    assert (base / ".historial_cambios.sqlite3").exists()


def test_excel_de_una_ejecucion_tiene_resumen_conjuntos_y_linaje(site, tmp_path):
    outcome = run_job(_config(site), tmp_path)
    libro = outcome.excel_path
    hojas = pd.ExcelFile(libro).sheet_names
    assert hojas[0] == "resumen" and hojas[1] == "registros" and hojas[-1] == "linaje"
    linaje = pd.read_excel(libro, sheet_name="linaje")
    assert list(linaje.columns) == COLUMNAS_LINAJE
    del_principal = linaje[linaje["conjunto"] == "registros"]
    assert set(del_principal["origen"]) == {"h2.nombre", "span.precio", "a::href"}


def test_config_extraer_todo_usa_los_valores_automaticos():
    config = config_extraer_todo("https://x.test/")
    assert config.method == AcquisitionMethod.AUTO and not config.fields and not config.item_selector
    assert (config.max_pages, config.max_records, config.delay_seconds, config.timeout_seconds) == (5, 1000, 1.5, 20)
    assert config.scroll_steps == 0
    assert config_extraer_todo("https://x.test/", AcquisitionMethod.SELENIUM).scroll_steps == 3
    with pytest.raises(ValueError):
        config_extraer_todo("ftp://x.test/")
    with pytest.raises(ValueError, match="autorizado"):
        config_extraer_todo("https://x.test/api", AcquisitionMethod.API)


def test_sin_campos_se_sigue_la_paginacion_detectada(site, tmp_path):
    config = config_extraer_todo(f"{site}/catalogo", AcquisitionMethod.REQUESTS)
    config.delay_seconds = 1
    outcome = run_job(config, tmp_path)
    assert outcome.report.pages_visited == 2


def test_ejecucion_bloqueada_escribe_leeme_y_reporte(site, tmp_path):
    with pytest.raises(RunFailure) as error:
        run_job(ScrapeConfig(f"{site}/captcha", method=AcquisitionMethod.REQUESTS), tmp_path)
    outcome = error.value.outcome
    leeme = outcome.leeme_path.read_text(encoding="utf-8")
    assert "CAPTCHA" in leeme and "bloqueada" in leeme and "No se guardaron datos" in leeme
    reporte = json.loads(outcome.report_path.read_text(encoding="utf-8"))
    assert reporte["estado"] == "bloqueada" and "CAPTCHA" in reporte["error"]
    assert reporte["conjuntos"] == []
    assert not outcome.excel_path.exists()
    with (tmp_path / "indice_extracciones.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert list(csv.DictReader(handle))[0]["estado"] == "bloqueada"


def test_bases_externas_solo_se_usan_si_la_variable_esta_definida(monkeypatch):
    from smart_scraper import storage

    llamadas = []
    monkeypatch.setattr(storage, "_save_postgres", lambda *a: llamadas.append("pg"))
    monkeypatch.setattr(storage, "_save_mongodb", lambda *a: (_ for _ in ()).throw(RuntimeError("sin conexión")))
    monkeypatch.delenv("SCRAPER_POSTGRES_DSN", raising=False)
    monkeypatch.delenv("SCRAPER_MONGODB_URI", raising=False)
    assert storage.guardar_en_bases_externas(_conjuntos(), [], "https://x.test", "requests", "i") == ([], [])
    assert llamadas == []  # sin variables: se omite en silencio
    monkeypatch.setenv("SCRAPER_POSTGRES_DSN", "postgresql://prueba")
    monkeypatch.setenv("SCRAPER_MONGODB_URI", "mongodb://prueba")
    guardados, avisos = storage.guardar_en_bases_externas(_conjuntos(), [], "https://x.test", "requests", "i")
    assert guardados == ["PostgreSQL"] and llamadas == ["pg"]
    assert len(avisos) == 1 and "MongoDB" in avisos[0] and "sin conexión" in avisos[0]
