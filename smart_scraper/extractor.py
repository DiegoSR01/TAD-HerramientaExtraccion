"""Adquisición de contenido: HTTP (Requests), Selenium, Playwright y API autorizada.

Rol en la arquitectura: módulo de adquisición/navegación. Obtiene el HTML o
JSON de la página (``acquire_page``), delega la selección de datos en
``selection`` (``extract_page``) y gestiona la paginación acotada
(``scrape``). Con Selenium o Playwright controla un navegador real: espera la
carga, hace clic en "cargar más" y se desplaza un número limitado de veces.

Seguridad: ante formularios de autenticación o respuestas 401/403/429 se
lanza ``AccessRestrictionError`` y se detiene la navegación. Ante un CAPTCHA
con navegador real y un canal hacia la interfaz, la extracción se pausa para
que una persona lo resuelva a mano (``intervencion``); sin ese canal, o en modo
Requests/API, se detiene igual que antes. El módulo nunca intenta resolver ni
evadir esas restricciones. Solo se sigue
paginación del mismo host y siempre con límites de páginas, registros y bytes.

Resultado: ya no es una sola tabla anónima, sino varios ``ConjuntoDatos`` (ver
``conjuntos`` y ``fuentes``): los registros repetidos de la página, las tablas,
el JSON embebido, los metadatos, los enlaces, etc., y las respuestas JSON (XHR/Fetch)
que el navegador captura de la propia página (clave en aplicaciones de una sola
página). El método ``auto`` empieza con Requests y cambia solo a un navegador
cuando la página se genera con JavaScript.
"""

from __future__ import annotations

import base64
import importlib.util
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .config import AcquisitionMethod, ScrapeConfig
from .inspector import (
    MAX_HTML_BYTES,
    InspectionError,
    InspectedPage,
    InspectionReport,
    detectar_captcha,
    diagnose,
    inspect_url,
)
from . import fuentes
from .autoselect import SELECTOR_PROPIO, EstructuraDetectada, detectar_estructura
from .conjuntos import ConjuntoDatos
from .jerarquia import MAX_NODOS_DOM, extraer_jerarquia_dom
from .intervencion import ExtraccionCancelada, IntervencionHumana, PaginaOmitida, Resultado
from .selection import parse_json_body, select_html, select_json


class AccessRestrictionError(RuntimeError):
    """Señal de bloqueo, CAPTCHA o autenticación que requiere acción legítima.

    Cuando se lanza, la ejecución se detiene y se informa al usuario; no se
    reintenta ni se intenta eludir la restricción.
    """


@dataclass
class AcquisitionResult:
    """Resultado de ``scrape``.

    Atributos:
        records: registros crudos del conjunto principal (sin limpiar); es el mismo
            contenido que ``conjuntos[i].registros`` del que tiene ``principal=True``.
        final_url: última URL visitada.
        methods_used: métodos de adquisición empleados.
        pages_visited: número de páginas procesadas.
        skipped_urls: páginas omitidas por CAPTCHA (decisión del usuario o tiempo agotado).
        cancelled: ``True`` si el usuario canceló la extracción desde el aviso de CAPTCHA.
        estructura: selectores detectados automáticamente (``None`` si no hubo detección).
        conjuntos: todos los conjuntos de datos extraídos; exactamente uno con
            ``principal=True`` si hay algún dato.
        avisos: advertencias para el reporte (cambio automático a un navegador,
            endpoints JSON hallados, navegador no disponible...).
        endpoints: URL de los endpoints JSON capturados del tráfico de la página.
    """
    records: list[dict[str, Any]]
    final_url: str
    methods_used: list[str] = field(default_factory=list)
    pages_visited: int = 0
    skipped_urls: list[str] = field(default_factory=list)
    cancelled: bool = False
    estructura: EstructuraDetectada | None = None
    conjuntos: list[ConjuntoDatos] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    endpoints: list[str] = field(default_factory=list)

    @property
    def principal(self) -> ConjuntoDatos | None:
        """El conjunto marcado como principal, si existe."""
        return next((c for c in self.conjuntos if c.principal), None)


