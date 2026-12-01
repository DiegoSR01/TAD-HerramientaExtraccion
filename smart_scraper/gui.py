"""Interfaz gráfica Tkinter: pega una URL, elige el tipo de extracción y pulsa «Extraer todo».

Rol en la arquitectura: capa de presentación mínima. El usuario solo indica la URL
y el tipo de extracción (automático, Requests, Selenium, Playwright o API); todo lo
demás (selectores, campos, paginación, límites, formatos) es automático y viene de
``config.config_extraer_todo``. Cada ejecución genera siempre CSV, Excel, JSON,
SQLite y linaje (ver ``storage``). Las tareas de red corren en un hilo secundario
y el progreso vuelve al hilo de Tkinter con ``root.after``. Un panel de progreso
muestra los 9 pasos del flujo, una barra con el tiempo y un registro de eventos; al
terminar aparece una tarjeta de resultado con botones para abrir la carpeta, el
LEEME, el Excel y la base central.

Ante un CAPTCHA (Selenium/Playwright) el hilo del scraper deja una solicitud en
``CanalIntervencion``; la interfaz la consulta cada 200 ms con ``root.after`` y
muestra un aviso modal (Continuar / Omitir / Cancelar). El hilo del scraper nunca
toca widgets. Opciones avanzadas (cerradas por defecto): carpeta de salida y
jerarquía DOM completa.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .app import STEP_TITLES, RunFailure, run_job
from .config import AcquisitionMethod, ScrapeConfig, config_extraer_todo
from .intervencion import CanalIntervencion, Decision, SolicitudCaptcha
from .storage import etiqueta_sitio

# Estado de cada paso -> (icono, color)
STATUS_STYLE = {
    "pending": ("○", "#8a94a6"),
    "running": ("▶", "#1f6feb"),
    "done": ("✔", "#1a7f37"),
    "error": ("✖", "#cf222e"),
    "blocked": ("⛔", "#d97706"),
}
HEADER_BG = "#14213d"
ACCENT = "#1f6feb"
PAGE_BG = "#f3f5f9"
FONT = "Segoe UI"
PLACEHOLDER = "Pega aquí la dirección (URL) de la página, por ejemplo https://www.ejemplo.com/datos"

# Tipos de extracción con etiquetas amigables (el primero es el predeterminado).
TIPOS_EXTRACCION = [
    ("Automático (recomendado)", AcquisitionMethod.AUTO),
    ("Requests (HTML estático, rápido)", AcquisitionMethod.REQUESTS),
    ("Selenium (navegador Chrome, páginas con JavaScript)", AcquisitionMethod.SELENIUM),
    ("Playwright (navegador Chromium)", AcquisitionMethod.PLAYWRIGHT),
    ("API JSON (endpoint autorizado)", AcquisitionMethod.API),
]
ETIQUETA_SIN_PLAYWRIGHT = "Playwright (no instalado)"


def playwright_instalado() -> bool:
    """``True`` si el paquete ``playwright`` está instalado."""
    try:
        return importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):
        return False


def mensaje_amable(error: str, estado: str = "") -> str:
    """Explica en palabras simples por qué una extracción no se completó.

    Args:
        error: texto técnico del error o del bloqueo.
        estado: estado del informe (``bloqueada`` o ``fallida``).
    """
    texto = error.lower()
    if "robots" in texto:
        causa = "El sitio pide, mediante su archivo robots.txt, que no se extraiga esta página automáticamente."
    elif "captcha" in texto:
        causa = ("La página muestra un CAPTCHA (prueba de «no soy un robot»). Con Selenium o Playwright "
                 "puedes resolverlo tú a mano cuando aparezca el aviso.")
    elif any(c in texto for c in ("401", "autenticación", "login", "inicio de sesión", "contraseña")):
        causa = "La página exige iniciar sesión. Esta herramienta no evade autenticación."
    elif "403" in texto or "denegado" in texto or "access denied" in texto:
        causa = "El sitio rechazó el acceso (HTTP 403)."
    elif "429" in texto or "demasiadas" in texto:
        causa = "El sitio pidió reducir la frecuencia de solicitudes (HTTP 429). Intenta más tarde."
    elif estado == "bloqueada":
        causa = "El sitio restringió el acceso a esta página."
    else:
        causa = "No se pudo completar la extracción."
    detalle = f"\n\nDetalle: {error}" if error else ""
    return f"{causa}{detalle}\n\nEl archivo LEEME de la carpeta de la extracción explica qué pasó."


class ScraperWindow:
    """Ventana principal de la aplicación: URL, tipo de extracción y un botón.

    Conserva la carpeta de salida elegida (opciones avanzadas) y el resultado de
    la última ejecución para los botones de la tarjeta de resultado.
    """
    def __init__(self, root: tk.Tk):
        """Inicializa la ventana y construye sus controles.

        Args:
            root: ventana raíz de Tkinter.
        """
        self.root = root
        self.root.title("Web Scraper Inteligente")
        width = min(1500, max(1000, root.winfo_screenwidth() - 120))
        height = min(900, max(680, root.winfo_screenheight() - 120))
        x = max(0, (root.winfo_screenwidth() - width) // 2)
        y = max(0, (root.winfo_screenheight() - height) // 3)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(980, 640)
        self.output_directory = Path.cwd() / "extracciones"
        self.ultimo_outcome = None
        self.ultima_carpeta: Path | None = None
        self._started_at = 0.0
        self._timer_running = False
        self._placeholder_activo = False
        self._step_states = ["pending"] * len(STEP_TITLES)
        # Canal con el hilo del scraper para los avisos de CAPTCHA: el hilo
        # deja solicitudes en una cola y la interfaz las consulta con root.after.
        self.canal_captcha = CanalIntervencion()
        self._configure_style()
        self._build()
        self._poll_captcha()

    # ------------------------------------------------------------------ estilo
    def _configure_style(self) -> None:
        """Aplica el tema ``clam`` y estilos modernos (colores, tipografía, botones)."""
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        self.root.configure(bg=PAGE_BG)
        style.configure(".", font=(FONT, 10), background=PAGE_BG)
        style.configure("TFrame", background=PAGE_BG)
        style.configure("TLabel", background=PAGE_BG)
        style.configure("TCheckbutton", background=PAGE_BG)
        style.configure("TLabelframe", background=PAGE_BG, bordercolor="#c9d1de")
        style.configure("TLabelframe.Label", background=PAGE_BG, foreground=HEADER_BG,
                        font=(FONT, 10, "bold"))
        style.configure("TButton", padding=(12, 6))
        style.configure("Accent.TButton", background=ACCENT, foreground="white",
                        font=(FONT, 10, "bold"), padding=(16, 8))
        style.map("Accent.TButton", background=[("active", "#1858b8"), ("disabled", "#9db7e0")],
                  foreground=[("disabled", "#eef2fa")])
        style.configure("Run.TButton", background="#1a7f37", foreground="white",
                        font=(FONT, 10, "bold"), padding=(16, 8))
        style.map("Run.TButton", background=[("active", "#146c2e"), ("disabled", "#9fcfae")],
                  foreground=[("disabled", "#eef2fa")])
        style.configure("Step.Horizontal.TProgressbar", troughcolor="#dde3ee", background=ACCENT, thickness=14)

    # --------------------------------------------------------------- construcción
    def _build(self) -> None:
        """Crea el encabezado, el panel de entrada (URL, tipo, botón) y el panel de progreso."""
        header = tk.Frame(self.root, bg=HEADER_BG)
        header.pack(fill="x")
        tk.Label(header, text="Web Scraper Inteligente", bg=HEADER_BG, fg="white",
                 font=(FONT, 20, "bold")).pack(side="left", padx=20, pady=(12, 12))
        tk.Label(header, text="Pega una URL, elige el tipo y extrae todo",
                 bg=HEADER_BG, fg="#b8c4de", font=(FONT, 11)).pack(side="left", padx=8)

        body = ttk.Frame(self.root, padding=12)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=4, uniform="cols")
        body.columnconfigure(1, weight=5, uniform="cols")
        body.rowconfigure(0, weight=1)
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew")
        self._build_entrada(left)
        self._build_progress(right)

    def _build_entrada(self, parent: ttk.Frame) -> None:
        """Panel izquierdo: URL, tipo de extracción, botón «Extraer todo» y opciones avanzadas cerradas."""
        parent.columnconfigure(0, weight=1)
        caja = ttk.LabelFrame(parent, text=" Extracción ", padding=14)
        caja.grid(row=0, column=0, sticky="ew")
        caja.columnconfigure(0, weight=1)

        ttk.Label(caja, text="Dirección de la página (URL)", font=(FONT, 11, "bold")).grid(
            row=0, column=0, sticky="w")
        self.url = ttk.Entry(caja, font=(FONT, 11))
        self.url.grid(row=1, column=0, sticky="ew", pady=(4, 12), ipady=4)
        self._poner_placeholder()
        self.url.bind("<FocusIn>", self._quitar_placeholder)
        self.url.bind("<FocusOut>", lambda _e: self._poner_placeholder())
        self.url.bind("<Return>", lambda _e: self._run())

        ttk.Label(caja, text="Tipo de extracción", font=(FONT, 11, "bold")).grid(row=2, column=0, sticky="w")
        self.method = ttk.Combobox(
            caja, values=self._etiquetas_tipos(), state="readonly", font=(FONT, 11),
        )
        self.method.current(0)
        self.method.grid(row=3, column=0, sticky="ew", pady=(4, 4))
        self.method.bind("<<ComboboxSelected>>", self._al_elegir_tipo)
        self.tipo_ayuda = ttk.Label(
            caja, foreground="#4a5568", wraplength=420, justify="left",
            text="Siempre se guardan CSV, Excel, JSON y SQLite, con el nombre del sitio en cada archivo.",
        )
        self.tipo_ayuda.grid(row=4, column=0, sticky="w", pady=(0, 14))

        self.run_button = ttk.Button(caja, text="Extraer todo", style="Run.TButton", command=self._run)
        self.run_button.grid(row=5, column=0, sticky="ew", ipady=10)

        # --- Opciones avanzadas (cerradas por defecto)
        self.avanzadas_abiertas = False
        self.avanzadas_boton = ttk.Button(parent, text="▸ Opciones avanzadas", command=self._alternar_avanzadas)
        self.avanzadas_boton.grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.avanzadas = ttk.Frame(parent, padding=(8, 6))
        self.avanzadas.columnconfigure(1, weight=1)
        ttk.Label(self.avanzadas, text="Carpeta de extracciones:").grid(row=0, column=0, sticky="w")
        self.output_label = ttk.Label(self.avanzadas, text=str(self.output_directory), foreground="#4a5568")
        self.output_label.grid(row=0, column=1, sticky="w", padx=8)
        ttk.Button(self.avanzadas, text="Cambiar…", command=self._choose_directory).grid(row=0, column=2)
        self.extraer_dom = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self.avanzadas, text="Jerarquía DOM completa (un registro por elemento de la página)",
            variable=self.extraer_dom,
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

        # --- Tarjeta de resultado (aparece al terminar)
        self.result_frame = ttk.LabelFrame(parent, text=" Resultado ", padding=10)
        self.result_frame.columnconfigure(0, weight=1)
        self.result_label = tk.Label(
            self.result_frame, text="", anchor="w", justify="left", wraplength=430,
            bg=PAGE_BG, fg="#1f2937", font=(FONT, 10),
        )
        self.result_label.grid(row=0, column=0, columnspan=4, sticky="ew")
        botones = ttk.Frame(self.result_frame)
        botones.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(8, 0))
        self.open_folder_button = ttk.Button(botones, text="Abrir carpeta", command=self._open_run_folder)
        self.open_leeme_button = ttk.Button(botones, text="Abrir LEEME", command=self._open_leeme)
        self.open_excel_button = ttk.Button(botones, text="Abrir Excel", command=self._open_excel)
        self.open_central_button = ttk.Button(botones, text="Abrir base central", command=self._open_central)
        for boton in (self.open_folder_button, self.open_leeme_button, self.open_excel_button,
                      self.open_central_button):
            boton.pack(side="left", padx=(0, 6))

    # ------------------------------------------------------------ entrada de datos
    def _etiquetas_tipos(self) -> list[str]:
        """Etiquetas del selector (Playwright se marca si no está instalado)."""
        return [
            ETIQUETA_SIN_PLAYWRIGHT if metodo == AcquisitionMethod.PLAYWRIGHT and not playwright_instalado()
            else etiqueta
            for etiqueta, metodo in TIPOS_EXTRACCION
        ]

    def _metodo_elegido(self) -> AcquisitionMethod:
        """Método de adquisición que corresponde a la opción elegida."""
        return TIPOS_EXTRACCION[self.method.current()][1]

    def _al_elegir_tipo(self, _evento=None) -> None:
        """Muestra una ayuda corta del tipo elegido y avisa si Playwright no está instalado."""
        metodo = self._metodo_elegido()
        if metodo == AcquisitionMethod.PLAYWRIGHT and not playwright_instalado():
            messagebox.showinfo(
                "Playwright no instalado",
                "Playwright no está instalado en este equipo. Instálalo con:\n\n"
                "  pip install playwright\n  python -m playwright install chromium\n\n"
                "Mientras tanto se usará el modo Automático.",
            )
            self.method.current(0)
            metodo = AcquisitionMethod.AUTO
        ayudas = {
            AcquisitionMethod.AUTO: "Prueba primero Requests y cambia solo a un navegador si la página usa JavaScript.",
            AcquisitionMethod.REQUESTS: "Rápido y ligero: sirve para páginas cuyo contenido ya viene en el HTML.",
            AcquisitionMethod.SELENIUM: "Abre Chrome (sin ventana) para páginas que cargan datos con JavaScript.",
            AcquisitionMethod.PLAYWRIGHT: "Abre Chromium (sin ventana) para páginas que cargan datos con JavaScript.",
            AcquisitionMethod.API: "Solo para un endpoint JSON para el que tienes autorización.",
        }
        self.tipo_ayuda.configure(text=ayudas[metodo])

    def _poner_placeholder(self) -> None:
        """Muestra el texto de ayuda en gris si la URL está vacía."""
        if not self.url.get().strip() and self.root.focus_get() is not self.url:
            self.url.delete(0, "end")
            self.url.insert(0, PLACEHOLDER)
            self.url.configure(foreground="#8a94a6")
            self._placeholder_activo = True

    def _quitar_placeholder(self, _evento=None) -> None:
        """Borra el texto de ayuda al escribir en la URL."""
        if self._placeholder_activo:
            self.url.delete(0, "end")
            self.url.configure(foreground="#1f2937")
            self._placeholder_activo = False

    def _url_escrita(self) -> str:
        """URL que escribió el usuario (vacía si solo se ve el texto de ayuda)."""
        return "" if self._placeholder_activo else self.url.get().strip()

    def _alternar_avanzadas(self) -> None:
        """Abre o cierra la sección «Opciones avanzadas»."""
        self.avanzadas_abiertas = not self.avanzadas_abiertas
        if self.avanzadas_abiertas:
            self.avanzadas.grid(row=2, column=0, sticky="ew")
            self.avanzadas_boton.configure(text="▾ Opciones avanzadas")
        else:
            self.avanzadas.grid_remove()
            self.avanzadas_boton.configure(text="▸ Opciones avanzadas")

    def _build_progress(self, parent: ttk.Frame) -> None:
        """Panel derecho: progreso del flujo (barra, pasos, escenario) y registro de salida."""
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(1, weight=1)

        panel = ttk.LabelFrame(parent, text=" Progreso del flujo ", padding=10)
        panel.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        panel.columnconfigure(0, weight=1)

        top = ttk.Frame(panel)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        self.progress_bar = ttk.Progressbar(
            top, style="Step.Horizontal.TProgressbar", mode="determinate", maximum=100
        )
        self.progress_bar.grid(row=0, column=0, sticky="ew")
        self.progress_text = ttk.Label(top, text="0 / 9", font=(FONT, 10, "bold"), width=6)
        self.progress_text.grid(row=0, column=1, padx=(8, 0))
        self.elapsed_label = ttk.Label(top, text="⏱ 00:00", font=(FONT, 10), width=9)
        self.elapsed_label.grid(row=0, column=2)

        self.step_icons: list[tk.Label] = []
        self.step_names: list[tk.Label] = []
        stepper = tk.Frame(panel, bg="white", highlightbackground="#c9d1de", highlightthickness=1)
        stepper.grid(row=1, column=0, sticky="ew", pady=8)
        for index, title in enumerate(STEP_TITLES, start=1):
            icon_text, color = STATUS_STYLE["pending"]
            icon = tk.Label(stepper, text=icon_text, fg=color, bg="white", font=(FONT, 13), width=3)
            icon.grid(row=index - 1, column=0, sticky="w", padx=(6, 0))
            name = tk.Label(stepper, text=f"{index}. {title}", fg=color, bg="white",
                            font=(FONT, 11), anchor="w")
            name.grid(row=index - 1, column=1, sticky="ew", padx=4, pady=1)
            self.step_icons.append(icon)
            self.step_names.append(name)
        stepper.columnconfigure(1, weight=1)

        self.detail_label = tk.Label(
            panel, text="Listo. Pega una URL y pulsa «Extraer todo».", anchor="w",
            justify="left", wraplength=600, bg=PAGE_BG, fg="#1f2937", font=(FONT, 10),
        )
        self.detail_label.grid(row=2, column=0, sticky="ew")
        self.scenario_label = tk.Label(
            panel, text="Escenario detectado / Estrategia: —", anchor="w", justify="left",
            wraplength=600, bg="#e8f0fe", fg=HEADER_BG, font=(FONT, 11, "bold"), padx=8, pady=6,
        )
        self.scenario_label.grid(row=3, column=0, sticky="ew", pady=(8, 0))

        log_frame = ttk.LabelFrame(parent, text=" Registro de eventos, diagnóstico e informe ", padding=6)
        log_frame.grid(row=1, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.output = tk.Text(log_frame, height=12, wrap="word", state="disabled",
                              font=("Consolas", 10), relief="flat", bg="#0f172a", fg="#e2e8f0")
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.output.yview)
        self.output.configure(yscrollcommand=scrollbar.set)
        self.output.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        for status, (_, color) in STATUS_STYLE.items():
            self.output.tag_configure(status, foreground={
                "pending": "#94a3b8", "running": "#7cb7ff", "done": "#6ee7a0",
                "error": "#ff8a8a", "blocked": "#fbbf24",
            }[status])
        self.output.tag_configure("time", foreground="#64748b")

    # ------------------------------------------------------------------ progreso
    def _reset_progress(self) -> None:
        """Deja los 9 pasos en pendiente y reinicia barra, escenario, detalle y temporizador."""
        self._step_states = ["pending"] * len(STEP_TITLES)
        for index in range(len(STEP_TITLES)):
            self._paint_step(index, "pending")
        self.progress_bar.configure(value=0)
        self.progress_text.configure(text=f"0 / {len(STEP_TITLES)}")
        self.detail_label.configure(text="Iniciando...", fg="#1f2937")
        self.scenario_label.configure(text="Escenario detectado / Estrategia: —",
                                      bg="#e8f0fe", fg=HEADER_BG)
        self._started_at = time.monotonic()
        self.elapsed_label.configure(text="⏱ 00:00")

    def _paint_step(self, index: int, status: str) -> None:
        """Aplica icono y color del estado ``status`` al paso ``index`` (base 0)."""
        icon, color = STATUS_STYLE[status]
        self.step_icons[index].configure(text=icon, fg=color)
        self.step_names[index].configure(fg=color, font=(FONT, 11, "bold" if status != "pending" else "normal"))

    def _progress_callback(self, step: int, total: int, title: str, detail: str, status: str) -> None:
        """Callback de ``app`` (hilo de trabajo): reenvía el evento al hilo de Tkinter."""
        self.root.after(0, self._on_progress, step, total, title, detail, status)

    def _on_progress(self, step: int, total: int, title: str, detail: str, status: str) -> None:
        """Actualiza stepper, barra, detalle, escenario y registro (hilo de Tkinter)."""
        index = step - 1
        self._step_states[index] = status
        self._paint_step(index, status)
        finished = sum(1 for state in self._step_states if state == "done")
        partial = 0.5 if status == "running" else 0
        self.progress_bar.configure(value=min(100, (finished + partial) * 100 / total))
        self.progress_text.configure(text=f"{finished} / {total}")
        color = STATUS_STYLE[status][1]
        first_line = detail.splitlines()[0] if detail else ""
        self.detail_label.configure(text=f"Paso {step}: {title} — {first_line}", fg=color)
        if step == 3 and status in {"done", "blocked"}:
            lines = detail.splitlines()
            summary = lines[0].replace("Escenario:", "Escenario detectado:", 1).replace(
                "| Estrategia recomendada:", "/ Estrategia:", 1)
            reason = f"\n{lines[1]}" if len(lines) > 1 else ""
            if status == "blocked":
                self.scenario_label.configure(
                    text=f"⛔ INCIDENCIA — {summary}{reason}", bg="#fff4e5", fg="#b45309")
            else:
                self.scenario_label.configure(text=f"{summary}{reason}", bg="#e6f6ec", fg="#14532d")
        label = f"[{step}/{total}] {title}: " + detail.replace("\n", " | ")
        self._log(label, status)

    def _log(self, message: str, tag: str = "running") -> None:
        """Añade una línea con marca de tiempo al registro (no borra el contenido previo)."""
        self.output.configure(state="normal")
        self.output.insert("end", datetime.now().strftime("[%H:%M:%S] "), "time")
        self.output.insert("end", f"{STATUS_STYLE.get(tag, ('', ''))[0]} {message}\n", tag)
        self.output.see("end")
        self.output.configure(state="disabled")

    def _tick(self) -> None:
        """Actualiza el tiempo transcurrido mientras hay una tarea en curso."""
        if not self._timer_running:
            return
        elapsed = int(time.monotonic() - self._started_at)
        self.elapsed_label.configure(text=f"⏱ {elapsed // 60:02d}:{elapsed % 60:02d}")
        self.root.after(250, self._tick)

    def _start_task(self, name: str) -> None:
        """Prepara la interfaz para una tarea: limpia el registro, reinicia el progreso y el reloj."""
        self._set_busy(True)
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.configure(state="disabled")
        self._reset_progress()
        self._log(f"Inicio: {name}", "running")
        self._timer_running = True
        self._tick()

    def _finish_task(self) -> None:
        """Detiene el reloj y habilita los botones."""
        self._timer_running = False
        elapsed = int(time.monotonic() - self._started_at)
        self.elapsed_label.configure(text=f"⏱ {elapsed // 60:02d}:{elapsed % 60:02d}")
        self._set_busy(False)

    def _config(self) -> ScrapeConfig:
        """Construye y valida la configuración «extraer todo» desde la URL y el tipo.

        Returns:
            Configuración validada con los valores automáticos.

        Raises:
            ValueError: si la URL no es válida o falta la confirmación de API.
        """
        url = self._url_escrita()
        if not url:
            raise ValueError("Escribe la dirección (URL) de la página que quieres extraer.")
        if "://" not in url:
            url = "https://" + url
        metodo = self._metodo_elegido()
        autorizado = False
        if metodo == AcquisitionMethod.API:
            autorizado = messagebox.askyesno(
                "Endpoint API autorizado",
                "El tipo «API JSON» consulta directamente un endpoint.\n\n"
                "¿Confirmas que tienes autorización para usar este endpoint?",
            )
            if not autorizado:
                raise ValueError("Sin confirmar la autorización no se consulta un endpoint API.")
        return config_extraer_todo(
            url, metodo, authorized_api=autorizado, extraer_dom=self.extraer_dom.get(),
        )

    def _run(self) -> None:
        """Botón «Extraer todo» (o Enter): ejecuta ``run_job`` (9 pasos) en un hilo aparte.

        Ante ``RunFailure`` (robots.txt, CAPTCHA, 401/403/429, login) muestra un mensaje
        amable y el informe con el error.
        """
        if str(self.run_button.cget("state")) == "disabled":
            return
        try:
            config = self._config()
        except ValueError as exc:
            messagebox.showerror("No se puede extraer", self._mensaje_url(exc))
            return
        self.result_frame.grid_remove()
        self._start_task(f"extracción de {config.url} ({etiqueta_sitio(config.url)})")

        def worker() -> None:
            try:
                outcome = run_job(
                    config, self.output_directory,
                    progress=self._progress_callback,
                    canal_captcha=self.canal_captcha,
                )
                self.root.after(0, self._show_outcome, outcome)
            except RunFailure as exc:
                self.root.after(0, self._show_outcome, exc.outcome)
            except Exception as exc:
                self.root.after(0, self._log, f"Error: {exc}", "error")
                self.root.after(0, lambda: messagebox.showerror(
                    "No se pudo extraer", mensaje_amable(str(exc), "fallida")))
            finally:
                self.root.after(0, self._finish_task)

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _mensaje_url(error: Exception) -> str:
        """Mensaje claro para una URL o configuración no válida."""
        texto = str(error)
        if "http" in texto.lower() and "host" in texto.lower():
            return ("La dirección no es válida. Debe empezar con http:// o https:// y tener un sitio, "
                    "por ejemplo https://www.ejemplo.com/datos")
        return texto

    def _show_outcome(self, outcome) -> None:
        """Muestra la tarjeta de resultado y el detalle en el registro; avisa si hubo bloqueo."""
        report = outcome.report
        self.ultimo_outcome = outcome
        self.ultima_carpeta = outcome.carpeta
        ok = report.status in {"completed", "cancelled"}
        principal = report.principal()
        self._log(f"Estado: {report.estado}" + (f" — {report.error}" if report.error else ""), "done" if ok else "error")
        for item in report.files:
            self._log(f"  {item['archivo']}: {item.get('tipo', '')}", "running")
        for aviso in report.warnings:
            self._log(f"Aviso: {aviso}", "blocked")
        lineas = [
            f"Sitio: {report.etiqueta}  ({report.source_url})",
            f"Estado: {report.estado}",
        ]
        if principal:
            lineas.append(f"Conjunto principal: {principal['nombre']} — {principal['registros']} registros, "
                          f"{len(principal['columnas'])} columnas")
            lineas.append(f"Conjuntos de datos: {len(report.conjuntos)}; páginas visitadas: {report.pages_visited}")
        if outcome.carpeta:
            lineas.append(f"Carpeta: {outcome.carpeta}")
        self.result_label.configure(text="\n".join(lineas), fg="#14532d" if ok else "#b45309")
        hay_datos = bool(principal) and ok
        for boton, activo in (
            (self.open_folder_button, bool(outcome.carpeta)), (self.open_leeme_button, bool(outcome.carpeta)),
            (self.open_excel_button, hay_datos), (self.open_central_button, bool(outcome.carpeta)),
        ):
            boton.configure(state="normal" if activo else "disabled")
        self.result_frame.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        self._log("Resultado: " + " | ".join(lineas), "done" if ok else "blocked")
        if not ok:
            messagebox.showwarning("Extracción no completada", mensaje_amable(report.error, report.estado))

    def _open_path(self, path: Path | None) -> None:
        """Abre un archivo o carpeta con el programa predeterminado del sistema."""
        if path is None or not path.exists():
            messagebox.showinfo("Abrir", "Ese archivo no existe en esta extracción.")
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
        except OSError as exc:
            messagebox.showerror("Abrir", f"No se pudo abrir {path}: {exc}")

    def _open_run_folder(self) -> None:
        """Botón «Abrir carpeta»."""
        self._open_path(self.ultima_carpeta)

    def _open_leeme(self) -> None:
        """Botón «Abrir LEEME»: el reporte legible de la última extracción."""
        self._open_path(self.ultimo_outcome.leeme_path if self.ultimo_outcome else None)

    def _open_excel(self) -> None:
        """Botón «Abrir Excel»: el dataset de la última extracción."""
        self._open_path(self.ultimo_outcome.excel_path if self.ultimo_outcome else None)

    def _open_central(self) -> None:
        """Botón «Abrir base central»: ``extracciones.sqlite`` (o su carpeta si no hay visor asociado)."""
        self._open_path(self.ultimo_outcome.base_central_path if self.ultimo_outcome else None)

    # ------------------------------------------------------- CAPTCHA (intervención)
    def _poll_captcha(self) -> None:
        """Revisa cada 200 ms si el hilo del scraper pidió intervención (hilo de Tkinter)."""
        solicitud = self.canal_captcha.siguiente()
        if solicitud is not None:
            self._show_captcha_dialog(solicitud)
        self.root.after(200, self._poll_captcha)

    def _show_captcha_dialog(self, solicitud: SolicitudCaptcha) -> None:
        """Muestra el aviso modal de CAPTCHA con Continuar / Omitir / Cancelar.

        El modal no bloquea el bucle de Tkinter (la ventana sigue respondiendo);
        el hilo del scraper es el que espera la respuesta. Si vence el plazo, el
        modal se cierra solo y el scraper trata la página como omitida.
        """
        dialog = tk.Toplevel(self.root)
        dialog.title("CAPTCHA detectado")
        dialog.configure(bg=PAGE_BG)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text="⛔ Se requiere intervención humana", bg=PAGE_BG, fg="#b45309",
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(frame, text=solicitud.mensaje, bg=PAGE_BG, fg="#1f2937", font=(FONT, 10),
                 justify="left", wraplength=520).pack(anchor="w", pady=(8, 8))
        countdown = tk.Label(frame, text="", bg=PAGE_BG, fg="#4a5568", font=(FONT, 10))
        countdown.pack(anchor="w", pady=(0, 10))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")

        def answer(decision: Decision) -> None:
            if solicitud.responder(decision):
                self._log(f"Usuario eligió «{decision.value}» ante el CAPTCHA en {solicitud.url}", "blocked")
            dialog.grab_release()
            dialog.destroy()

        ttk.Button(buttons, text="Continuar", style="Run.TButton",
                   command=lambda: answer(Decision.CONTINUAR)).pack(side="left")
        ttk.Button(buttons, text="Omitir esta página",
                   command=lambda: answer(Decision.OMITIR)).pack(side="left", padx=8)
        ttk.Button(buttons, text="Cancelar extracción",
                   command=lambda: answer(Decision.CANCELAR)).pack(side="left")
        # Cerrar con la X no decide nada: hay que elegir una opción o esperar el plazo.
        dialog.protocol("WM_DELETE_WINDOW", dialog.bell)

        def tick() -> None:
            if not dialog.winfo_exists():
                return
            if solicitud.cerrada:
                self._log(f"Tiempo de espera agotado para el CAPTCHA en {solicitud.url}; se omite.", "blocked")
                dialog.grab_release()
                dialog.destroy()
                return
            remaining = solicitud.segundos_restantes()
            countdown.configure(text=f"Tiempo restante: {remaining // 60:02d}:{remaining % 60:02d}")
            dialog.after(500, tick)

        tick()
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_height()) // 3
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
        dialog.grab_set()
        dialog.lift()

    def _choose_directory(self) -> None:
        """Permite elegir la carpeta base de las extracciones."""
        selected = filedialog.askdirectory(initialdir=self.output_directory)
        if selected:
            self.output_directory = Path(selected)
            self.output_label.configure(text=selected)

    def _set_busy(self, busy: bool) -> None:
        """Habilita o deshabilita el botón y el selector mientras hay una tarea en curso."""
        self.run_button.configure(state="disabled" if busy else "normal")
        self.method.configure(state="disabled" if busy else "readonly")


def main() -> None:
    """Crea la ventana raíz y arranca el bucle de eventos de Tkinter."""
    root = tk.Tk()
    ScraperWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
