"""Inspección de bajo impacto de una URL antes de extraer datos.

Rol en la arquitectura: módulo de inspección/diagnóstico. Hace una única
solicitud GET acotada y analiza el HTML en busca de señales de renderizado
dinámico, paginación, "cargar más", scroll infinito, formularios, endpoints
de API, autenticación y CAPTCHA. Marca como ``blocked`` las respuestas 401,
403 y 429 o la presencia de CAPTCHA, para que el resto del sistema se detenga
sin intentar evadir la restricción.
"""

from __future__ import annotations

import re
import urllib.robotparser
from dataclasses import asdict, dataclass, field
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

MAX_HTML_BYTES = 2_000_000
# Respeta robots.txt (agente "*"). Se puede desactivar en pruebas con
# ``inspector.VERIFICAR_ROBOTS = False`` o con ``inspect_url(..., verificar_robots_txt=False)``.
VERIFICAR_ROBOTS = True
_CACHE_ROBOTS: dict[str, tuple[urllib.robotparser.RobotFileParser | None, str]] = {}
DEFAULT_USER_AGENT = "SmartWebScraper/1.0 (user-initiated; responsible access)"
# --- Detección de CAPTCHA (centralizada en ``detectar_captcha``) ---
# iframes de proveedores de CAPTCHA: se revisa el atributo ``src``.
CAPTCHA_IFRAME_TOKENS = ("recaptcha", "hcaptcha", "turnstile")
# Contenedores de widgets conocidos.
CAPTCHA_SELECTORES = (".g-recaptcha", ".h-captcha", ".cf-turnstile", "#captcha")
# Selectores propios de los sitios de prueba locales (tests/conftest.py y
# scripts/sitio_captcha_local.py).
CAPTCHA_SELECTORES_SITIOS_PRUEBA = ("[data-captcha-demo]",)
# Páginas de challenge completas (Cloudflare y similares) que no usan widget.
CAPTCHA_TEXTOS_CHALLENGE = ("cf-chl-", "verify you are human")
_AUTH_MARKERS = ("type=\"password\"", "type='password'", "name=\"password\"", "name='password'")
_API_PATTERN = re.compile(
    r"""(?:(?:https?:)?//[^\s"'<>]+|/[A-Za-z0-9_./?=&%-]+)""",
    re.IGNORECASE,
)


@dataclass
class InspectionReport:
    """Diagnóstico de una página.

    Atributos principales:
        status_code, content_type, title: datos básicos de la respuesta.
        rendering: "HTML estático" o "dinámico o mixto" (heurístico).
        authentication_detected, captcha_detected: señales de restricción.
        blocked: ``True`` si hay 401/403/429, CAPTCHA o una regla de robots.txt que
            lo impide; se debe detener el acceso.
        robots_bloqueado: ``True`` si robots.txt no permite leer esta URL.
        pagination_detected, load_more_detected, infinite_scroll_suspected,
        user_interaction_suspected: señales de carga bajo demanda.
        tables_detected: ``True`` si el HTML contiene tablas ``<table>``.
        api_hints: posibles endpoints del mismo host.
        warnings: mensajes legibles para el usuario.
    """
    url: str
    status_code: int
    content_type: str
    title: str = ""
    rendering: str = "desconocido"
    has_forms: bool = False
    authentication_detected: bool = False
    captcha_detected: bool = False
    blocked: bool = False
    robots_bloqueado: bool = False
    pagination_detected: bool = False
    load_more_detected: bool = False
    infinite_scroll_suspected: bool = False
    user_interaction_suspected: bool = False
    tables_detected: bool = False
    api_hints: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        """Devuelve el informe como diccionario serializable a JSON."""
        return asdict(self)


@dataclass
class InspectedPage:
    """Página inspeccionada: informe, cuerpo crudo, encabezados y codificación.

    Permite reutilizar la respuesta ya descargada sin repetir la solicitud.
    """
    report: InspectionReport
    body: bytes
    headers: dict[str, str]
    encoding: str | None


def _html_de(page: object) -> str:
    """Obtiene el HTML de un driver de Selenium, una página de Playwright o un texto."""
    if isinstance(page, bytes):
        return page.decode("utf-8", errors="replace")
    if isinstance(page, str):
        return page
    if hasattr(page, "page_source"):  # Selenium WebDriver
        return page.page_source
    if callable(getattr(page, "content", None)):  # Playwright Page
        return page.content()
    raise TypeError(f"No se puede leer el HTML de {type(page).__name__}.")