def acquire_page(config: ScrapeConfig, inspected: InspectedPage | None = None) -> str | bytes:
    """Obtiene el cuerpo de una página según el método configurado.

    Con Requests/API reutiliza la inspección previa (o hace una solicitud GET
    acotada); con Selenium/Playwright abre un navegador. Se detiene si el
    diagnóstico marca bloqueo (401/403/429/CAPTCHA).

    Args:
        config: configuración de la ejecución.
        inspected: página ya inspeccionada, para no repetir la solicitud.

    Returns:
        HTML (``str``) renderizado o cuerpo crudo (``bytes``) de la respuesta.

    Raises:
        AccessRestrictionError: si el acceso está restringido.
        InspectionError: si el sitio responde HTTP >= 400 o excede el tamaño.
        ValueError: si el contenido no coincide con el método elegido o el
            método no está soportado.
    """
    if inspected and inspected.report.blocked:
        raise AccessRestrictionError("; ".join(inspected.report.warnings) or "Acceso restringido.")
    if config.method in {AcquisitionMethod.REQUESTS, AcquisitionMethod.API, AcquisitionMethod.AUTO}:
        page = inspected or inspect_url(config.url, config.timeout_seconds, config.headers)
        if page.report.blocked:
            raise AccessRestrictionError("; ".join(page.report.warnings) or "Acceso restringido.")
        if page.report.status_code >= 400:
            raise InspectionError(f"El sitio respondió HTTP {page.report.status_code}; no se extrajeron datos.")
        if config.method == AcquisitionMethod.API and "json" not in page.report.content_type.lower():
            try:
                parse_json_body(page.body, page.encoding)
            except (ValueError, UnicodeDecodeError) as exc:
                raise ValueError("El endpoint autorizado no devolvió un documento JSON válido.") from exc
        if (
            config.method in {AcquisitionMethod.REQUESTS, AcquisitionMethod.AUTO}
            and page.report.content_type
            and not any(token in page.report.content_type.lower() for token in ("text/html", "application/xhtml"))
        ):
            raise ValueError("La respuesta no es HTML; selecciona el método API si es JSON.")
        return page.body
    if config.method == AcquisitionMethod.SELENIUM:
        return _acquire_selenium(config)
    if config.method == AcquisitionMethod.PLAYWRIGHT:
        return _acquire_playwright(config)
    raise ValueError(f"Método de adquisición no soportado: {config.method}")


def extract_page(config: ScrapeConfig, body: str | bytes) -> list[dict[str, Any]]:
    """Convierte el cuerpo de una página en registros usando las reglas de campos.

    Para API interpreta JSON; para HTML verifica que no haya CAPTCHA y aplica
    los selectores CSS.

    Args:
        config: configuración con selectores, campos y límite de registros.
        body: contenido obtenido por ``acquire_page``.

    Returns:
        Lista de registros (diccionarios nombre-valor).

    Raises:
        AccessRestrictionError: si se detecta un CAPTCHA/challenge.
        ValueError: si el JSON o la ruta de registros no son válidos.
    """
    if config.method == AcquisitionMethod.API:
        payload = parse_json_body(body if isinstance(body, bytes) else body.encode("utf-8"))
        return select_json(payload, config.fields, config.json_records_path, config.max_records)
    html = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body
    report = diagnose(config.url, 200, "text/html", html.encode("utf-8"))
    if report.captcha_detected:
        raise AccessRestrictionError(_CAPTCHA_MSG)
    if config.extraer_dom:
        return extraer_jerarquia_dom(html, config.url, MAX_NODOS_DOM)
    return select_html(html, config.item_selector, config.fields, config.max_records, base_url=config.url)


BROWSER_METHODS = {AcquisitionMethod.SELENIUM, AcquisitionMethod.PLAYWRIGHT}
_CAPTCHA_MSG = "Se detectó un CAPTCHA/challenge; no se intentará resolver."
_AUTH_MSG = "Se detectó un formulario de autenticación; se detuvo el navegador."


def captcha_atendible(report: InspectionReport, method: AcquisitionMethod, hay_intervencion: bool) -> bool:
    """Indica si un bloqueo por CAPTCHA puede pasar a intervención humana.

    Solo aplica con navegador real (Selenium/Playwright), con un canal hacia la
    interfaz y cuando el bloqueo se debe únicamente al CAPTCHA (no a 401/403/429).
    En modo Requests/API no hay ventana donde resolverlo: se sigue deteniendo.
    """
    return (
        hay_intervencion
        and method in BROWSER_METHODS
        and report.captcha_detected
        and not report.robots_bloqueado
        and report.status_code not in {401, 403, 429}
    )


