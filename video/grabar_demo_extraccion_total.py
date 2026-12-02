"""Graba la demostración "Extraer todo" (interfaz nueva: URL + tipo de extracción + un botón).

Uso:
    python video/grabar_demo_extraccion_total.py                    # graba todo y genera el video subtitulado
    python video/grabar_demo_extraccion_total.py --ensayo           # ejecuta los mismos pasos SIN grabar
    python video/grabar_demo_extraccion_total.py --solo-subtitulos  # rehace .srt, guion y mp4 desde la última grabación
    python video/grabar_demo_extraccion_total.py --solo-diapositivas  # solo dibuja las diapositivas (video/_total_*.png)

Qué hace, en orden:
    1. Portada y diapositiva "URL + tipo de extracción -> Extraer todo" (Pillow).
    2. Abre la GUI Tkinter real y la conduce con ``root.after``: teclea la URL, elige el tipo y pulsa
       "Extraer todo" en tres escenarios con el panel de progreso a la vista. El navegador (Selenium o
       Playwright) se muestra a la derecha:
         a) books.toscrape.com con Automático (HTML estático + paginación -> Requests)
         b) redalyc.org con Automático (JavaScript: cambia solo a Selenium y captura APIs JSON)
         c) worldbank.org/en/home con Playwright
    3. Abre en VS Code la carpeta de la primera ejecución: nombres de archivo con el sitio y el LEEME.
    4. Diapositivas con datos REALES: hojas del Excel, consulta SQL a la base central y salida de pytest.
    5. Cierre. Se generan el .srt (sincronizado con los instantes reales), el guion y los mp4.

Durante la grabación no se debe usar el teclado ni el mouse. Se graba el área de trabajo del monitor
principal (sin barra de tareas) sobre un fondo oscuro propio. Todas las ventanas se minimizan al inicio
y se restauran al final.

Salidas (carpeta ``video/``):
    demo_extraccion_total.mp4            video final con subtítulos quemados
    demo_extraccion_total_sin_subs.mp4   grabación limpia (para editar con la voz)
    demo_extraccion_total.srt            subtítulos
    guion_demo_extraccion_total.md       guion con los tiempos reales
    demo_output_extraccion_total/        datos generados por la GUI (ignorado por git)
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # pragma: no cover
    pass

RAIZ = Path(__file__).resolve().parent.parent
VIDEO = RAIZ / "video"
sys.path.insert(0, str(VIDEO))
import grabar_demo as base  # noqa: E402
import grabar_demo_avance as av  # noqa: E402  (vigilar_chrome, traer_al_frente, fuentes, disposición)

SALIDA_GUI = VIDEO / "demo_output_extraccion_total"
GRABACION = VIDEO / "_total_raw.mkv"
TIEMPOS = VIDEO / "_total_tiempos.json"
EVENTOS = VIDEO / "_total_eventos.txt"
INFO = VIDEO / "_total_info.json"
SEÑAL_CERRAR = VIDEO / "_total_cerrar.txt"
PYTEST_TXT = VIDEO / "_total_pytest.json"
FINAL = VIDEO / "demo_extraccion_total.mp4"
FINAL_SIN_SUBS = VIDEO / "demo_extraccion_total_sin_subs.mp4"
SRT = VIDEO / "demo_extraccion_total.srt"
GUION = VIDEO / "guion_demo_extraccion_total.md"
PNG = {k: VIDEO / f"_total_{k}.png" for k in ("portada", "intro", "excel", "sql", "pytest", "cierre")}

NARRADORA, INTEGRANTES = base.NARRADORA, base.INTEGRANTES
INSTITUCION, MATERIA = base.INSTITUCION, base.MATERIA
FONDO, FONDO_HEX = av.FONDO, av.FONDO_HEX
VELOCIDAD = 2.3  # palabras por segundo de la narración
ALTO = 840  # alto de la GUI y de VS Code: debajo queda una banda oscura libre para los subtítulos

ESCENARIOS = [
    dict(n=1, badge="ESCENARIO 1 · HTML estático + paginación", url="https://books.toscrape.com/",
         tipo=0, mostrar_tipo="Automático", hold=11),
    dict(n=2, badge="ESCENARIO 2 · JavaScript (Angular): Automático cambia a Selenium",
         url="https://www.redalyc.org/", tipo=0, mostrar_tipo="Automático", hold=11),
    dict(n=3, badge="ESCENARIO 3 · Playwright (Chromium)", url="https://www.worldbank.org/en/home",
         tipo=3, mostrar_tipo="Playwright", hold=11),
]

# Narración por marca. Las claves con {…} se rellenan con cifras REALES de la ejecución.
NARRACION = {
    "portada": "Hola, somos Nelson Noriega, Andrea Arroyo y Diego Salazar, del Tecnológico de Toluca. "
               "Presentamos nuestro Web Scraper Inteligente para la materia Técnicas de Adquisición de Datos.",
    "intro": "La idea es simple: solo escribimos la dirección de la página y elegimos el tipo de extracción. "
             "Con un clic en Extraer todo, la herramienta genera CSV, Excel, JSON, SQLite, linaje y un archivo "
             "LEEME, y además guarda todo en una base central. Respeta robots.txt, y si aparece un CAPTCHA "
             "o un inicio de sesión solo se pausa para que intervenga una persona: nunca los evade.",
    "e1_cfg": "Primer escenario: books.toscrape.com, un sitio de práctica con HTML estático y varias páginas. "
              "Dejamos el tipo en Automático, el recomendado.",
    "e1_run": "Pulsamos Extraer todo. El modo Automático prueba primero con Requests, encuentra los libros "
              "en el HTML y no necesita navegador. Recorre las páginas y guarda los datos.",
    "e1_fin": "Resultado: método Requests, {e1_paginas} páginas y {e1_registros} registros, con {e1_columnas} "
              "columnas. El aviso de JavaScript es solo una heurística: Requests bastó.",
    "e2_cfg": "Segundo escenario: redalyc.org, un portal hecho con Angular que carga sus datos con JavaScript. "
              "De nuevo, Automático.",
    "e2_run": "Pulsamos Extraer todo. El modo Automático empieza con Requests; como la página depende de "
              "JavaScript, cambia solo a Selenium: abre Chrome, "
              "espera a que el sitio termine de cargar y, además del contenido visible, captura las respuestas "
              "JSON que usa la propia página. Se mantiene la pausa entre solicitudes, se respeta robots.txt y, "
              "si aparece un CAPTCHA o un inicio de sesión, la herramienta solo se detiene para que intervenga "
              "una persona.",
    "e2_fin": "Resultado: Selenium, {e2_registros} registros en el conjunto principal, que viene de una API JSON "
              "de la página, y {e2_conjuntos} conjuntos de datos en total.",
    "e3_cfg": "Tercer escenario: el sitio del Banco Mundial. Aquí elegimos manualmente el tipo Playwright, "
              "que controla Chromium.",
    "e3_run": "Pulsamos Extraer todo. Playwright abre Chromium, carga la página y espera el contenido dinámico. "
              "La herramienta recupera lo que encuentra: tarjetas de programas, datos estructurados JSON-LD "
              "y metadatos. El flujo de nueve pasos es el mismo en los tres escenarios.",
    "e3_fin": "Resultado: Playwright, {e3_registros} registros en el conjunto principal y {e3_conjuntos} conjuntos "
              "de datos. Tres sitios distintos, la misma interfaz y el mismo botón.",
    "carpeta": "Cada ejecución crea su propia carpeta. Todos los archivos llevan el nombre del sitio, por ejemplo "
               "toscrape_books: el LEEME, el Excel, el JSON, la base SQLite, el linaje, el reporte, "
               "el perfil, el registro y los CSV.",
    "leeme": "El LEEME resume la ejecución: sitio, método usado, páginas visitadas, conjuntos de datos, columnas, "
             "avisos y la lista de archivos generados, para que cualquiera la entienda.",
    "excel": "El Excel trae una hoja de resumen, una hoja por cada conjunto de datos y una hoja de linaje que "
             "indica de dónde salió cada dato. Estos son los datos reales de la primera extracción.",
    "sql": "Y la base central, extracciones punto sqlite, junta todas las ejecuciones. Con una consulta SQL "
           "vemos los tres sitios: método usado, conjunto principal y número de registros, directo de la base.",
    "pytest": "Para terminar, las pruebas automáticas con pytest: {pytest_aprobadas} pruebas aprobadas. "
              "Verifican la extracción, el almacenamiento, la base central y la interfaz.",
    "cierre": "En resumen: con solo una dirección y un tipo de extracción, la herramienta obtuvo datos de tres "
              "sitios distintos, los guardó en CSV, Excel, JSON y SQLite con su linaje, y los reunió en una base "
              "central. Todo con una pausa entre solicitudes y sin evadir CAPTCHA ni inicios de sesión. "
              "Gracias por su atención.",
}


# ----------------------------------------------------------------- GUI automatizada (proceso hijo)
def demo_gui() -> None:
    """Abre la GUI real, la conduce con ``root.after`` y escribe en un archivo los instantes de cada marca."""
    sys.path.insert(0, str(RAIZ))
    import tkinter as tk
    from smart_scraper.gui import ScraperWindow

    lay = av.disposicion()
    root = tk.Tk()
    fondo = tk.Toplevel(root, bg=FONDO_HEX)
    fondo.overrideredirect(True)
    fondo.geometry(f"{lay['W']}x{lay['H']}+{lay['x0']}+{lay['y0']}")
    win = ScraperWindow(root)
    win.output_directory = SALIDA_GUI
    win.output_label.configure(text="video/demo_output_extraccion_total")
    root.geometry(f"{lay['W']}x{ALTO}+{lay['x0']}+{lay['y0']}")
    badge = tk.Label(root, text="", bg="#fbbf24", fg="#14213d", font=("Segoe UI", 13, "bold"), padx=12, pady=5)
    badge.place(relx=1.0, x=-16, y=18, anchor="ne")

    def marcar(clave: str) -> None:
        with EVENTOS.open("a", encoding="utf-8") as f:
            f.write(f"{time.time():.3f}|{clave}\n")

    actual = {"n": 0}
    info: list[dict] = []
    outcome_original = win._show_outcome

    def con_info(outcome):
        outcome_original(outcome)
        rep = outcome.report
        p = rep.principal() or {}
        info.append(dict(
            n=actual["n"], sitio=rep.etiqueta, url=rep.source_url, estado=rep.estado,
            metodo_pedido=str(rep.method), metodos_usados=str(rep.methods_used),
            paginas=rep.pages_visited, conjuntos=len(rep.conjuntos),
            principal=p.get("nombre"), registros=p.get("registros"), columnas=len(p.get("columnas", [])),
            carpeta=str(outcome.carpeta), excel=str(outcome.excel_path), leeme=str(outcome.leeme_path),
        ))
        INFO.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")

    win._show_outcome = con_info
    progreso_original = win._on_progress

    def con_marca(step, total, title, detail, status):
        progreso_original(step, total, title, detail, status)
        marcar(f"e{actual['n']}_p{step}_{status}")

    win._on_progress = con_marca

    cola: list[tuple] = []

    def add(fn, ms: int = 0) -> None:
        cola.append(("f", fn, ms))

    def teclear(texto: str, ms: int = 30) -> None:
        for ch in texto:
            add(lambda c=ch: win.url.insert("end", c), ms)

    def preparar_url() -> None:
        win.url.focus_force()  # FocusIn quita el texto de ayuda
        win.url.delete(0, "end")

    def elegir(idx: int) -> None:
        win.method.current(idx)
        win._al_elegir_tipo()

    for e in ESCENARIOS:
        n = e["n"]
        add(lambda e=e, n=n: (actual.__setitem__("n", n), badge.configure(text=e["badge"]),
                              marcar(f"e{n}_cfg")), 5500)
        add(preparar_url, 300)
        teclear(e["url"])
        add(lambda e=e: elegir(e["tipo"]), 2800)
        add(lambda: None, 2200)
        add(lambda n=n: marcar(f"e{n}_run"), 100)
        add(lambda: win.run_button.invoke(), 0)
        cola.append(("w", e["hold"] * 1000, n))

    def correr(i: int = 0) -> None:
        if i >= len(cola):
            marcar("fin")
            esperar_cierre()
            return
        item = cola[i]
        if item[0] == "f":
            item[1]()
            root.after(item[2], correr, i + 1)
        else:
            esperar(item[1], item[2], i, time.time() + 240)

    def esperar(extra: int, n: int, i: int, limite: float) -> None:
        ocupado = win.run_button.instate(["disabled"])
        if ocupado and time.time() < limite:
            root.after(300, esperar, extra, n, i, limite)
        else:
            marcar(f"e{n}_fin")
            root.after(extra, correr, i + 1)

    def esperar_cierre() -> None:
        """Mantiene la GUI visible hasta que el grabador abre VS Code encima."""
        if SEÑAL_CERRAR.exists() or time.time() > t_inicio + 900:
            root.destroy()
        else:
            root.after(300, esperar_cierre)

    t_inicio = time.time()
    root.update()
    root.lift()
    root.focus_force()
    marcar("listo")
    root.after(1500, correr)
    root.mainloop()


# ----------------------------------------------------------------- orquestación (proceso principal)
class Grabadora:
    """Controla ffmpeg (gdigrab del área de trabajo) y anota el instante de cada marca."""

    def __init__(self, activa: bool, lay: dict):
        self.activa, self.lay = activa, lay
        self.proc: subprocess.Popen | None = None
        self.t0 = 0.0
        self.pasos: list[dict] = []

    def iniciar(self) -> None:
        if self.activa:
            L = self.lay
            self.proc = subprocess.Popen(
                [base.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "gdigrab",
                 "-framerate", "30", "-draw_mouse", "1",
                 "-offset_x", str(L["x0"]), "-offset_y", str(L["y0"]),
                 "-video_size", f"{L['W']}x{L['H']}", "-i", "desktop",
                 "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p",
                 str(GRABACION)],
                stdin=subprocess.PIPE,
            )
        self.t0 = time.time()
        time.sleep(1.5)

    def paso(self, clave: str, epoch: float | None = None) -> None:
        t = (epoch if epoch is not None else time.time()) - self.t0
        self.pasos.append({"clave": clave, "inicio": round(t, 2)})
        print(f"  [{t:6.1f}s] {clave}")

    def detener(self) -> None:
        total = time.time() - self.t0
        if self.proc:
            self.proc.communicate(b"q", timeout=60)
        TIEMPOS.write_text(json.dumps({"total": round(total, 2), "pasos": self.pasos}, indent=2),
                           encoding="utf-8")


user32 = ctypes.windll.user32


def vscode_al_frente(fragmento: str, espera: float = 20.0) -> int:
    """Maximiza y trae al frente la ventana de VS Code cuyo título contiene ``fragmento`` (sin teclas)."""
    flags = 0x0001 | 0x0002 | 0x0040
    limite = time.time() + espera
    while time.time() < limite:
        for hwnd, titulo in base._ventanas():
            if fragmento.lower() in titulo.lower() and "visual studio code" in titulo.lower():
                lay = av.disposicion()
                objetivo = (lay["x0"], lay["y0"], lay["W"], ALTO)
                for _ in range(12):  # colocar y verificar: VS Code a veces restaura su geometría anterior
                    if user32.IsZoomed(hwnd) or user32.IsIconic(hwnd):
                        user32.ShowWindow(hwnd, 1)  # SW_SHOWNORMAL
                    user32.SetWindowPos(hwnd, 0, *objetivo, 0x0040)  # HWND_TOP (con -1 de 32 bits falla en x64)
                    time.sleep(0.4)
                    r = wt.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(r))
                    if abs(r.left - objetivo[0]) <= 16 and abs(r.top - objetivo[1]) <= 8 and                             abs((r.right - r.left) - objetivo[2]) <= 32 and abs((r.bottom - r.top) - objetivo[3]) <= 16:
                        break
                user32.BringWindowToTop(hwnd)
                return hwnd
        time.sleep(0.3)
    print(f"  (aviso) no se encontró VS Code con «{fragmento}»")
    return 0


def teclas(secuencia: str) -> None:
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    f"[System.Windows.Forms.SendKeys]::SendWait('{secuencia}')"], capture_output=True)


def ejecutar_demo(grabar: bool) -> None:
    """Ejecuta (y opcionalmente graba) la parte en vivo: GUI con tres escenarios y VS Code."""
    if SALIDA_GUI.exists():
        shutil.rmtree(SALIDA_GUI, ignore_errors=True)
    SALIDA_GUI.mkdir(parents=True)
    for f in (EVENTOS, SEÑAL_CERRAR, INFO):
        f.unlink(missing_ok=True)
    lay = av.disposicion()
    g = Grabadora(grabar, lay)

    print("Minimizando ventanas y abriendo la GUI…")
    base.minimizar_todo()
    time.sleep(1.5)
    previas_code = {h for h, t in base._ventanas() if "visual studio code" in t.lower()}
    g.iniciar()
    gui = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--gui"], cwd=RAIZ)
    limite = time.time() + 40
    while time.time() < limite and gui.poll() is None:
        if EVENTOS.exists() and "listo" in EVENTOS.read_text(encoding="utf-8"):
            break
        time.sleep(0.3)
    av.traer_al_frente("Web Scraper Inteligente")
    time.sleep(0.5)
    vistos, fin_gui = 0, False
    limite_gui = time.time() + 900
    while gui.poll() is None and not fin_gui:
        if time.time() > limite_gui:
            print("  (aviso) la GUI excedió 15 min; se cierra")
            gui.kill()
            break
        if EVENTOS.exists():
            lineas = EVENTOS.read_text(encoding="utf-8").splitlines()
            for ln in lineas[vistos:]:
                ep, _, clave = ln.partition("|")
                if clave == "fin":
                    fin_gui = True
                elif clave != "listo":
                    g.paso(clave, float(ep))
            vistos = len(lineas)
        time.sleep(0.3)

    info = json.loads(INFO.read_text(encoding="utf-8")) if INFO.exists() else []
    hwnd = 0
    if info and info[0].get("leeme"):
        leeme = Path(info[0]["leeme"])
        g.paso("vsc_ini")  # la espera de VS Code (arranque lento) se recorta en el montaje final
        base.code("-n", str(RAIZ), "-g", f"{leeme}:1")
        hwnd = vscode_al_frente(leeme.name, espera=90)
        # Mientras la ventana carga (tramo que se recorta del video) se descartan los avisos de VS Code.
        time.sleep(9)
        vscode_al_frente(leeme.name)
        teclas("^+p")
        time.sleep(1.2)
        teclas("Notifications: Clear All Notifications{ENTER}")
        time.sleep(1.5)
        g.paso("vsc_ok")
        g.paso("carpeta")
        time.sleep(14)
        vscode_al_frente(leeme.name)
        teclas("^+v")  # Ctrl+Shift+V: vista previa de Markdown
        g.paso("leeme")
        time.sleep(15)
    else:
        SEÑAL_CERRAR.write_text("x", encoding="utf-8")
    g.detener()
    SEÑAL_CERRAR.write_text("x", encoding="utf-8")  # el fondo oscuro de la GUI queda debajo de VS Code hasta aquí
    if hwnd:
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE a la ventana de VS Code creada para la demo
    gui.poll() is None and gui.kill()
    for f in (EVENTOS, SEÑAL_CERRAR):
        f.unlink(missing_ok=True)
    base.minimizar_todo(deshacer=True)
    print("Demostración terminada.")


# ----------------------------------------------------------------- datos reales para las diapositivas
def correr_pytest() -> dict:
    """Ejecuta pytest de verdad y devuelve las últimas líneas y la línea de resumen."""
    r = subprocess.run([sys.executable, "-m", "pytest", "-o", "addopts=", "-q", "-p", "no:cacheprovider"],
                       cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", errors="replace")
    lineas = [l for l in (r.stdout + r.stderr).splitlines() if l.strip()]
    resumen = next((l for l in reversed(lineas) if re.search(r"\d+ passed", l)), lineas[-1] if lineas else "")
    datos = {"lineas": lineas[-14:], "resumen": resumen, "codigo": r.returncode}
    PYTEST_TXT.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    return datos


def datos_sql() -> tuple[str, list[str], list[tuple]]:
    """Consulta real a la base central de la demostración."""
    consulta = "SELECT sitio, metodos_usados, conjunto_principal, registros_principal FROM ejecuciones;"
    con = sqlite3.connect(SALIDA_GUI / "extracciones.sqlite")
    cur = con.execute(consulta)
    cols = [d[0] for d in cur.description]
    filas = cur.fetchall()
    con.close()
    return consulta, cols, filas


def datos_excel(info: list[dict]) -> tuple[str, list[str], str, list[str], list[list[str]]]:
    """Nombre del Excel de la primera ejecución, sus hojas y las primeras filas del conjunto principal."""
    import openpyxl
    ruta = Path(info[0]["excel"])
    wb = openpyxl.load_workbook(ruta, read_only=True, data_only=True)
    hojas = list(wb.sheetnames)
    principal = next((h for h in hojas if h not in ("resumen", "linaje") and not h.lower().startswith("resumen")
                      and h.lower() != "linaje"), hojas[0])
    filas = [[("" if c is None else str(c)) for c in fila] for fila in wb[principal].iter_rows(max_row=7, values_only=True)]
    wb.close()
    return ruta.name, hojas, principal, filas[0] if filas else [], filas[1:]


# ----------------------------------------------------------------- diapositivas
W, H = 1920, 1080
PANEL, CYAN, AMBAR = (21, 37, 74), (56, 189, 248), (251, 191, 36)
TXT, MUTED, VERDE = (226, 232, 240), (148, 163, 184), (52, 211, 153)


def _lienzo():
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), FONDO)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 10), fill=CYAN)
    d.rectangle((0, H - 10, W, H), fill=CYAN)
    return img, d


def _recortar(d, texto: str, fuente, ancho: int) -> str:
    if d.textlength(texto, font=fuente) <= ancho:
        return texto
    while texto and d.textlength(texto + "…", font=fuente) > ancho:
        texto = texto[:-1]
    return texto + "…"


def _terminal(d, x0, y0, x1, y1, titulo: str) -> None:
    d.rounded_rectangle((x0, y0, x1, y1), radius=14, fill=(15, 23, 42), outline=(51, 65, 85), width=3)
    d.rounded_rectangle((x0, y0, x1, y0 + 46), radius=14, fill=(30, 41, 59))
    for i, c in enumerate(((239, 68, 68), (251, 191, 36), (52, 211, 153))):
        d.ellipse((x0 + 20 + i * 30, y0 + 15, x0 + 36 + i * 30, y0 + 31), fill=c)
    d.text((x0 + 130, y0 + 23), titulo, font=av._fuente(False, 22), fill=MUTED, anchor="lm")


def diapositivas(info: list[dict] | None = None) -> None:
    """Dibuja portada, intro, Excel, SQL, pytest y cierre (1920x1080). Excel/SQL/pytest usan datos reales."""
    f = av._fuente
    # --- Portada
    img, d = _lienzo()
    d.text((W / 2, 110), INSTITUCION.upper(), font=f(True, 44), fill=MUTED, anchor="mm")
    d.rounded_rectangle((W / 2 - 520, 165, W / 2 + 520, 245), radius=40, fill=PANEL, outline=CYAN, width=3)
    d.text((W / 2, 205), MATERIA, font=f(True, 46), fill=CYAN, anchor="mm")
    d.text((W / 2, 365), "Web Scraper Inteligente", font=f(True, 104), fill=TXT, anchor="mm")
    d.text((W / 2, 480), "Extraer todo", font=f(True, 96), fill=CYAN, anchor="mm")
    d.text((W / 2, 580), "Demostración de la interfaz nueva: una URL, un tipo de extracción y un botón",
           font=f(False, 38), fill=MUTED, anchor="mm")
    d.line((W / 2 - 300, 650, W / 2 + 300, 650), fill=PANEL, width=3)
    d.text((W / 2, 700), "Integrantes", font=f(False, 34), fill=MUTED, anchor="mm")
    d.text((W / 2, 765), "   ·   ".join(INTEGRANTES), font=f(True, 52), fill=AMBAR, anchor="mm")
    img.save(PNG["portada"])

    # --- Intro: URL + tipo -> Extraer todo -> formatos + base central
    img, d = _lienzo()
    d.text((W / 2, 70), "Solo dos datos y un botón", font=f(True, 64), fill=TXT, anchor="mm")
    d.text((W / 2, 135), "Todo lo demás (selectores, paginación, límites, formatos) es automático",
           font=f(False, 30), fill=MUTED, anchor="mm")
    d.rounded_rectangle((90, 200, 640, 330), radius=16, fill=PANEL, outline=CYAN, width=4)
    d.text((365, 245), "1  URL de la página", font=f(True, 34), fill=CYAN, anchor="mm")
    d.text((365, 292), "https://www.ejemplo.com/datos", font=f(False, 26, mono=True), fill=MUTED, anchor="mm")
    d.rounded_rectangle((90, 350, 640, 520), radius=16, fill=PANEL, outline=AMBAR, width=4)
    d.text((365, 392), "2  Tipo de extracción", font=f(True, 34), fill=AMBAR, anchor="mm")
    for k, t in enumerate(["Automático (recomendado)", "Requests · Selenium", "Playwright · API JSON"]):
        d.text((365, 437 + k * 30), t, font=f(False, 25), fill=TXT, anchor="mm")
    d.text((705, 360), "›", font=f(True, 110), fill=MUTED, anchor="mm")
    d.rounded_rectangle((770, 270, 1130, 450), radius=22, fill=(26, 127, 55), outline=(110, 231, 160), width=4)
    d.text((950, 360), "Extraer todo", font=f(True, 44), fill="white", anchor="mm")
    d.text((1195, 360), "›", font=f(True, 110), fill=MUTED, anchor="mm")
    d.rounded_rectangle((1260, 200, 1830, 520), radius=16, fill=PANEL, outline=VERDE, width=4)
    d.text((1545, 238), "Una carpeta por ejecución", font=f(True, 30), fill=VERDE, anchor="mm")
    salidas = ["<sitio>_LEEME.md", "<sitio>_dataset.xlsx", "<sitio>_datos.json", "<sitio>_base_datos.sqlite",
               "<sitio>_linaje.csv  ·  _reporte.json", "<sitio>_perfil.json  ·  _ejecucion.log", "csv/<sitio>_<conjunto>.csv"]
    for k, t in enumerate(salidas):
        d.text((1290, 282 + k * 34), t, font=f(False, 23, mono=True), fill=TXT, anchor="lm")
    d.line((1545, 520, 1545, 600), fill=VERDE, width=5)
    d.rounded_rectangle((1260, 600, 1830, 700), radius=16, fill=PANEL, outline=AMBAR, width=4)
    d.text((1545, 637), "Base central  extracciones.sqlite", font=f(True, 26, mono=True), fill=AMBAR, anchor="mm")
    d.text((1545, 674), "ejecuciones · conjuntos · registros · linaje", font=f(False, 23), fill=MUTED, anchor="mm")
    d.rounded_rectangle((90, 590, 1180, 880), radius=16, outline=MUTED, width=2)
    d.text((120, 625), "Reglas automáticas (config_extraer_todo)", font=f(True, 30), fill=TXT, anchor="lm")
    reglas = ["Hasta 5 páginas y 1000 registros por ejecución", "Pausa de 1,5 s entre solicitudes",
              "Respeta robots.txt", "CAPTCHA o inicio de sesión: solo se pausa para una persona",
              "Nunca se evaden CAPTCHA ni autenticación"]
    for k, t in enumerate(reglas):
        d.text((130, 685 + k * 38), "•  " + t, font=f(False, 28), fill=TXT, anchor="lm")
    img.save(PNG["intro"])

    # --- Cierre
    img, d = _lienzo()
    d.text((W / 2, 380), "¡Gracias!", font=f(True, 170), fill=CYAN, anchor="mm")
    d.text((W / 2, 530), "Gracias por su atención", font=f(False, 50), fill=TXT, anchor="mm")
    d.text((W / 2, 680), "   ·   ".join(INTEGRANTES), font=f(True, 48), fill=AMBAR, anchor="mm")
    d.text((W / 2, 770), f"{MATERIA}  ·  {INSTITUCION}", font=f(False, 38), fill=MUTED, anchor="mm")
    d.text((W / 2, 815), "3 sitios  ·  CSV · Excel · JSON · SQLite · linaje  ·  base central", font=f(False, 32),
           fill=VERDE, anchor="mm")
    img.save(PNG["cierre"])

    if not (info and (SALIDA_GUI / "extracciones.sqlite").exists()):
        print("Diapositivas básicas listas (faltan Excel/SQL/pytest: requieren una grabación previa).")
        return

    # --- Excel (datos reales)
    nombre, hojas, principal, cab, filas = datos_excel(info)
    img, d = _lienzo()
    d.text((W / 2, 62), f"Excel generado: {nombre}", font=f(True, 52), fill=TXT, anchor="mm")
    d.text((W / 2, 122), "Hoja de resumen + una hoja por conjunto de datos + hoja de linaje",
           font=f(False, 28), fill=MUTED, anchor="mm")
    x = 90
    for h in hojas:
        activa = h == principal
        ancho = int(d.textlength(h, font=f(True, 26))) + 40
        d.rounded_rectangle((x, 175, x + ancho, 225), radius=10, fill=PANEL,
                            outline=AMBAR if activa else CYAN, width=3)
        d.text((x + ancho / 2, 200), h, font=f(True, 26), fill=AMBAR if activa else CYAN, anchor="mm")
        x += ancho + 14
    d.text((90, 270), f"Primeras filas de la hoja «{principal}» (datos reales de la extracción)",
           font=f(False, 28), fill=MUTED, anchor="lm")
    ncol = max(1, min(len(cab), 6))
    cw = (W - 180) // ncol
    d.rectangle((90, 310, W - 90, 360), fill=(30, 64, 175))
    for j in range(ncol):
        d.text((100 + j * cw, 335), _recortar(d, cab[j], f(True, 24), cw - 20), font=f(True, 24), fill="white", anchor="lm")
    for i, fila in enumerate(filas[:6]):
        y = 360 + i * 56
        d.rectangle((90, y, W - 90, y + 56), fill=(21, 37, 74) if i % 2 == 0 else (17, 30, 62))
        for j in range(ncol):
            val = fila[j] if j < len(fila) else ""
            d.text((100 + j * cw, y + 28), _recortar(d, val, f(False, 23), cw - 20), font=f(False, 23), fill=TXT, anchor="lm")
    img.save(PNG["excel"])

    # --- SQL (datos reales)
    consulta, cols, filas = datos_sql()
    img, d = _lienzo()
    d.text((W / 2, 62), "Base central: extracciones.sqlite", font=f(True, 56), fill=TXT, anchor="mm")
    d.text((W / 2, 122), "Una consulta SQL real sobre la base que generó la demostración",
           font=f(False, 28), fill=MUTED, anchor="mm")
    _terminal(d, 90, 170, W - 90, 640, "sqlite3  extracciones.sqlite")
    m = f(False, 27, mono=True)
    d.text((120, 240), "sqlite> " + consulta.replace("SELECT ", "SELECT\n         ", 1)
           .replace(" FROM", "\n         FROM", 1), font=m, fill=VERDE, anchor="la", spacing=8)
    anchos = [max(int(d.textlength(str(c), font=m)), *[int(d.textlength(str(r[i]), font=m)) for r in filas]) + 36
              for i, c in enumerate(cols)]
    y = 400
    x = 120
    for i, c in enumerate(cols):
        d.text((x, y), c, font=f(True, 27, mono=True), fill=AMBAR, anchor="la")
        x += anchos[i]
    d.line((120, y + 40, 120 + sum(anchos), y + 40), fill=MUTED, width=2)
    for r, fila in enumerate(filas):
        x = 120
        for i, v in enumerate(fila):
            d.text((x, y + 55 + r * 44), _recortar(d, str(v), m, anchos[i] - 20), font=m, fill=TXT, anchor="la")
            x += anchos[i]
    d.text((W / 2, 720), "También incluye las vistas  v_ultimas_ejecuciones · v_registros_principales · v_ultima_por_sitio",
           font=f(False, 26), fill=MUTED, anchor="mm")
    img.save(PNG["sql"])

    # --- pytest (datos reales)
    pt = json.loads(PYTEST_TXT.read_text(encoding="utf-8")) if PYTEST_TXT.exists() else correr_pytest()
    img, d = _lienzo()
    d.text((W / 2, 62), "Pruebas automáticas", font=f(True, 56), fill=TXT, anchor="mm")
    d.text((W / 2, 122), "python -m pytest -o addopts=\"\" -q   (salida real)", font=f(False, 28, mono=True),
           fill=MUTED, anchor="mm")
    _terminal(d, 90, 170, W - 90, 800, "PowerShell  ·  pytest")
    m = f(False, 26, mono=True)
    for k, linea in enumerate(pt["lineas"][-12:]):
        col = VERDE if "passed" in linea else TXT
        d.text((120, 235 + k * 44), _recortar(d, linea, m, W - 260), font=m, fill=col, anchor="la")
    img.save(PNG["pytest"])
    print("Diapositivas listas en video/_total_*.png")


# ----------------------------------------------------------------- subtítulos, guion y video final
def _duracion_video(ruta: Path) -> float:
    r = subprocess.run([base.ffmpeg(), "-hide_banner", "-i", str(ruta)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


def _palabras(t: str) -> int:
    return len(t.split())


def _texto_real(clave: str, info: list[dict], pytest_resumen: str) -> str:
    """Rellena la narración con las cifras REALES de la ejecución."""
    t = NARRACION[clave]
    if "{" not in t:
        return t
    m_ok = re.search(r"(\d+) passed", pytest_resumen)
    vals = {"pytest_aprobadas": m_ok[1] if m_ok else "todas las"}
    for it in info:
        n = it["n"]
        metodo = it["metodos_usados"].replace("[", "").replace("]", "").replace("'", "")
        vals[f"e{n}_metodo"] = f"método usado: {metodo}"
        vals[f"e{n}_paginas"] = str(it["paginas"])
        vals[f"e{n}_registros"] = str(it["registros"])
        vals[f"e{n}_columnas"] = str(it["columnas"])
        vals[f"e{n}_conjuntos"] = str(it["conjuntos"])
    return t.format(**vals)


def generar_subtitulos() -> None:
    """Antepone portada e intro, añade Excel/SQL/pytest/cierre, crea .srt y guion y quema los subtítulos."""
    info = json.loads(INFO.read_text(encoding="utf-8"))
    datos = json.loads(TIEMPOS.read_text(encoding="utf-8"))
    if not PYTEST_TXT.exists():
        print("Ejecutando pytest para la diapositiva…")
        correr_pytest()
    pt = json.loads(PYTEST_TXT.read_text(encoding="utf-8"))
    diapositivas(info)

    total_wall = datos["total"]
    real = _duracion_video(GRABACION)
    factor = real / total_wall if real and total_wall else 1.0
    marcas = {p["clave"]: p["inicio"] * factor for p in datos["pasos"]}
    # Se recorta la espera del arranque de VS Code (de 1 s después de vsc_ini hasta vsc_ok).
    corte_a = marcas["vsc_ini"] + 1.0 if "vsc_ini" in marcas else 0.0
    corte_b = marcas["vsc_ok"] if "vsc_ok" in marcas else 0.0
    cortado = max(0.0, corte_b - corte_a)

    def adj(t: float) -> float:
        return t if t <= corte_a else (corte_a if t < corte_b else t - cortado)

    marcas = {k: adj(v) for k, v in marcas.items()}
    # La parte en vivo empieza en el primer rótulo de escenario (se recorta el arranque de la GUI).
    recorte = max(0.0, marcas["e1_cfg"] - 0.4)
    claves_vivo = [k for k in NARRACION if k in marcas]
    claves_vivo.sort(key=lambda k: marcas[k])
    fin_vivo = real - cortado - recorte

    textos = {k: _texto_real(k, info, pt["resumen"]) for k in NARRACION}
    dur_slide = {k: max(10.0, _palabras(textos[k]) / VELOCIDAD + 1.5) for k in ("portada", "intro", "excel", "sql", "pytest")}
    dur_slide["cierre"] = max(8.0, _palabras(textos["cierre"]) / VELOCIDAD + 1.5)

    # Línea de tiempo: [portada, intro, (en vivo...), excel, sql, pytest, cierre]
    t0_vivo = dur_slide["portada"] + dur_slide["intro"]
    tramos: list[tuple[str, float, float]] = [("portada", 0.0, dur_slide["portada"]),
                                              ("intro", dur_slide["portada"], t0_vivo)]
    for i, k in enumerate(claves_vivo):
        ini = t0_vivo + marcas[k] - recorte
        fin = t0_vivo + (marcas[claves_vivo[i + 1]] - recorte if i + 1 < len(claves_vivo) else fin_vivo)
        tramos.append((k, ini, fin))
    cur = t0_vivo + fin_vivo
    for k in ("excel", "sql", "pytest", "cierre"):
        tramos.append((k, cur, cur + dur_slide[k]))
        cur += dur_slide[k]
    total = cur

    srt, guion, n = [], [], 1
    guion += ["# Guion de la demostración «Extraer todo» (interfaz nueva)", "",
              f"*Generado por `video/grabar_demo_extraccion_total.py` con los tiempos reales de la grabación. "
              f"Narra: **{NARRADORA}**.*", "",
              f"- {MATERIA} · {INSTITUCION}", f"- Integrantes: {', '.join(INTEGRANTES)}",
              f"- Duración: **{int(total // 60)}:{int(total % 60):02}** · 1920x1080 · 30 fps · sin audio",
              f"- Ritmo de lectura: unas {VELOCIDAD} palabras por segundo; la columna «Palabras/s» indica si el "
              "texto cabe (si pasa de 2,6, léanlo un poco más rápido o recorten).", ""]
    pantalla = {
        "portada": "Portada con la escuela, la materia, el nombre del proyecto y los integrantes.",
        "intro": "Diapositiva: URL + tipo de extracción -> Extraer todo -> carpeta con todos los formatos y base central; reglas automáticas.",
        "excel": "Diapositiva con las hojas del Excel y las primeras filas reales de la extracción de books.toscrape.com.",
        "sql": "Diapositiva tipo terminal con la consulta SQL real a extracciones.sqlite y su resultado.",
        "pytest": "Diapositiva tipo terminal con la salida real de pytest.",
        "cierre": "Pantalla de agradecimiento con los integrantes.",
        "carpeta": "VS Code abre la carpeta de la ejecución de books.toscrape.com: el Explorador muestra los archivos con el nombre del sitio.",
        "leeme": "Vista previa del archivo LEEME de la ejecución.",
    }
    for e in ESCENARIOS:
        n_ = e["n"]
        pantalla[f"e{n_}_cfg"] = f"La GUI con el rótulo «{e['badge']}»: se teclea la URL {e['url']} y se elige «{e['mostrar_tipo']}»."
        pantalla[f"e{n_}_run"] = ("Se pulsa «Extraer todo»: avanza el panel de progreso (9 pasos, barra, tiempo), el cuadro de "
                                  "escenario/estrategia se pone en verde al terminar el diagnóstico y se llena el registro de eventos.")
        pantalla[f"e{n_}_fin"] = "Los nueve pasos en verde y la tarjeta de resultado (sitio, estado, conjunto principal, registros, carpeta) con los botones Abrir carpeta / LEEME / Excel / Base central."
    for k, ini, fin in tramos:
        texto = textos[k]
        dur = fin - ini
        guion += [f"## {base._ts(ini)[3:8]} – {base._ts(fin)[3:8]} · {k}", "",
                  f"**En pantalla:** {pantalla.get(k, '')}", "",
                  f"**Palabras/s:** {_palabras(texto) / dur:.2f} ({_palabras(texto)} palabras en {dur:.0f} s)", "",
                  f"> {texto}", ""]
        if _palabras(texto) / dur > 2.6:
            print(f"  (aviso) {k}: {_palabras(texto) / dur:.2f} palabras/s en {dur:.1f} s")
        bloques = base._bloques(texto)
        pesos = [len(b) for b in bloques]
        util_ini, util_fin = ini + 0.5, max(ini + 1.2, fin - 0.3)
        t = util_ini
        for b, w in zip(bloques, pesos):
            d_ = (util_fin - util_ini) * w / sum(pesos)
            srt += [str(n), f"{base._ts(t)} --> {base._ts(t + min(d_, 7.0))}", b, ""]
            n += 1
            t += d_
    SRT.write_text("\n".join(srt), encoding="utf-8")
    GUION.write_text("\n".join(guion), encoding="utf-8")

    relleno = "0x%02x%02x%02x" % FONDO
    d_ = dur_slide

    def slide(i: int, dur: float, fi=0.5, fo=0.5) -> str:
        return (f"[{i}:v]format=yuv420p,setsar=1,fade=t=in:st=0:d={fi},fade=t=out:st={dur - fo}:d={fo}[s{i}];")

    unir = (
        slide(0, d_["portada"]) + slide(1, d_["intro"]) +
        f"[2:v]split=2[ra][rb];[ra]trim=start={recorte:.2f}:end={corte_a:.2f},setpts=PTS-STARTPTS[ra1];"
        f"[rb]trim=start={corte_b:.2f},setpts=PTS-STARTPTS[rb1];[ra1][rb1]concat=n=2:v=1:a=0,scale=1920:1080:force_original_aspect_ratio=decrease,"
        f"pad=1920:1080:(ow-iw)/2:0:{relleno},fps=30,format=yuv420p,setsar=1,fade=t=in:st=0:d=0.4[s2];" +
        slide(3, d_["excel"]) + slide(4, d_["sql"]) + slide(5, d_["pytest"]) + slide(6, d_["cierre"], fo=0.8) +
        "[s0][s1][s2][s3][s4][s5][s6]concat=n=7:v=1:a=0[v]"
    )
    entradas = []
    for clave in ("portada", "intro"):
        entradas += ["-loop", "1", "-framerate", "30", "-t", str(d_[clave]), "-i", PNG[clave].name]
    entradas += ["-i", GRABACION.name]
    for clave in ("excel", "sql", "pytest", "cierre"):
        entradas += ["-loop", "1", "-framerate", "30", "-t", str(d_[clave]), "-i", PNG[clave].name]
    codec = ["-c:v", "libx264", "-preset", "medium", "-crf", "23", "-pix_fmt", "yuv420p", "-r", "30", "-an"]
    estilo = ("FontName=Arial,FontSize=15,PrimaryColour=&H00FFFFFF,BackColour=&H99000000,"
              "BorderStyle=4,Outline=0,Shadow=0,MarginV=28")
    ff = base.ffmpeg()
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", *entradas,
                    "-filter_complex", unir, "-map", "[v]", *codec, FINAL_SIN_SUBS.name], cwd=VIDEO, check=True)
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", *entradas,
                    "-filter_complex", unir + f";[v]subtitles={SRT.name}:force_style='{estilo}'[s]",
                    "-map", "[s]", *codec, FINAL.name], cwd=VIDEO, check=True)
    print(f"Listo: {FINAL} ({int(total // 60)}:{int(total % 60):02})")


def ejecucion_completa() -> bool:
    """True si los tres escenarios terminaron con estado «completada» y con registros."""
    if not INFO.exists():
        return False
    info = json.loads(INFO.read_text(encoding="utf-8"))
    return (len(info) == len(ESCENARIOS) and all(i["estado"] == "completada" and i["registros"] for i in info)
            and sorted(i["n"] for i in info) == [e["n"] for e in ESCENARIOS])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ensayo", action="store_true", help="ejecutar sin grabar")
    ap.add_argument("--solo-subtitulos", action="store_true", help="rehacer subtítulos, guion y video final")
    ap.add_argument("--solo-diapositivas", action="store_true", help="solo dibujar las diapositivas PNG")
    ap.add_argument("--gui", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.gui:
        demo_gui()
    elif a.solo_diapositivas:
        diapositivas(json.loads(INFO.read_text(encoding="utf-8")) if INFO.exists() else None)
    elif a.solo_subtitulos:
        generar_subtitulos()
    else:
        PYTEST_TXT.unlink(missing_ok=True)
        # Selenium puede fallar de forma intermitente ("timeout: Timed out receiving message from renderer");
        # si algún escenario no termina "completada", se repite la grabación completa (hasta 4 intentos).
        for intento in range(1, 5):
            ejecutar_demo(grabar=not a.ensayo)
            if ejecucion_completa():
                break
            print(f"  (aviso) intento {intento}: algún escenario no se completó; se repite la grabación")
        else:
            sys.exit("Ningún intento terminó con los tres escenarios completados.")
        if not a.ensayo:
            generar_subtitulos()


if __name__ == "__main__":
    main()