def detectar_captcha(page: object) -> bool:
    """Indica si la página actual muestra un CAPTCHA o un challenge anti-bot.

    Único punto de detección del paquete. Revisa:

    * iframes cuyo ``src`` contiene "recaptcha", "hcaptcha" o "turnstile";
    * contenedores ``.g-recaptcha``, ``.h-captcha``, ``.cf-turnstile`` y ``#captcha``;
    * selectores de los sitios de prueba locales (``[data-captcha-demo]``);
    * textos de páginas de challenge completas ("cf-chl-", "verify you are human").

    Solo lee el DOM: no interactúa con el CAPTCHA ni intenta resolverlo.

    Args:
        page: driver de Selenium, ``Page`` de Playwright, o HTML (``str``/``bytes``).

    Returns:
        ``True`` si se detectó un CAPTCHA.
    """
    html = _html_de(page)
    soup = BeautifulSoup(html, "html.parser")
    for frame in soup.find_all("iframe"):
        src = (frame.get("src") or "").lower()
        if any(token in src for token in CAPTCHA_IFRAME_TOKENS):
            return True
    if soup.select_one(", ".join(CAPTCHA_SELECTORES + CAPTCHA_SELECTORES_SITIOS_PRUEBA)):
        return True
    lowered = html.lower()
    return any(text in lowered for text in CAPTCHA_TEXTOS_CHALLENGE)


class InspectionError(RuntimeError):
    """Error al inspeccionar o adquirir una URL (red, tamaño excedido o HTTP de error)."""
    pass


def limpiar_cache_robots() -> None:
    """Olvida los robots.txt ya leídos (útil en pruebas)."""
    _CACHE_ROBOTS.clear()