class _BrowserSession:
    """Navegador que permanece abierto durante toda la ejecución.

    Conserva sesión, cookies y página actual entre páginas y durante la pausa
    por CAPTCHA. Las subclases implementan las operaciones de Selenium o
    Playwright; aquí está el flujo común de ``adquirir`` y la vigilancia.
    """

    def __init__(self, config: ScrapeConfig, intervencion: IntervencionHumana | None = None):
        self.config = config
        self.headless = config.headless
        self.intervencion = intervencion
        # Respuestas JSON (XHR/Fetch) de la última página: lista de (url, JSON decodificado).
        self.capturas: list[tuple[str, Any]] = []
        self._lanzar(self.headless)
        if intervencion is not None:
            intervencion.vincular(self._captcha_presente, self.asegurar_visible)

    # Espera a que el DOM se estabilice (sitios que cargan datos tras el "load").
    INTERVALO_ESTABLE = 0.5  # segundos entre lecturas del DOM
    LECTURAS_ESTABLES = 3  # lecturas seguidas sin cambios para darlo por cargado
    ESPERA_MAXIMA = 10.0  # tope (también acotado por timeout_seconds)

    def esperar_estable(self, maximo: float | None = None) -> None:
        """Espera hasta que el DOM deje de cambiar, con un tope de tiempo.

        Las aplicaciones de una sola página (Angular, React, Vue) terminan de
        pintar el contenido después de ``readyState``: se lee el tamaño del DOM
        cada ``INTERVALO_ESTABLE`` segundos y se continúa cuando no cambia en
        ``LECTURAS_ESTABLES`` lecturas seguidas o al llegar al tope.
        """
        tope = maximo if maximo is not None else min(self.config.timeout_seconds, self.ESPERA_MAXIMA)
        limite = time.monotonic() + tope
        anterior, iguales = -1, 0
        while time.monotonic() < limite:
            try:
                actual = len(self.html())
            except Exception:
                return
            if actual == anterior:
                iguales += 1
                if iguales >= self.LECTURAS_ESTABLES - 1:
                    return
            else:
                anterior, iguales = actual, 0
            time.sleep(self.INTERVALO_ESTABLE)

    # --- operaciones propias de cada motor -------------------------------
    def _lanzar(self, headless: bool) -> None:
        raise NotImplementedError

    def _navegar(self, url: str) -> None:
        raise NotImplementedError

    def _documento(self) -> object:
        """Objeto que entiende ``detectar_captcha`` (driver o página)."""
        raise NotImplementedError

    def html(self) -> str:
        raise NotImplementedError

    def _clic_cargar_mas(self) -> bool:
        raise NotImplementedError

    def _desplazar(self) -> None:
        raise NotImplementedError

    def _relanzar_visible(self) -> None:
        raise NotImplementedError

    def cerrar(self) -> None:
        raise NotImplementedError

    def _esperar_red(self) -> None:
        """Deja terminar las solicitudes XHR/Fetch en curso (por defecto no hace nada)."""

    def _recolectar_json(self) -> list[tuple[str, Any]]:
        """Respuestas JSON (XHR/Fetch) vistas por el navegador (por defecto ninguna)."""
        return []

    # --- flujo común ------------------------------------------------------
    def _captcha_presente(self) -> bool:
        return detectar_captcha(self._documento())

    def asegurar_visible(self) -> bool:
        """Relanza en modo visible (copiando cookies) si estaba en headless.

        Returns:
            ``True`` si hubo que relanzar el navegador.
        """
        if not self.headless:
            return False
        self._relanzar_visible()
        self.headless = False
        return True

    def html_seguro(self) -> str:
        """HTML actual, o cadena vacía si el navegador ya no responde."""
        try:
            return self.html()
        except Exception:
            return ""

    def vigilar(self, url: str) -> None:
        """Revisa la página tras cada navegación, clic, scroll o envío de formulario.

        Sin intervención humana se detiene como antes. Con intervención, pausa
        con ``esperar_intervencion_humana`` y continúa solo si el CAPTCHA se resolvió.

        Raises:
            AccessRestrictionError: CAPTCHA sin intervención disponible, o autenticación.
            PaginaOmitida: el usuario omitió la página o venció el tiempo de espera.
            ExtraccionCancelada: el usuario canceló la extracción.
        """
        if self._captcha_presente():
            if self.intervencion is None:
                raise AccessRestrictionError(_CAPTCHA_MSG)
            resultado = self.intervencion.esperar_intervencion_humana(url)
            if resultado == Resultado.CANCELADO:
                raise ExtraccionCancelada(url)
            if resultado in {Resultado.OMITIDO, Resultado.EXPIRADO}:
                raise PaginaOmitida(url, resultado)
        if diagnose(url, 200, "text/html", self.html().encode("utf-8")).authentication_detected:
            raise AccessRestrictionError(_AUTH_MSG)

    def adquirir(self, url: str) -> str:
        """Abre ``url`` en el navegador ya lanzado y devuelve el DOM final.

        Pasos: navegar, esperar a que el DOM se estabilice, vigilar, clics acotados en "cargar más" y
        desplazamientos acotados (vigilando tras cada uno), esperar a las solicitudes XHR/Fetch,
        capturar sus respuestas JSON (``capturas``) y leer el DOM.

        Raises:
            InspectionError: si el DOM supera ``MAX_HTML_BYTES``.
        """
        self._navegar(url)
        self.esperar_estable()
        self.vigilar(url)
        for _ in range(self.config.load_more_clicks):
            if not self._clic_cargar_mas():
                break  # ya no hay botón: no quedan más datos por cargar
            self.esperar_estable(3)
            self.vigilar(url)
        for _ in range(self.config.scroll_steps):
            self._desplazar()
            self.esperar_estable(3)
            self.vigilar(url)
        self._esperar_red()
        try:
            self.capturas = self._recolectar_json()
        except Exception:  # la captura es un extra: nunca debe romper la extracción
            self.capturas = []
        html = self.html()
        if len(html.encode("utf-8")) > MAX_HTML_BYTES:
            raise InspectionError(f"El DOM renderizado supera el límite de {MAX_HTML_BYTES} bytes.")
        return html


