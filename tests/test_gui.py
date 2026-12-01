"""Prueba de humo de la interfaz mínima: URL, tipo de extracción y un botón.

Se omite si no hay pantalla disponible (``tk.TclError``).
"""

from __future__ import annotations

import time
from types import SimpleNamespace
import tkinter as tk
from unittest.mock import patch

import pytest

from smart_scraper import gui
from smart_scraper.config import AcquisitionMethod


@pytest.fixture()
def ventana(tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("No hay pantalla para Tkinter")
    root.withdraw()
    win = gui.ScraperWindow(root)
    win.output_directory = tmp_path
    yield win
    try:
        root.destroy()
    except tk.TclError:
        pass


def test_la_ventana_solo_muestra_url_tipo_y_boton(ventana):
    ventana.root.update()
    assert str(ventana.run_button.cget("text")) == "Extraer todo"
    # (la ventana está oculta: se usa el gestor de geometría en lugar de winfo_ismapped)
    assert all(w.winfo_manager() for w in (ventana.url, ventana.method, ventana.run_button))
    assert ventana.url.bind("<Return>")  # Enter inicia la extracción
    # Opciones avanzadas y tarjeta de resultado ocultas al inicio.
    assert not ventana.avanzadas.winfo_manager() and not ventana.result_frame.winfo_manager()
    for retirado in ("item_selector", "fields", "pagination_selector", "load_more_selector", "max_records",
                     "max_pages", "scroll_steps", "delay", "captcha_timeout", "headers", "format_name",
                     "inspect_button"):
        assert not hasattr(ventana, retirado), retirado
    etiquetas = ventana.method["values"]
    assert etiquetas[0].startswith("Automático") and ventana.method.get() == etiquetas[0]
    assert len(etiquetas) == 5
    assert ventana._url_escrita() == ""  # solo se ve el texto de ayuda
    ventana._alternar_avanzadas()
    ventana.root.update()
    assert ventana.avanzadas.winfo_manager()


def test_config_automatica_desde_la_url_y_el_tipo(ventana):
    ventana._quitar_placeholder()
    ventana.url.insert(0, "  www.ejemplo.com/datos ")
    config = ventana._config()
    assert config.url == "https://www.ejemplo.com/datos" and config.method == AcquisitionMethod.AUTO
    assert (config.max_pages, config.max_records) == (5, 1000) and not config.fields
    ventana.method.current(2)
    assert ventana._config().scroll_steps == 3
    ventana.method.current(4)
    with patch.object(gui.messagebox, "askyesno", return_value=False) as pregunta:
        with pytest.raises(ValueError, match="autorización"):
            ventana._config()
    assert pregunta.called
    with patch.object(gui.messagebox, "askyesno", return_value=True):
        assert ventana._config().authorized_api is True


def test_url_vacia_o_invalida_muestra_un_mensaje_amable(ventana):
    with patch.object(gui.messagebox, "showerror") as error:
        ventana._run()
    assert "URL" in error.call_args.args[1]
    ventana._quitar_placeholder()
    ventana.url.insert(0, "ftp://ejemplo.com")
    with patch.object(gui.messagebox, "showerror") as error:
        ventana._run()
    assert "http" in error.call_args.args[1]


def test_mensajes_amables_de_bloqueo():
    assert "robots.txt" in gui.mensaje_amable("Ruta no permitida por robots.txt")
    assert "CAPTCHA" in gui.mensaje_amable("Se detectó un CAPTCHA")
    assert "iniciar sesión" in gui.mensaje_amable("HTTP 401 requiere autenticación")
    assert "LEEME" in gui.mensaje_amable("HTTP 403", "bloqueada")


def test_extraer_todo_de_punta_a_punta_muestra_la_tarjeta_de_resultado(ventana, site):
    ventana._quitar_placeholder()
    ventana.url.insert(0, f"{site}/table")
    ventana.method.current(1)  # Requests
    class HiloSincrono:  # sin mainloop real, el trabajo corre en el mismo hilo
        def __init__(self, target, daemon=None):
            self.target = target

        def start(self):
            self.target()

    with patch.object(gui.messagebox, "showwarning"), patch.object(gui.messagebox, "showerror"),             patch.object(gui, "threading", SimpleNamespace(Thread=HiloSincrono)):
        ventana._run()
        limite = time.monotonic() + 30
        while time.monotonic() < limite and not ventana.result_frame.winfo_manager():
            ventana.root.update()
            time.sleep(0.05)
        ventana.root.update()
    assert ventana.result_frame.winfo_manager()
    texto = ventana.result_label.cget("text")
    assert "Sitio: 127_0_0_1" in texto and "Conjunto principal" in texto and "Carpeta:" in texto
    assert ventana.ultimo_outcome.excel_path.exists()
    assert str(ventana.open_excel_button.cget("state")) == "normal"