def verificar_robots(url: str, timeout: float = 10) -> tuple[bool, str]:
    """Consulta el robots.txt del sitio y dice si ``url`` puede leerse (agente ``*``).

    Reglas: robots.txt con respuesta 200 se interpreta; 4xx (no existe) = permitido;
    un fallo de red o un 5xx se trata como permitido, pero con un mensaje de aviso.

    Returns:
        ``(permitido, mensaje)``. ``mensaje`` explica el bloqueo o el aviso ("" si todo bien).
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return True, ""
    origen = f"{parsed.scheme}://{parsed.netloc}"
    if origen not in _CACHE_ROBOTS:
        parser: urllib.robotparser.RobotFileParser | None = None
        aviso = ""
        try:
            respuesta = requests.get(
                f"{origen}/robots.txt",
                timeout=timeout,
                headers={"User-Agent": DEFAULT_USER_AGENT},
                allow_redirects=True,
            )
            if respuesta.status_code == 200:
                parser = urllib.robotparser.RobotFileParser()
                parser.parse(respuesta.text[:500_000].splitlines())
            elif respuesta.status_code >= 500:
                aviso = f"No se pudo leer robots.txt (HTTP {respuesta.status_code}); se continúa con cautela."
        except requests.RequestException as exc:
            aviso = f"No se pudo consultar robots.txt ({type(exc).__name__}); se continúa con cautela."
        _CACHE_ROBOTS[origen] = (parser, aviso)
    parser, aviso = _CACHE_ROBOTS[origen]
    if parser is not None and not parser.can_fetch("*", url):
        return False, (
            f"robots.txt de {parsed.netloc} no permite el acceso automatizado a esta ruta; "
            "no se extraerán datos. Consulta al responsable del sitio."
        )
    return True, aviso


def inspect_url(
    url: str,
    timeout_seconds: int = 15,
    headers: dict[str, str] | None = None,
    verificar_robots_txt: bool | None = None,
) -> InspectedPage:
    """Hace una sola solicitud GET con tamaño máximo y sin seguir páginas automáticamente.

    La respuesta se lee por bloques y se aborta si supera ``MAX_HTML_BYTES``.
    Se identifica con un User-Agent explícito y no evade restricciones.

    Args:
        url: URL http/https a inspeccionar.
        timeout_seconds: tiempo límite de la solicitud.
        headers: encabezados autorizados adicionales (no se almacenan).
        verificar_robots_txt: ``None`` usa ``VERIFICAR_ROBOTS``; ``False`` omite la
            consulta de robots.txt. Si lo prohíbe, el informe queda ``blocked``.

    Returns:
        ``InspectedPage`` con el diagnóstico y el cuerpo descargado.

    Raises:
        InspectionError: si falla la red o la respuesta excede el límite.
    """
    try:
        response = requests.get(
            url,
            timeout=timeout_seconds,
            headers={"User-Agent": DEFAULT_USER_AGENT, **(headers or {})},
            stream=True,
            allow_redirects=True,
        )
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_content(chunk_size=16_384):
            size += len(chunk)
            if size > MAX_HTML_BYTES:
                response.close()
                raise InspectionError(
                    f"La respuesta supera el límite de {MAX_HTML_BYTES} bytes; se detuvo la lectura."
                )
            chunks.append(chunk)
        body = b"".join(chunks)
        report = diagnose(
            response.url,
            response.status_code,
            response.headers.get("Content-Type", ""),
            body,
        )
        response_headers = {"Content-Type": response.headers.get("Content-Type", "")}
        encoding = response.encoding
        final_url = response.url
        response.close()
        if VERIFICAR_ROBOTS if verificar_robots_txt is None else verificar_robots_txt:
            permitido, mensaje = verificar_robots(final_url, min(timeout_seconds, 10))
            if not permitido:
                report.blocked = True
                report.robots_bloqueado = True
            if mensaje:
                report.warnings.append(mensaje)
        return InspectedPage(report, body, response_headers, encoding)
    except requests.RequestException as exc:
        raise InspectionError(f"No se pudo inspeccionar la URL: {exc}") from exc


def diagnose(url: str, status_code: int, content_type: str, body: bytes) -> InspectionReport:
    """Analiza una respuesta y genera un ``InspectionReport``.

    Detecta endpoints candidatos del mismo host, formularios, autenticación
    (HTTP 401 o formulario con contraseña), CAPTCHA, paginación, "cargar más",
    scroll infinito y uso de JavaScript. Marca ``blocked`` ante 401/403/429 o
    CAPTCHA y añade advertencias; las señales son heurísticas.

    Args:
        url: URL final de la respuesta.
        status_code: código HTTP.
        content_type: valor del encabezado Content-Type.
        body: contenido de la respuesta en bytes.

    Returns:
        Informe de diagnóstico.
    """
    text = body.decode("utf-8", errors="replace")
    soup = BeautifulSoup(text, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    scripts = "\n".join(script.get_text(" ", strip=True) for script in soup.find_all("script"))
    script_sources = [script.get("src", "") for script in soup.find_all("script") if script.get("src")]
    source = f"{text}\n{scripts}".lower()
    parsed = urlparse(url)
    hints = set()
    for script_url in script_sources:
        candidate = urljoin(url, script_url)
        if urlparse(candidate).netloc == parsed.netloc and any(
            token in candidate.lower() for token in ("api", "graphql", "json")
        ):
            hints.add(candidate)
    if any(token in parsed.path.lower() for token in ("/api/", "graphql", ".json")):
        hints.add(url)
    for match in _API_PATTERN.findall(text):
        if any(token in match.lower() for token in ("/api/", "graphql", ".json")):
            candidate = urljoin(url, match.rstrip(".,);"))
            if urlparse(candidate).netloc == parsed.netloc:
                hints.add(candidate)

    forms = soup.find_all("form")
    captcha = detectar_captcha(text)
    auth_status = status_code == 401
    auth_form = any(marker in source for marker in _AUTH_MARKERS)
    pagination = bool(
        soup.select_one('a[rel~="next"], a.next, .pagination a[aria-label*="next" i]')
        or re.search(r">\s*(?:next|siguiente|older)\s*<", text, re.IGNORECASE)
    )
    load_more = any(
        re.search(r"load more|show more|cargar más|ver más", element.get_text(" ", strip=True), re.I)
        for element in soup.find_all(["button", "a"])
    )
    infinite = any(
        indicator in source
        for indicator in ("intersectionobserver", "infinite-scroll", "infinite_scroll", "onscroll")
    )
    interaction = any(
        re.search(r"click|onclick|addEventListener", script.get_text(" ", strip=True), re.I)
        for script in soup.find_all("script")
    ) and not pagination and not load_more
    dynamic = bool(scripts or script_sources)
    report = InspectionReport(
        url=url,
        status_code=status_code,
        content_type=content_type,
        title=title,
        rendering="dinámico o mixto" if dynamic else "HTML estático",
        has_forms=bool(forms),
        authentication_detected=auth_status or (bool(forms) and auth_form),
        captcha_detected=captcha,
        blocked=status_code in {401, 403, 429} or captcha,
        pagination_detected=pagination,
        load_more_detected=load_more,
        infinite_scroll_suspected=infinite,
        user_interaction_suspected=interaction,
        tables_detected=bool(soup.find("table")),
        api_hints=sorted(hints),
    )
    if status_code == 429:
        report.warnings.append("El servidor respondió 429; detén las solicitudes y consulta al responsable.")
    if status_code >= 400 and status_code != 429:
        report.warnings.append(f"El servidor respondió HTTP {status_code}.")
    if report.authentication_detected:
        report.warnings.append("Se detectó autenticación; usa solo credenciales y permisos legítimos.")
    if captcha:
        report.warnings.append("Se detectó un CAPTCHA o challenge; el scraper no intentará resolverlo.")
    if dynamic:
        report.warnings.append("Las señales de JavaScript son heurísticas; no se inspeccionó el tráfico del navegador.")
    return report