class _SeleniumSession(_BrowserSession):
    """Sesión de Selenium/Chrome."""

    def __init__(self, config: ScrapeConfig, intervencion: IntervencionHumana | None = None):
        # Importación diferida: Selenium es opcional y solo se exige si se usa este método.
        try:
            from selenium import webdriver
            from selenium.webdriver.support.ui import WebDriverWait
        except ImportError as exc:
            raise RuntimeError("Instala Selenium con `pip install selenium`.") from exc
        self._webdriver = webdriver
        self._wait = WebDriverWait
        super().__init__(config, intervencion)

    def _lanzar(self, headless: bool) -> None:
        options = self._webdriver.ChromeOptions()
        if headless:
            options.add_argument("--headless=new")  # headless moderno de Chrome
        options.add_argument("--disable-notifications")
        options.add_argument("--window-size=1280,900")
        # Registro de red: permite ver las respuestas XHR/Fetch JSON que usa la página.
        if hasattr(options, "set_capability"):
            options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
        self._entradas_log: list[dict] = []
        # Selenium Manager localiza/descarga el chromedriver adecuado.
        self.driver = self._webdriver.Chrome(options=options)
        self.driver.set_page_load_timeout(self.config.timeout_seconds)

    def _navegar(self, url: str) -> None:
        self.driver.get(url)
        # Espera explícita a que el documento esté "interactive" o "complete".
        self._wait(self.driver, self.config.timeout_seconds).until(
            lambda browser: browser.execute_script("return document.readyState") in {"interactive", "complete"}
        )

    def _documento(self) -> object:
        return self.driver

    def html(self) -> str:
        return self.driver.page_source

    def _clic_cargar_mas(self) -> bool:
        buttons = self.driver.find_elements("css selector", self.config.load_more_selector)
        if not buttons:
            return False
        buttons[0].click()
        time.sleep(1)  # pausa cortés para dejar que cargue el contenido
        return True

    def _desplazar(self) -> None:
        self.driver.execute_script("window.scrollTo(0, document.body.scrollHeight)")
        time.sleep(1)

    def _relanzar_visible(self) -> None:
        # Chrome no puede salir de headless en caliente: se relanza visible,
        # se copian las cookies y se vuelve a abrir la misma URL.
        url = self.driver.current_url
        cookies = self.driver.get_cookies()
        self.driver.quit()
        self._lanzar(False)
        self.driver.get(url)
        for cookie in cookies:
            try:
                self.driver.add_cookie(cookie)
            except Exception:
                pass  # cookies de otro dominio o expiradas
        self.driver.get(url)

    def cerrar(self) -> None:
        self.driver.quit()

    def _leer_log(self) -> int:
        """Pasa el registro de red del navegador a ``_entradas_log``; devuelve cuántas entradas nuevas hubo."""
        try:
            nuevas = self.driver.get_log("performance")
        except Exception:  # navegador sin registro de red (no Chrome) o ya cerrado
            return 0
        self._entradas_log.extend(nuevas)
        del self._entradas_log[:-20_000]  # tope de memoria
        return len(nuevas)

    def _esperar_red(self) -> None:
        # Hasta que no lleguen eventos de red nuevos durante ~1 s (máximo 4 s).
        limite = time.monotonic() + min(self.config.timeout_seconds, 4)
        tranquilas = 0
        while time.monotonic() < limite and tranquilas < 2:
            time.sleep(0.5)
            tranquilas = tranquilas + 1 if self._leer_log() == 0 else 0

    def _recolectar_json(self) -> list[tuple[str, Any]]:
        self._leer_log()
        candidatas = fuentes.candidatas_log_performance(self._entradas_log)
        self._entradas_log.clear()
        capturas: list[tuple[str, Any]] = []
        for candidata in candidatas:
            try:
                respuesta = self.driver.execute_cdp_cmd(
                    "Network.getResponseBody", {"requestId": candidata["request_id"]}
                )
                cuerpo = respuesta.get("body") or ""
                if respuesta.get("base64Encoded"):
                    cuerpo = base64.b64decode(cuerpo).decode("utf-8", errors="replace")
            except Exception:  # cuerpo ya no disponible, redirección, CORS...
                continue
            payload = fuentes.parsear_json_texto(cuerpo)
            if payload is not None:
                capturas.append((candidata["url"], payload))
        return capturas


