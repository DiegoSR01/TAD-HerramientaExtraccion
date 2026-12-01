"""Pruebas de la extracción de la jerarquía completa del DOM."""

from __future__ import annotations

import csv

import pytest
from bs4 import BeautifulSoup

from smart_scraper.app import run_job
from smart_scraper.config import AcquisitionMethod, ScrapeConfig
from smart_scraper.jerarquia import CAMPOS_DOM, extraer_jerarquia_dom

HTML = """<!doctype html>
<html><head><title>Demo</title><script>var secreto = 1;</script></head>
<body id="principal" class="a b">
  <div>Hola <b>mundo</b><!-- comentario --></div>
  <div data-x="1" style="color:red">Dos</div>
</body></html>"""


def test_un_registro_por_elemento_con_padre_nivel_y_ruta():
    registros = extraer_jerarquia_dom(HTML, "https://demo.example/")
    assert [r["etiqueta"] for r in registros] == ["html", "head", "title", "script", "body", "div", "b", "div"]
    assert all(tuple(r) == CAMPOS_DOM for r in registros)
    por_id = {r["nodo_id"]: r for r in registros}
    negrita = next(r for r in registros if r["etiqueta"] == "b")
    assert por_id[negrita["padre_id"]]["ruta_css"] == "html > body > div:nth-of-type(1)"
    assert negrita["nivel"] == 3
    assert registros[0]["padre_id"] is None and registros[0]["nivel"] == 0
    body = por_id[5]
    assert (body["id"], body["clases"], body["num_hijos"]) == ("principal", "a b", 2)


def test_la_ruta_css_selecciona_exactamente_ese_elemento():
    soup = BeautifulSoup(HTML, "html.parser")
    for registro in extraer_jerarquia_dom(HTML):
        encontrados = soup.select(registro["ruta_css"])
        assert len(encontrados) == 1
        assert encontrados[0].name == registro["etiqueta"]


def test_texto_propio_sin_scripts_ni_comentarios_y_atributos_en_json():
    registros = {r["nodo_id"]: r for r in extraer_jerarquia_dom(HTML)}
    assert registros[4]["texto"] is None  # <script>
    assert registros[6]["texto"] == "Hola"  # sin "mundo" (es del hijo) ni el comentario
    assert registros[8]["atributos"] == '{"data-x": "1", "style": "color:red"}'


def test_respeta_el_limite_y_dom_muy_profundo():
    profundo = "<div>" * 3000 + "fin" + "</div>" * 3000
    registros = extraer_jerarquia_dom(profundo, limite=50)
    assert len(registros) == 50
    assert registros[-1]["nivel"] == 49


def test_no_se_permite_con_api():
    with pytest.raises(ValueError, match="jerarquía DOM"):
        ScrapeConfig(url="https://api.example/x", method=AcquisitionMethod.API,
                     authorized_api=True, extraer_dom=True).validate()


def test_run_job_guarda_la_jerarquia(site, tmp_path):
    config = ScrapeConfig(url=f"{site}/catalogo", method=AcquisitionMethod.REQUESTS, extraer_dom=True)
    outcome = run_job(config, tmp_path)
    report = outcome.report
    assert report.status == "completed"
    assert report.auto_selection == {}  # no se usa la selección automática
    archivo = outcome.carpeta / next(c for c in report.conjuntos if c["principal"])["archivo"]
    with archivo.open(encoding="utf-8-sig", newline="") as handle:
        filas = list(csv.DictReader(handle))
    assert report.records_saved == len(filas) >= 20
    assert set(CAMPOS_DOM) <= set(filas[0])
    assert {"html", "title", "main", "h2", "span", "a"} <= {fila["etiqueta"] for fila in filas}
    hijos = [fila for fila in filas if fila["padre_id"]]
    assert all(fila["padre_id"].isdigit() for fila in hijos)  # enteros, no "4.0"