class _PlaywrightSession(_BrowserSession):
    """Sesión de Playwright/Chromium."""

    def __init__(self, config: ScrapeConfig, intervencion: IntervencionHumana | None = None):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Instala Playwright con `pip install '.[playwright]'` y `playwright install chromium`."
            ) from exc
        self._contexto = sync_playwright()
        self._playwright = self._contexto.__enter__()
        try:
            super().__init__(config, intervencion)
        except Exception:
            self._contexto.__exit__(None, None, None)
            raise

    def _lanzar(self, headless: bool) -> None:
        self.browser = self._playwright.chromium.launch(headless=headless)
        self.page = self.browser.new_page(extra_http_headers=self.config.headers)
        self._respuestas: list[Any] = []
        try:
            self.page.on("response", self._al_responder)
        except Exception:  # sin eventos de red (p. ej. un doble de pruebas): solo se pierde la captura
            pass

    def _al_responder(self, respuesta: Any) -> None:
        """Guarda las respuestas XHR/Fetch que parecen JSON (el cuerpo se lee después)."""
        try:
            if (
                respuesta.request.resource_type in {"xhr", "fetch"}
                and respuesta.ok
                and len(self._respuestas) < 2 * fuentes.MAX_RESPUESTAS_JSON
                and not fuentes.es_url_de_ruido(respuesta.url)
            ):
                self._respuestas.append(respuesta)
        except Exception:
            pass

    def _esperar_red(self) -> None:
        try:
            self.page.wait_for_load_state("networkidle", timeout=min(self.config.timeout_seconds, 4) * 1000)
        except Exception:
            pass

    def _recolectar_json(self) -> list[tuple[str, Any]]:
        respuestas, self._respuestas = self._respuestas, []
        capturas: list[tuple[str, Any]] = []
        vistas: set[str] = set()
        for respuesta in respuestas:
            if respuesta.url in vistas or len(capturas) >= fuentes.MAX_RESPUESTAS_JSON:
                continue
            vistas.add(respuesta.url)
            try:
                cuerpo = respuesta.body()
            except Exception:
                continue
            payload = fuentes.parsear_json_texto(cuerpo)
            if payload is not None:
                capturas.append((respuesta.url, payload))
        return capturas

    def _navegar(self, url: str) -> None:
        response = self.page.goto(url, wait_until="domcontentloaded", timeout=self.config.timeout_seconds * 1000)
        if response and response.status >= 400:
            raise AccessRestrictionError(f"El sitio respondió HTTP {response.status}; se detuvo la navegación.")

    def _documento(self) -> object:
        return self.page

    def html(self) -> str:
        return self.page.content()

    def _clic_cargar_mas(self) -> bool:
        button = self.page.locator(self.config.load_more_selector)
        if not button.count():
            return False
        button.first.click(timeout=self.config.timeout_seconds * 1000)
        self.page.wait_for_timeout(1000)
        return True

    def _desplazar(self) -> None:
        self.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        self.page.wait_for_timeout(1000)

    def _relanzar_visible(self) -> None:
        url = self.page.url
        cookies = self.page.context.cookies()
        self.browser.close()
        self._lanzar(False)
        if cookies:
            self.page.context.add_cookies(cookies)
        self.page.goto(url, wait_until="domcontentloaded", timeout=self.config.timeout_seconds * 1000)

    def cerrar(self) -> None:
        try:
            self.browser.close()
        finally:
            self._contexto.__exit__(None, None, None)


def _abrir_sesion(config: ScrapeConfig, intervencion: IntervencionHumana | None) -> _BrowserSession:
    """Lanza el navegador del método configurado."""
    if config.method == AcquisitionMethod.SELENIUM:
        return _SeleniumSession(config, intervencion)
    return _PlaywrightSession(config, intervencion)


def navegador_disponible() -> AcquisitionMethod | None:
    """Selenium o Playwright, el primero que esté instalado (``None`` si ninguno)."""
    for nombre, metodo in (("selenium", AcquisitionMethod.SELENIUM), ("playwright", AcquisitionMethod.PLAYWRIGHT)):
        try:
            if importlib.util.find_spec(nombre) is not None:
                return metodo
        except (ImportError, ValueError):
            continue
    return None


# Desplazamientos que se aplican cuando el modo automático cambia solo a un navegador,
# para que cargue el contenido diferido (lazy loading) de la página.
SCROLLS_AL_CAMBIAR = 3


def _resolver_auto(
    config: ScrapeConfig, page: InspectedPage, intervencion: IntervencionHumana | None,
    avisos: list[str],
) -> tuple[ScrapeConfig, EstructuraDetectada | None, bool]:
    """Decide con qué método se ejecuta el modo automático.

    Empieza con la respuesta de Requests ya obtenida y cambia a un navegador
    real si la página parece generada con JavaScript (marcadores ``{{ }}``,
    ``ng-app``, contenedores vacíos, poco texto con muchos scripts, o ningún dato
    detectable), si hay que hacer clics/desplazamientos, o si hay un CAPTCHA que
    una persona puede resolver. Si no hay navegador instalado, sigue con Requests.

    Returns:
        ``(configuración efectiva, estructura detectada con Requests o None, cambió_a_navegador)``.
    """
    como_requests = replace(config, method=AcquisitionMethod.REQUESTS)
    navegador = navegador_disponible()
    informe = page.report
    if informe.blocked:
        if navegador and captcha_atendible(informe, navegador, intervencion is not None):
            avisos.append(
                f"Se cambió automáticamente a {navegador.value} porque hay un CAPTCHA que una persona "
                "puede resolver en el navegador."
            )
            return replace(config, method=navegador, scroll_steps=config.scroll_steps or SCROLLS_AL_CAMBIAR), None, True
        return como_requests, None, False
    tipo = informe.content_type.lower()
    if tipo and not any(t in tipo for t in ("text/html", "application/xhtml")):
        return como_requests, None, False
    html = page.body.decode(page.encoding or "utf-8", errors="replace")
    buscar = not config.fields and not config.extraer_dom
    estructura = detectar_estructura(html, config.item_selector) if buscar else None
    razones = fuentes.indicios_js(html, sin_estructura=buscar and estructura is None)
    if buscar and estructura is not None and not razones and _estructura_debil(estructura):
        razones = fuentes.indicios_bloques_js(html)
    if config.load_more_clicks > 0 or config.scroll_steps > 0:
        razones = razones + ["se pidieron clics de «cargar más» o desplazamientos"]
    if razones and navegador:
        avisos.append(
            f"Se cambió automáticamente a {navegador.value} porque la página se genera con JavaScript "
            f"({'; '.join(razones)})."
        )
        return replace(config, method=navegador, scroll_steps=config.scroll_steps or SCROLLS_AL_CAMBIAR), None, True
    if razones:
        avisos.append(
            f"La página parece generarse con JavaScript ({'; '.join(razones)}), pero no hay Selenium ni "
            "Playwright instalados: se usó Requests y es posible que falten datos."
        )
    return como_requests, estructura, False


def _estructura_debil(estructura: EstructuraDetectada) -> bool:
    """``True`` si lo detectado son párrafos o contenedores genéricos sin clase.

    Ocurre cuando las tarjetas reales se construyen con JavaScript y en el HTML
    crudo solo quedan párrafos sueltos: conviene renderizar con un navegador.
    """
    ultimo = estructura.item_selector.split(">")[-1].split()[-1].strip()
    generico = re.fullmatch(r"(p|span|div|li|section|a)", ultimo) is not None
    nombres = [regla.name for regla in estructura.fields]
    genericos = sum(1 for nombre in nombres if re.fullmatch(r"(texto|elemento|campo)(_\d+)?", nombre))
    return generico and genericos >= max(1, len(nombres) // 2)


def _origen_selector(regla: Any) -> str:
    """``selector`` o ``selector::atributo`` (relativo a cada registro), como en los perfiles."""
    return regla.selector + (f"::{regla.attribute}" if regla.attribute else "")


def _conjuntos_de_pagina(
    config: ScrapeConfig, body: str | bytes, url: str, capturas: list[tuple[str, Any]],
) -> list[ConjuntoDatos]:
    """Todos los conjuntos de una página ya adquirida (el principal se decide al final).

    * API: un conjunto ``api_json`` (con ``json_records_path``/campos si se dieron,
      o el JSON aplanado).
    * HTML con ``extraer_dom``: solo el conjunto ``dom``.
    * HTML: ``registros`` (selectores del usuario o detectados), las respuestas JSON
      capturadas y las fuentes de ``fuentes.extraer_todo`` (tablas, metadatos, enlaces...).

    Raises:
        AccessRestrictionError: si se detecta un CAPTCHA/challenge en el HTML.
        ValueError: si el JSON o la ruta de registros no son válidos.
    """
    limite = config.max_records
    if config.method == AcquisitionMethod.API:
        payload = parse_json_body(body if isinstance(body, bytes) else body.encode("utf-8"))
        nombre = fuentes.nombre_api(url)
        if config.fields:
            registros = select_json(payload, config.fields, config.json_records_path, limite)
            ruta = f"{config.json_records_path}[]" if config.json_records_path else "[]"
            origen = {r.name: f"{ruta}.{r.selector}" for r in config.fields}
        else:
            registros, origen, ruta = fuentes.json_a_registros(payload, limite)
        if not registros:
            return []
        return [ConjuntoDatos(
            nombre=nombre, tipo="api_json",
            descripcion=f"Respuesta JSON del endpoint autorizado {url}.",
            registros=registros, origen_campos=origen, url_origen=url, selector_registros=ruta,
        )]
    html = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body
    if diagnose(url, 200, "text/html", html.encode("utf-8")).captcha_detected:
        raise AccessRestrictionError(_CAPTCHA_MSG)
    if config.extraer_dom:
        nodos = extraer_jerarquia_dom(html, url, MAX_NODOS_DOM)
        return [ConjuntoDatos(
            nombre="dom", tipo="dom",
            descripcion="Jerarquía DOM completa de la página: un registro por elemento.",
            registros=nodos, url_origen=url,
            origen_campos={campo: "propiedad del nodo del DOM" for campo in nodos[0]} if nodos else {},
            selector_registros="*",
        )]
    conjuntos: list[ConjuntoDatos] = []
    if config.fields:
        registros = select_html(html, config.item_selector, config.fields, limite, base_url=url)
        if registros:
            conjuntos.append(ConjuntoDatos(
                nombre="registros", tipo="registros_html",
                descripcion=(
                    "Elementos repetidos de la página"
                    + (f" seleccionados con «{config.item_selector}»." if config.item_selector else ".")
                ),
                registros=registros,
                origen_campos={r.name: _origen_selector(r) for r in config.fields},
                url_origen=url, selector_registros=config.item_selector,
            ))
    conjuntos.extend(fuentes.conjuntos_desde_capturas(capturas, limite))
    conjuntos.extend(fuentes.extraer_todo(html, url, limite))
    return conjuntos


def scrape(
    config: ScrapeConfig,
    initial_page: InspectedPage | None = None,
    on_page: Callable[[int, str, int], None] | None = None,
    intervencion: IntervencionHumana | None = None,
    on_detect: Callable[[EstructuraDetectada | None], None] | None = None,
) -> AcquisitionResult:
    """Extrae hasta el límite configurado y solo sigue paginación del mismo host.

    Recorre como máximo ``max_pages`` páginas, evita URL repetidas, espera
    ``delay_seconds`` entre páginas y se detiene al alcanzar ``max_records`` o si
    el enlace de siguiente página apunta a otro host. Con Selenium/Playwright
    usa un único navegador para todas las páginas (conserva sesión y cookies).

    Con ``method=auto`` empieza con Requests y cambia sola a un navegador si la
    página se genera con JavaScript (ver ``_resolver_auto``); el motivo queda en
    ``AcquisitionResult.avisos``.

    Si hay ``intervencion`` y aparece un CAPTCHA en el navegador, la extracción
    se pausa hasta que una persona decide: *Continuar* (reanuda en la misma
    página), *Omitir* (registra la URL en ``skipped_urls`` y sigue con la
    siguiente página si el DOM actual tiene enlace) o *Cancelar* (marca
    ``cancelled`` y devuelve lo extraído hasta ese momento).

    Args:
        config: configuración (se valida al inicio).
        initial_page: inspección ya hecha de la primera página, si existe.
        on_page: callback opcional ``on_page(numero_pagina, url, registros_acumulados)``
            invocado tras procesar cada página (para mostrar progreso).
        intervencion: controlador de intervención humana ante CAPTCHA (opcional).
        on_detect: callback con la estructura detectada en modo automático
            (``None`` si no se encontró ningún grupo repetido).

    Selección automática: si la configuración no tiene campos (y no es API),
    la primera página obtenida se analiza con ``autoselect.detectar_estructura``
    y los selectores detectados se usan en todas las páginas; quedan en
    ``AcquisitionResult.estructura``.

    Conjuntos: además de los ``registros``, cada página aporta tablas, JSON embebido,
    metadatos, enlaces, imágenes, documentos, encabezados y texto, y (con navegador)
    las respuestas JSON que la propia página consulta. Los conjuntos del mismo nombre
    de varias páginas se concatenan; ``fuentes.seleccionar_principal`` elige el principal
    (siempre ``registros`` si el usuario dio campos o un selector de registros).

    Returns:
        ``AcquisitionResult`` con conjuntos, registros del principal, URL final y páginas visitadas.

    Raises:
        AccessRestrictionError: si alguna página está bloqueada o restringida.
        ValueError: si la configuración no es válida.
    """
    config.validate()
    url = config.url
    result = AcquisitionResult([], url, [config.method.value])
    avisos = result.avisos
    visited: set[str] = set()
    page = initial_page
    original_host = urlparse(config.url).netloc.lower()
    explicito = bool(config.fields or config.item_selector) and config.method != AcquisitionMethod.API
    preferido = "registros" if explicito else None
    estructura_previa: EstructuraDetectada | None = None
    cambio_automatico = False
    if config.method == AcquisitionMethod.AUTO:
        page = page or inspect_url(config.url, config.timeout_seconds, config.headers)
        config, estructura_previa, cambio_automatico = _resolver_auto(config, page, intervencion, avisos)
        result.methods_used = [config.method.value]
    con_navegador = config.method in BROWSER_METHODS
    sesion: _BrowserSession | None = None
    automatico = config.method != AcquisitionMethod.API and not config.fields and not config.extraer_dom
    # En modo jerarquía DOM cada página aporta hasta MAX_NODOS_DOM elementos.
    limite = MAX_NODOS_DOM * config.max_pages if config.extraer_dom else config.max_records
    por_pagina: list[list[ConjuntoDatos]] = []

    try:
        for page_number in range(config.max_pages):
            if url in visited:
                break
            visited.add(url)
            page_config = _with_url(config, url)
            if page_number:
                page = inspect_url(url, config.timeout_seconds, config.headers)
            if page and page.report.blocked and not captcha_atendible(
                page.report, config.method, intervencion is not None
            ):
                raise AccessRestrictionError("; ".join(page.report.warnings) or "Acceso restringido.")
            omitida = False
            capturas: list[tuple[str, Any]] = []
            try:
                if con_navegador and sesion is None:
                    try:
                        sesion = _abrir_sesion(config, intervencion)
                    except Exception as exc:
                        if not cambio_automatico:
                            raise
                        avisos.append(
                            f"No se pudo abrir el navegador ({type(exc).__name__}); "
                            "se continuó con Requests y es posible que falten datos."
                        )
                        config = replace(config, method=AcquisitionMethod.REQUESTS)
                        page_config = _with_url(config, url)
                        con_navegador = False
                        cambio_automatico = False
                        result.methods_used = [config.method.value]
                if con_navegador:
                    body: str | bytes = sesion.adquirir(url)
                    capturas = list(sesion.capturas)
                    if config.method.value not in result.methods_used:
                        result.methods_used.append(config.method.value)
                else:
                    body = acquire_page(page_config, page)
                if automatico:
                    automatico = False  # se detecta una sola vez, con la primera página real
                    if estructura_previa is not None and not con_navegador:
                        estructura = estructura_previa
                    else:
                        estructura = detectar_estructura(body, config.item_selector)
                    result.estructura = estructura
                    if estructura is not None:
                        config = estructura.aplicar(config)
                        page_config = _with_url(config, url)
                    if on_detect:
                        on_detect(estructura)
                conjuntos_pagina = _conjuntos_de_pagina(page_config, body, url, capturas)
            except PaginaOmitida:
                omitida = True
                result.skipped_urls.append(url)
                conjuntos_pagina = []
                # Se intenta seguir la paginación con el DOM que quedó en pantalla.
                body = sesion.html_seguro() if sesion else ""
            except ExtraccionCancelada:
                result.cancelled = True
                break
            por_pagina.append(conjuntos_pagina)
            actual = fuentes.seleccionar_principal(fuentes.fusionar(por_pagina, limite), preferido)
            acumulados = len(actual.registros) if actual else 0
            if not omitida:
                result.pages_visited += 1
                if on_page:
                    on_page(result.pages_visited, url, acumulados)
            if acumulados >= limite or not config.pagination_selector:
                break
            html = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body
            node = BeautifulSoup(html, "html.parser").select_one(config.pagination_selector)
            href = node.get("href") if node else None
            next_url = urljoin(url, href) if href else ""
            if not next_url or urlparse(next_url).netloc.lower() != original_host:
                break
            if page_number + 1 < config.max_pages:
                time.sleep(config.delay_seconds)
                url = next_url
                page = None
    finally:
        if sesion is not None:
            sesion.cerrar()  # el navegador se cierra solo al terminar toda la ejecución
    result.final_url = url
    result.conjuntos = fuentes.fusionar(por_pagina, limite)
    principal = fuentes.seleccionar_principal(result.conjuntos, preferido)
    result.records = principal.registros if principal else []
    for conjunto in result.conjuntos:
        if conjunto.tipo == "api_json" and config.method != AcquisitionMethod.API:
            result.endpoints.append(conjunto.url_origen)
            avisos.append(
                f"Endpoint JSON usado por la página: {conjunto.url_origen} "
                f"({len(conjunto.registros)} registros, {len(conjunto.columnas)} columnas) -> «{conjunto.nombre}»."
            )
    return result


def _with_url(config: ScrapeConfig, url: str) -> ScrapeConfig:
    """Devuelve una copia de ``config`` con otra URL (usado en la paginación)."""
    values = config.__dict__.copy()
    values["url"] = url
    return ScrapeConfig(**values)


def _acquire_selenium(config: ScrapeConfig) -> str:
    """Navega con Selenium/Chrome una sola URL y devuelve el HTML renderizado.

    Sin intervención humana: ante CAPTCHA o autenticación se detiene. El
    navegador siempre se cierra al terminar.

    Raises:
        RuntimeError: si Selenium no está instalado.
        AccessRestrictionError: si aparece CAPTCHA o autenticación.
        InspectionError: si el DOM supera ``MAX_HTML_BYTES``.
    """
    sesion = _SeleniumSession(config)
    try:
        return sesion.adquirir(config.url)
    finally:
        sesion.cerrar()


def _acquire_playwright(config: ScrapeConfig) -> str:
    """Navega con Playwright/Chromium una sola URL y devuelve el HTML renderizado.

    Equivalente a ``_acquire_selenium``; además se detiene ante HTTP >= 400.

    Raises:
        RuntimeError: si Playwright no está instalado.
        AccessRestrictionError: si el sitio responde >= 400 o hay CAPTCHA/login.
        InspectionError: si el DOM supera ``MAX_HTML_BYTES``.
    """
    sesion = _PlaywrightSession(config)
    try:
        return sesion.adquirir(config.url)
    finally:
        sesion.cerrar()
