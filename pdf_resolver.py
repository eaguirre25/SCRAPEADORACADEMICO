"""Localiza y descarga PDF de acceso abierto, con motivo de fallo y cola de reintentos.

Solo usa vías legítimas: la URL del registro, las copias abiertas que informan
OpenAlex, Unpaywall, Semantic Scholar, CORE, Crossref y ERIC, y el PDF que ofrece
la propia página del artículo (`fuentes_pdf.py` conoce cada plataforma). Se
identifica con su User-Agent real, respeta robots.txt y Retry-After, y ante un
bloqueo (403, CAPTCHA, desafío anti-bot) registra el motivo y no insiste.
"""
from __future__ import annotations

import csv, gzip, random, shutil, subprocess
from functools import lru_cache
from datetime import timedelta
import json
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Iterable, Iterator, List, Optional, Set, Tuple
from urllib.parse import parse_qs, quote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests

import cadena_tls
import fuentes_pdf as fuentes

OPENALEX_API = "https://api.openalex.org/works/"
UNPAYWALL_API = "https://api.unpaywall.org/v2/"
SEMANTIC_API = "https://api.semanticscholar.org/graph/v1/paper/"
CORE_API = "https://api.core.ac.uk/v3/search/works"
CROSSREF_API = "https://api.crossref.org/works/"
ERIC_API = "https://api.ies.ed.gov/eric/"
ERIC_FILES = "https://files.eric.ed.gov/fulltext/"
# Las API aceptan más pedidos por segundo que una revista.
API_DELAYS = {"api.openalex.org": 0.15, "api.unpaywall.org": 0.15, "api.crossref.org": 0.2, "api.ies.ed.gov": 0.3,
              "api.semanticscholar.org": 1.2, "api.core.ac.uk": 6.5}
# Resolver identificadores es la función pública de estos servicios.
ID_RESOLVERS = {"doi.org", "dx.doi.org", "hdl.handle.net"}
EXCLUDED_HOSTS = re.compile(r"(^|\.)(sci-hub|libgen|z-lib|annas-archive|library\.lol)(\.|$)", re.I)

MIN_PDF_BYTES = 1024
MAX_PDF_BYTES = 100 * 1024 * 1024
MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 10
HOST_FAILURE_LIMIT = 3

NO_URL = "sin_url"
NOT_PDF = "no_es_pdf"
OUT_OF_TIME = "tiempo_agotado"
HOST_PAUSED = "dominio_pausado"  # el sitio del PDF está en pausa: el enlace no se pidió
API_PAUSED = "api_no_disponible"  # ni OpenAlex ni Unpaywall pudieron decir si hay copia abierta
ANTIBOT = "bloqueo_antibot"
ROBOTS = "robots_no_permite"
BUDGET = "sin_presupuesto"
DRIVE_FAILED = "fallo_subida_drive"

# Motivos en los que no llegó a haber un intento real: no gastan intentos.
FREE_REASONS = {BUDGET, HOST_PAUSED, API_PAUSED, DRIVE_FAILED}
# De ellos, los que dejan el caso aplazado: nadie llegó a contestar por ese artículo.
DEFERRED_REASONS = {BUDGET, HOST_PAUSED, API_PAUSED}
# Espera máxima dentro de una tanda por un sitio en pausa; lo que exceda queda para otra corrida.
MAX_PAUSE_IN_RUN = 900
# El sitio no permite el acceso.
REFUSED_REASONS = {ANTIBOT, ROBOTS, "http_401", "http_403"}
# Fallos que pueden arreglarse solos en días; los demás esperan más para reintentarse.
TRANSIENT_REASONS = {"timeout", "error_conexion", "tiempo_agotado", "http_429", "http_500", "http_502", "http_503", "http_504"}
# Fallos de una API que no dicen nada sobre el artículo consultado.
API_DOWN = TRANSIENT_REASONS | {API_PAUSED, "http_401", "http_403", "bloqueo_antibot", "error_ssl", "respuesta_api_invalida"}
TRANSIENT_HTTP = {429, 500, 502, 503, 504}
CHALLENGE_TITLE = re.compile(
    r"just a moment|attention required|un momento|are you (a )?(human|robot)|captcha|access denied", re.I
)


class FetchError(Exception):
    def __init__(self, reason: str, *, retries: int = 0, retry_after: Optional[float] = None):
        super().__init__(reason)
        self.reason = reason
        self.retries = retries
        self.retry_after = retry_after
        self.host = ""


@dataclass
class PdfResult:
    path: Optional[Path] = None
    url: str = ""
    source: str = ""
    reason: str = ""
    already_local: bool = False
    retry_at: float = 0  # instante (time.monotonic) en que conviene repetirlo en esta tanda; 0 = no
    site_paused: bool = False  # el que está en pausa es el propio sitio del artículo, no otro
    wait: float = 0  # segundos que falta esperar al sitio o a la API en pausa
    asked: str = ""  # en un aplazado, cómo fallaron los enlaces que sí se consultaron
    tried: List[Dict[str, str]] = field(default_factory=list)


def env_number(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, "").strip())
    except ValueError:
        return default
    return value if 0 <= value < float("inf") else default


def has_pdf_signature(head: bytes) -> bool:
    return not head.lstrip().startswith(b"<") and b"%PDF-" in head[:1024]


def is_local_pdf(path: Path) -> bool:
    if not path.exists():
        return False
    with path.open("rb") as handle:
        if not has_pdf_signature(handle.read(1024)):
            return False
        handle.seek(max(0, path.stat().st_size - 4096))
        if b"%%EOF" not in handle.read():
            return False
    if not shutil.which("pdfinfo"):
        return True
    try:
        info = subprocess.run(["pdfinfo", str(path.resolve())], capture_output=True, timeout=15,
                              env={**os.environ, "LC_ALL": "C"})
        return info.returncode == 0 and bool(re.search(rb"(?m)^Pages:\s+[1-9]", info.stdout))
    except (OSError, subprocess.TimeoutExpired):
        return False


@lru_cache(maxsize=1)
def cached_locations():
    locations = {}
    path = Path("data/openalex_oa_locations.csv.gz")
    if path.exists():
        try:
            with gzip.open(path, "rt", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    urls = [u for u in row.get("pdf_urls", "").split() if u.startswith("https://")]
                    if urls and row.get("record_id"):
                        locations[row["record_id"]] = urls
        except (OSError, EOFError, UnicodeError, csv.Error):
            return {}
    return locations


def ojs_download_url(url: str) -> str:
    """/article/view/ID/GALERADA -> /article/download/ID/GALERADA; "" si no aplica.

    Sin galerada no hay conversión segura: el PDF se busca en la página.
    """
    new, count = re.subn(
        r"/(article|preprint)/view(?:File)?/([^/?#]+)/([^/?#]+)/?(?=$|[?#])", r"/\1/download/\2/\3", url
    )
    return new if count else ""


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        moment = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return max(0.0, (moment - datetime.now(timezone.utc)).total_seconds())


class _PageLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.declared: List[str] = []
        self.anchors: List[Tuple[str, str, str]] = []  # dirección, clase, texto
        self.embedded: List[str] = []
        self._anchor: Optional[List[str]] = None
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        data = {key: value or "" for key, value in attrs}
        if tag == "meta":
            name = (data.get("name") or data.get("property") or "").lower()
            if name in {"dc.identifier", "dc.identifier.uri", "citation_fulltext_html_url"} and re.search(
                    r"\.pdf(?:[?#]|$)|/bitstream/|/article/download/", data.get("content", ""), re.I):
                self.declared.append(data["content"])
            if name in {"citation_pdf_url", "bepress_citation_pdf_url", "eprints.document_url"}:
                self.declared.append(data.get("content", ""))
        elif tag == "link":
            if "alternate" in data.get("rel", "").lower() and data.get("type", "").lower() == "application/pdf":
                self.declared.append(data.get("href", ""))
        elif tag == "a" and data.get("href"):
            self._close_anchor()
            css = f"{data.get('class', '')} {data.get('id', '')}".lower()
            self._anchor = [data["href"], css, f"{data.get('title', '')} {data.get('aria-label', '')} "]
        elif tag in {"iframe", "embed", "object"}:
            self.embedded.append(data.get("src") or data.get("data") or "")
        elif tag == "title" and not self.title:
            self._in_title = True

    def _close_anchor(self) -> None:
        if self._anchor:
            self.anchors.append(tuple(self._anchor))
        self._anchor = None

    def close(self) -> None:
        super().close()
        self._close_anchor()

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._close_anchor()
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._anchor:
            self._anchor[2] += data


def parse_page(html: str, base_url: str) -> Tuple[str, List[str]]:
    """Título y PDF del artículo que declara la página.

    De los enlaces comunes solo toma los del mismo artículo (OJS) o el mismo
    registro (DSpace, bepress), para no bajar normas de publicación u otros documentos.
    """
    title, found, _ = read_page(html, base_url)
    return title, found


def read_page(html: str, base_url: str) -> Tuple[str, List[str], List[str]]:
    """Título, PDF del artículo y otros PDF que ofrece la página, que requieren comprobación."""
    page = _PageLinks()
    page.feed(html)
    page.close()
    found = [urljoin(base_url, link.strip()) for link in page.declared if link.strip()]
    found += [urljoin(base_url, link) for link in re.findall(r'"contentUrl"\s*:\s*"([^"]+\.pdf[^"]*)"', html)]
    same_site = [(urljoin(base_url, href.strip()), css, text) for href, css, text in page.anchors
                 if urlsplit(urljoin(base_url, href.strip())).netloc == urlsplit(base_url).netloc]

    article = re.search(r"/(article|preprint)/view/([^/?#]+)", base_url)
    handle = re.search(r"/handle/([^/?#]+/[^/?#]+)", base_url)
    files: List[Tuple[str, str]] = []
    others: List[str] = []
    for link, css, text in same_site:
        path = urlsplit(link).path
        if article and re.search(rf"/{article.group(1)}/(?:view|download)/{re.escape(article.group(2))}/[^/]+/?$", path):
            if fuentes.es_enlace_de_descarga(text, css):
                found.append(link)
        elif handle and re.search(rf"/bitstream/(?:handle/)?{re.escape(handle.group(1))}/.*\.pdf$", path, re.I):
            files.append((path.rsplit("/", 1)[-1], link))
        elif re.search(rf"/bitstreams/{fuentes.UUID}/download$", path, re.I):
            files.append((text, link))
        elif path.endswith("/viewcontent.cgi") and "pdf" in css:
            found.append(link)
        elif path.lower().endswith(".pdf") and fuentes.es_enlace_de_descarga(text, css):
            others.append(link)
    found += fuentes.ordenar_archivos(files)
    for source in filter(None, page.embedded):
        link = urljoin(base_url, source.strip())
        inner = parse_qs(urlsplit(link).query).get("file")  # visor: viewer.html?file=...
        link = urljoin(link, inner[0]) if inner else link
        if ".pdf" in link.lower() or "/download/" in link:
            others.append(link)
    found = [ojs_download_url(link) or link for link in dict.fromkeys(found)]
    others = [ojs_download_url(link) or link for link in dict.fromkeys(others)]
    return page.title.strip(), found, [link for link in others if link not in found]


def _severity(reason: str) -> int:
    """Entre varios fallos informa el más útil: primero los que pueden resolverse solos."""
    if reason in {"timeout", "error_conexion", "http_429"} or reason.startswith("http_5"):
        return 0
    if reason in {"http_401", "http_403", ANTIBOT, ROBOTS, "error_ssl"}:
        return 1
    if reason == OUT_OF_TIME:
        return 2
    if reason == HOST_PAUSED:
        return 5
    return 4 if reason == NOT_PDF else 3


class PdfResolver:
    def __init__(
        self,
        headers: Dict[str, str],
        *,
        unpaywall_email: str = "",
        host_delay: float = 1.5,
        record_seconds: float = 120,
        max_retry_after: float = 60,
        backoff: float = 2,
        timeout: Tuple[float, float] = (10, 25),
        openalex_api: str = OPENALEX_API,
        unpaywall_api: str = UNPAYWALL_API,
        semantic_api: str = SEMANTIC_API,
        core_api: str = CORE_API,
        crossref_api: str = CROSSREF_API,
        eric_api: str = ERIC_API,
        eric_files: str = ERIC_FILES,
        openalex_key: str = "",
        semantic_key: str = "",
        core_key: str = "",
        title_searches: int = 500,
        run_deadline: Optional[float] = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        # Un mismo buscador atiende varios artículos a la vez: cada hilo tiene su sesión y su
        # plazo; las pausas y los turnos por sitio son comunes a todos.
        self._headers = dict(headers)
        self._local = threading.local()
        self._lock = threading.Lock()
        self.user_agent = headers.get("User-Agent", "academic-scraper")
        self.unpaywall_email = unpaywall_email.strip()
        self.host_delay = host_delay
        self.record_seconds = record_seconds
        self.max_retry_after = max_retry_after
        self.backoff = backoff
        self.timeout = timeout
        self.openalex_api = openalex_api
        self.unpaywall_api = unpaywall_api
        self.semantic_api = semantic_api
        self.core_api = core_api
        self.crossref_api = crossref_api
        self.eric_api = eric_api
        self.eric_files = eric_files
        self.openalex_key = openalex_key.strip()
        self.semantic_key = semantic_key.strip()
        self.core_key = core_key.strip()
        self.title_searches = title_searches
        self.run_deadline = run_deadline
        self.sleep = sleep
        self._bundles: Dict[str, Optional[str]] = {}
        self._next_request: Dict[str, float] = {}
        self._paused_until: Dict[str, float] = {}
        self._failures: Dict[str, int] = {}
        self._blocked: Set[str] = set()  # sitios que rechazan el acceso: no se los espera para insistir
        self._unfinished: Dict[str, Dict[str, Any]] = {}  # lo ya consultado de los artículos reprogramados
        self._robots: Dict[str, RobotFileParser] = {}

    @property
    def session(self) -> requests.Session:
        if not hasattr(self._local, "session"):
            self._local.session = requests.Session()
            self._local.session.headers.update(self._headers)
        return self._local.session

    @property
    def _deadline(self) -> float:
        return getattr(self._local, "deadline", float("inf"))

    @_deadline.setter
    def _deadline(self, value: float) -> None:
        self._local.deadline = value

    # ── Red ──────────────────────────────────────────────────────────────────
    def _wait(self, seconds: float) -> None:
        if seconds <= 0:
            return
        if time.monotonic() + seconds > self._deadline:
            raise FetchError(OUT_OF_TIME)
        self.sleep(seconds)

    def _request(self, url: str, *, follow: bool = False, **kwargs: Any) -> requests.Response:
        """Un pedido, sin seguir redirecciones salvo en las API, con pausa por dominio."""
        host = urlsplit(url).netloc.lower()
        if self._paused_until.get(host, 0) > time.monotonic():
            raise FetchError(HOST_PAUSED)
        robots = self._robots.get(self._origin(url))
        delay = max(API_DELAYS.get(host, self.host_delay), float((robots.crawl_delay(self.user_agent) if robots else None) or 0))
        with self._lock:  # reserva su turno en el sitio
            now = time.monotonic()
            turn = max(now, self._next_request.get(host, 0))
            if turn > self._deadline:
                raise FetchError(OUT_OF_TIME)
            self._next_request[host] = turn + delay
        self._wait(turn - now)
        if self._paused_until.get(host, 0) > time.monotonic():  # se pausó mientras esperaba el turno
            raise FetchError(HOST_PAUSED)
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError(OUT_OF_TIME)

        def get() -> requests.Response:
            return self.session.get(
                url, stream=True, allow_redirects=follow, verify=self._bundles.get(host) or True,
                timeout=(min(self.timeout[0], remaining), min(self.timeout[1], remaining)), **kwargs,
            )

        try:
            try:
                response = get()
            except requests.exceptions.SSLError as exc:
                if "local issuer" not in str(exc) or host in self._bundles:
                    raise
                parts = urlsplit(url)
                self._bundles[host] = cadena_tls.completar(parts.hostname or "", parts.port or 443)
                if not self._bundles[host]:
                    raise
                response = get()
        except requests.RequestException as exc:
            error = self._network_error(exc)
            self._note_failure(host)
            raise error from None
        if response.status_code < 400:
            with self._lock:
                self._failures.pop(host, None)
                self._blocked.discard(host)
        return response

    @staticmethod
    def _network_error(exc: Exception) -> FetchError:
        # El texto de la excepción puede incluir la URL con el email: no se usa.
        if isinstance(exc, requests.exceptions.SSLError):
            return FetchError("error_ssl")
        if isinstance(exc, requests.Timeout):
            return FetchError("timeout", retries=1)
        if isinstance(exc, (requests.ConnectionError, requests.exceptions.ChunkedEncodingError)):
            if "timed out" in str(exc).lower():
                return FetchError("timeout", retries=1)
            return FetchError("error_conexion", retries=1)
        return FetchError("url_invalida")

    def _note_failure(self, host: str, blocked: bool = False) -> None:
        if host in ID_RESOLVERS:
            return
        with self._lock:
            if blocked:
                self._blocked.add(host)
            self._failures[host] = self._failures.get(host, 0) + 1
            if self._failures[host] >= HOST_FAILURE_LIMIT:
                base, cap = (15, 180) if host in API_DELAYS else (30, 600)
                level = min(5, self._failures[host] - HOST_FAILURE_LIMIT)
                delay = min(cap, base * 3 ** level * random.uniform(0.9, 1.1))
                self._paused_until[host] = max(self._paused_until.get(host, 0), time.monotonic() + delay)

    @staticmethod
    def _origin(url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc.lower()}"

    def _check_robots(self, url: str) -> None:
        if (urlsplit(url).hostname or "") in ID_RESOLVERS or fuentes.API_PUBLICAS.match(url):
            return
        origin = self._origin(url)
        if origin not in self._robots:
            text = ""
            target = origin + "/robots.txt"
            for _ in range(5):
                response = self._request(target)
                with response:
                    location = self.session.get_redirect_target(response)
                    if location:
                        target = urljoin(target, location)
                        continue
                    if response.status_code == 429 or response.status_code >= 500:
                        # RFC 9309: sin reglas legibles por error del servidor, no se rastrea.
                        self._raise_for_status(response, target)
                    if response.status_code == 200:
                        text = self._read(response, 512 * 1024).decode("utf-8", "replace")
                    break
            parser = RobotFileParser()
            # Un sitio que contesta HTML en /robots.txt no publica reglas.
            parser.parse([] if text.lstrip().startswith("<") else text.lstrip("\ufeff").splitlines())
            self._robots[origin] = parser
        if not self._robots[origin].can_fetch(self.user_agent, url):
            raise FetchError(ROBOTS)

    def _raise_for_status(self, response: requests.Response, url: str) -> None:
        status = response.status_code
        if 200 <= status < 300:
            return
        host = urlsplit(url).netloc.lower()
        reason = f"http_{status}"
        if status in {403, 429, 503}:
            title = ""
            if "html" in response.headers.get("content-type", "").lower():
                title, _ = parse_page(self._read(response, 64 * 1024).decode("utf-8", "replace"), url)
            if response.headers.get("cf-mitigated") or CHALLENGE_TITLE.search(title):
                self._note_failure(host, blocked=True)
                raise FetchError(ANTIBOT)
        if status in {401, 403}:
            self._note_failure(host, blocked=True)
        retry_after = parse_retry_after(response.headers.get("retry-after"))
        if status in TRANSIENT_HTTP:
            if retry_after is not None and retry_after > self.max_retry_after:
                with self._lock:
                    self._paused_until[host] = max(self._paused_until.get(host, 0), time.monotonic() + retry_after)
                raise FetchError(reason)
            raise FetchError(reason, retries=2, retry_after=retry_after)
        raise FetchError(reason)

    def _chunks(self, response: requests.Response) -> Iterator[bytes]:
        try:
            for chunk in response.iter_content(65536):
                if time.monotonic() > self._deadline:
                    raise FetchError(OUT_OF_TIME)
                if chunk:
                    yield chunk
        except requests.RequestException as exc:
            raise self._network_error(exc) from None

    def _read(self, response: requests.Response, limit: int) -> bytes:
        body = b""
        for chunk in self._chunks(response):
            body += chunk
            if len(body) >= limit:
                break
        return body[:limit]

    def _with_retries(self, action: Callable[[], Any]) -> Any:
        attempt = 0
        while True:
            try:
                return action()
            except FetchError as error:
                if attempt >= error.retries:
                    raise
                wait = error.retry_after if error.retry_after is not None else self.backoff * 2 ** attempt
                try:
                    self._wait(wait)
                except FetchError:
                    raise error from None
                attempt += 1

    def _open(self, url: str) -> Tuple[requests.Response, str]:
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or not parts.hostname:
                raise FetchError("url_invalida")
            if EXCLUDED_HOSTS.search(parts.hostname):
                raise FetchError("fuente_excluida")
            try:
                self._check_robots(url)
                response = self._request(url)
                location = self.session.get_redirect_target(response)
                if not location:
                    try:
                        self._raise_for_status(response, url)
                    except FetchError:
                        response.close()
                        raise
                    return response, url
            except FetchError as error:
                error.host = parts.netloc.lower()
                raise
            response.close()
            url = urljoin(url, location)
        raise FetchError("demasiadas_redirecciones")

    def _fetch(self, url: str, dest: Path, others: Optional[List[str]] = None) -> List[str]:
        """Guarda el PDF y devuelve []; si es una página, devuelve los PDF que declara.

        En `others` deja los que la página ofrece sin decir que sean del artículo."""
        response, final_url = self._open(url)
        temporary = dest.with_name(f"{dest.name}.{threading.get_ident()}.part")
        with response:
            chunks = self._chunks(response)
            head = b""
            for chunk in chunks:
                head += chunk
                if len(head) >= 1024:
                    break
            if not head:
                raise FetchError("respuesta_vacia")
            if not has_pdf_signature(head):
                content_type = response.headers.get("content-type", "").lower()
                is_json = "json" in content_type
                if not is_json and "html" not in content_type and not head.lstrip().startswith(b"<"):
                    raise FetchError(NOT_PDF)
                body = head
                for chunk in chunks:
                    body += chunk
                    if len(body) >= MAX_HTML_BYTES:
                        break
                if is_json:
                    try:
                        links = fuentes.archivos_de_api(json.loads(body))
                    except (ValueError, TypeError, AttributeError, KeyError):
                        links = []
                    if not links:
                        raise FetchError(NOT_PDF)
                    return [urljoin(final_url, link) for link in links]
                text = body.decode(response.encoding or "utf-8", "replace")
                title, links, loose = read_page(text, final_url)
                if CHALLENGE_TITLE.search(title):
                    raise FetchError(ANTIBOT)
                if others is not None:
                    others += [link for link in loose if link not in {url, final_url}]
                links = links or fuentes.api_dspace(final_url, text)
                links = [link for link in links if link not in {url, final_url}]
                direct = ojs_download_url(final_url)
                if direct:
                    links.append(direct)
                if not links:
                    raise FetchError(NOT_PDF)
                return links
            try:
                size = len(head)
                with temporary.open("wb") as handle:
                    handle.write(head)
                    for chunk in chunks:
                        size += len(chunk)
                        if size > MAX_PDF_BYTES:
                            raise FetchError("pdf_demasiado_grande")
                        handle.write(chunk)
                expected = response.headers.get("content-length", "")
                if not response.headers.get("content-encoding") and expected.isdigit() and size < int(expected):
                    raise FetchError("pdf_incompleto", retries=1)
                if size < MIN_PDF_BYTES:
                    raise FetchError("pdf_demasiado_chico")
                if not is_local_pdf(temporary):
                    raise FetchError("pdf_incompleto", retries=1)
                temporary.replace(dest)
            finally:
                temporary.unlink(missing_ok=True)
        return []

    # ── Fuentes de acceso abierto ────────────────────────────────────────────
    def _api(self, url: str, params: Dict[str, str], headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        def call() -> Dict[str, Any]:
            with self._request(url, follow=True, params=params, headers=headers) as response:
                if response.status_code == 404:
                    return {}
                self._raise_for_status(response, url)
                try:
                    data = response.json()
                except requests.RequestException:
                    raise FetchError("respuesta_api_invalida") from None
            return data if isinstance(data, dict) else {}
        try:
            return self._with_retries(call)
        except FetchError as error:
            if error.reason == HOST_PAUSED:
                raise FetchError(API_PAUSED) from None
            if error.reason in TRANSIENT_REASONS and error.reason.startswith("http_"):
                self._note_failure(urlsplit(url).netloc.lower())  # cupo agotado: no insistir en cada artículo
            raise

    def openalex_urls(self, record: Dict[str, Any]) -> List[str]:
        doi = _doi(record)
        work = str(record.get("openalex_id") or "").rstrip("/").rsplit("/", 1)[-1]
        if doi:
            key = "https://doi.org/" + quote(doi, safe="/")
        elif re.fullmatch(r"W\d+", work):
            key = work
        else:
            return []
        data = self._api(self.openalex_api + key, self._openalex_params(
            select="open_access,best_oa_location,primary_location,locations"))
        return self._openalex_places(data)

    def _openalex_params(self, **params: str) -> Dict[str, str]:
        if self.unpaywall_email and self.openalex_api.startswith("https://api.openalex.org/"):
            params["mailto"] = self.unpaywall_email
        return {**params, "api_key": self.openalex_key} if self.openalex_key else params

    @staticmethod
    def _openalex_places(data: Dict[str, Any]) -> List[str]:
        places = [data.get("best_oa_location"), data.get("primary_location"), *(data.get("locations") or [])]
        places = [place for place in places if isinstance(place, dict) and place.get("is_oa")]
        oa_url = (data.get("open_access") or {}).get("oa_url")
        return _unique([place.get("pdf_url") for place in places] + [oa_url]
                       + [place.get("landing_page_url") for place in places])

    def unpaywall_urls(self, record: Dict[str, Any]) -> List[str]:
        doi = _doi(record)
        if not doi or not self.unpaywall_email:
            return []
        data = self._api(self.unpaywall_api + quote(doi, safe="/"), {"email": self.unpaywall_email})
        places = [data.get("best_oa_location"), *(data.get("oa_locations") or [])]
        places = [place for place in places if isinstance(place, dict)]
        return _unique([place.get("url_for_pdf") for place in places]
                       + [place.get("url_for_landing_page") for place in places])

    def semantic_urls(self, record: Dict[str, Any]) -> List[str]:
        doi = _doi(record)
        if not doi:
            return []
        data = self._api(self.semantic_api + "DOI:" + quote(doi, safe="/"), {"fields": "openAccessPdf"},
                         {"x-api-key": self.semantic_key} if self.semantic_key else None)
        return _unique([(data.get("openAccessPdf") or {}).get("url")])

    def core_urls(self, record: Dict[str, Any]) -> List[str]:
        doi = _doi(record)
        if not doi or not self.core_key:
            return []
        data = self._api(self.core_api, {"q": f'doi:"{doi}"', "limit": "3"}, {"Authorization": f"Bearer {self.core_key}"})
        return _unique(work.get("downloadUrl") for work in data.get("results") or [] if isinstance(work, dict))

    def crossref_urls(self, record: Dict[str, Any]) -> List[str]:
        """Enlace al PDF que la editorial registró con el DOI, solo si la licencia es abierta."""
        doi = _doi(record)
        if not doi:
            return []
        work = self._api(self.crossref_api + quote(doi, safe="/"), {}).get("message") or {}
        if not any("creativecommons.org" in str(item.get("URL")) for item in work.get("license") or []):
            return []
        return _unique(item.get("URL") for item in work.get("link") or [] if "pdf" in str(item.get("content-type")))

    def eric_urls(self, record: Dict[str, Any]) -> List[str]:
        """Textos completos que ERIC ofrece de artículos en inglés, por título y autor."""
        title = re.sub(r'[":()\[\]]', " ", str(record.get("title") or ""))
        words = set(title.lower().split())
        if not words & {"the", "of", "and", "in", "for", "on", "to"} or words & {"de", "la", "el", "da", "do", "para", "dan"}:
            return []
        data = self._api(self.eric_api, {"search": f'title:"{" ".join(title.split())}"', "format": "json", "rows": "5",
                                         "fields": "id,title,author,publicationdateyear,e_fulltextauth"})
        return [f"{self.eric_files}{doc['id']}.pdf" for doc in (data.get("response") or {}).get("docs") or []
                if str(doc.get("e_fulltextauth")) == "1"
                and fuentes.mismo_trabajo(record, doc.get("title"), doc.get("author"), doc.get("publicationdateyear"))]

    def other_copy_urls(self, record: Dict[str, Any]) -> List[str]:
        """Otra copia abierta del mismo trabajo (repositorio, preprint) que OpenAlex tiene aparte."""
        title = " ".join(re.sub(r"[^\w\s]", " ", str(record.get("title") or "")).split())
        with self._lock:
            if len(title.split()) < 5 or self.title_searches <= 0:
                return []
            self.title_searches -= 1
        data = self._api(self.openalex_api.rstrip("/"), self._openalex_params(
            filter=f"title.search:{title},is_oa:true", per_page="5",
            select="id,title,publication_year,authorships,open_access,best_oa_location,primary_location,locations"))
        urls: List[str] = []
        for work in data.get("results") or []:
            authors = [((item or {}).get("author") or {}).get("display_name") for item in work.get("authorships") or []]
            if fuentes.mismo_trabajo(record, work.get("title"), authors, work.get("publication_year")):
                urls += self._openalex_places(work)
        return _unique(urls)

    # ── Entrada principal ────────────────────────────────────────────────────
    def resolve(self, record: Dict[str, Any], dest: Path) -> PdfResult:
        """Prueba los candidatos de a uno; las API se consultan solo si hace falta."""
        if is_local_pdf(dest):
            return PdfResult(path=dest, url=str(record.get("pdf_url") or ""), already_local=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.unlink(missing_ok=True)
        self._deadline = min(time.monotonic() + self.record_seconds, self.run_deadline or float("inf"))
        # Si es un artículo reprogramado, retoma lo averiguado: no repite consultas ni enlaces.
        memory = self._unfinished.pop(str(dest), None) or {"seen": set(), "refused": set(), "tried": [], "answers": {}, "paused": []}
        result = PdfResult(tried=memory["tried"])
        seen: Set[str] = memory["seen"]
        refused: Set[str] = memory["refused"]
        answers: Dict[str, List[str]] = memory["answers"]
        paused: List[Tuple[str, str, bool]] = []  # enlaces que no se pidieron por la pausa de su sitio
        down: Set[str] = set()  # sitios que ya fallaron con este artículo: otro enlace suyo no es una alternativa
        paused_hosts: Set[str] = set()
        own_hosts: Set[str] = set()  # de los pausados, el del sitio por el que se agrupa el artículo

        def attempt(urls: Iterable[str], source: str, check: bool = False) -> bool:
            pending: Deque[str] = deque()
            others: List[str] = []
            for url in urls:
                pending.extend(_unique([*fuentes.direcciones_por_plataforma(url), ojs_download_url(url), url]))
            while pending:
                url = pending.popleft()
                host = url.partition("://")[2].partition("/")[0].lower()
                if url in seen or host in refused:
                    continue
                seen.add(url)
                try:
                    links = self._with_retries(lambda: self._fetch(url, dest, others))
                except FetchError as error:
                    result.tried.append({"url": url, "reason": error.reason})
                    if self._paused_until.get(error.host or host, 0) > time.monotonic():
                        paused_hosts.add(error.host or host)
                        if (error.host or host) == site_host or (site_host in ID_RESOLVERS and url == site_url):
                            own_hosts.add(error.host or host)
                    if error.reason in TRANSIENT_REASONS:
                        down.add(error.host or host)
                    elif error.reason == HOST_PAUSED and (error.host or host) not in down:
                        paused.append((url, source, check))
                    if error.reason in {"http_401", "http_403", ANTIBOT}:
                        refused.add(error.host or host)
                    if error.reason == OUT_OF_TIME:
                        return True
                    if error.reason in {"http_404", "http_410", NOT_PDF} and fuentes.pagina_del_articulo(url):
                        pending.append(fuentes.pagina_del_articulo(url))
                    elif error.reason in {"error_conexion", "timeout"} and url.startswith("http://"):
                        pending.append("https://" + url[7:])
                    continue
                except Exception as exc:  # una URL o página malformada no debe frenar la corrida
                    print(f"  Error inesperado con {host}: {type(exc).__name__}")
                    result.tried.append({"url": url, "reason": "error_inesperado"})
                    continue
                if not links:
                    if check and not fuentes.pdf_corresponde(dest, record):
                        dest.unlink(missing_ok=True)
                        result.tried.append({"url": url, "reason": "otro_documento"})
                        continue
                    result.path, result.url, result.source = dest, url, source
                    return True
                result.tried.append({"url": url, "reason": NOT_PDF})
                pending.extendleft(reversed(links))
            # Enlaces a PDF sueltos en la página: solo valen si adentro figura el título.
            return bool(others) and not check and attempt(others[:3], source, check=True)

        own_url = str(record.get("pdf_url") or "").strip()
        found_open = bool(own_url) or str(record.get("is_oa") or "").strip().lower() in {"true", "1", "yes", "si", "sí"}
        doi = _doi(record)
        page = str(record.get("url") or "").strip()
        doi_url = f"https://doi.org/{quote(doi, safe='/')}" if doi else ""
        site_url = own_url or page or doi_url  # el mismo criterio que main.pdf_site
        site_host = site_url.partition("://")[2].partition("/")[0].lower()
        done = False
        for url, source, check in memory["paused"]:
            done = done or attempt([url], source, check)
        if own_url and not done:
            done = attempt([own_url], "enlace del registro")
        # Zenodo, Figshare, SciELO, Dialnet…: vía directa sin pasar por la página.
        direct = [link for link in (page, doi_url) if fuentes.direcciones_por_plataforma(link)]
        if not done and direct:
            found_open = True
            done = attempt([derived for link in direct for derived in fuentes.direcciones_por_plataforma(link)], "plataforma")

        def look_up(lookups: Iterable[Tuple[str, Callable[[Dict[str, Any]], List[str]]]]) -> bool:
            nonlocal found_open
            for source, lookup in lookups:
                try:
                    urls = answers[source] = answers[source] if source in answers else lookup(record)
                except FetchError as error:
                    result.tried.append({"url": source, "reason": error.reason})
                    continue
                found_open = found_open or bool(urls)
                if attempt(urls, source):
                    return True
            return False

        done = done or look_up((("openalex-cache", lambda r: cached_locations().get(r.get("record_id"), [])), ("openalex", self.openalex_urls), ("unpaywall", self.unpaywall_urls)))
        # La página del artículo solo se consulta si consta que es de acceso abierto.
        if not done and found_open:
            done = attempt(_unique([page, doi_url]), "página del artículo")
        if not done and look_up((("semantic scholar", self.semantic_urls), ("core", self.core_urls), ("crossref", self.crossref_urls),
                                 ("eric", self.eric_urls), ("otra copia", self.other_copy_urls))):
            done = True

        if not result.path:
            # Cuenta lo que pasó con los enlaces, salvo que quede una alternativa sin consultar: una
            # copia en un sitio en pausa o las dos API sin contestar. Entonces es un aplazado.
            reasons = [item["reason"] for item in result.tried if "://" in item["url"] and item["reason"] != HOST_PAUSED]
            without_links = self._without_links(result.tried, bool(doi))
            result.reason = min(reasons, key=_severity) if reasons else without_links
            if result.reason in {OUT_OF_TIME, API_PAUSED} and self._deadline == self.run_deadline and any(
                    item["reason"] == OUT_OF_TIME for item in result.tried):
                result.reason = BUDGET  # se acabó la tanda, no el tiempo del artículo
            elif paused or without_links == API_PAUSED:
                result.asked = result.reason if reasons else ""
                result.reason = HOST_PAUSED if paused else API_PAUSED
            self._plan_retry(result, paused_hosts, own_hosts, without_links == API_PAUSED)
            if result.retry_at:
                waiting = {url for url, _, _ in paused}
                self._unfinished[str(dest)] = {
                    "seen": seen - waiting, "refused": refused, "answers": answers, "paused": paused,
                    "tried": [item for item in result.tried if "://" in item["url"] and item["reason"] != HOST_PAUSED]}
        return result

    def _without_links(self, tried: List[Dict[str, str]], has_doi: bool) -> str:
        """Motivo cuando no apareció ningún enlace.

        Unpaywall y OpenAlex cubren lo mismo: alcanza con que una haya contestado. Si ninguna
        pudo, no se sabe si hay copia abierta y el caso queda aplazado."""
        failed = {item["url"]: item["reason"] for item in tried}
        if "openalex" not in failed or (has_doi and self.unpaywall_email and "unpaywall" not in failed):
            return NO_URL
        return API_PAUSED if failed["openalex"] in API_DOWN else failed["openalex"]

    def _plan_retry(self, result: PdfResult, hosts: Set[str], own: Set[str], apis_down: bool) -> None:
        """Anota cuánto falta para que venza la pausa y si conviene esperarla en esta tanda."""
        if apis_down:
            hosts = hosts | {urlsplit(self.openalex_api).netloc.lower()}
            if any(item["url"] == "unpaywall" for item in result.tried):
                hosts.add(urlsplit(self.unpaywall_api).netloc.lower())
        now = time.monotonic()
        ends = {host: self._paused_until.get(host, 0) for host in hosts if self._paused_until.get(host, 0) > now}
        if not ends:
            return
        result.wait = min(ends.values()) - now
        # A un sitio que rechaza el acceso no se lo espera para volver a pedirle.
        limit = min(now + MAX_PAUSE_IN_RUN, self.run_deadline or float("inf"))
        usable = {host: end for host, end in ends.items() if host not in self._blocked and end < limit}
        if usable and result.reason in {HOST_PAUSED, API_PAUSED}:
            site = [end for host, end in usable.items() if host in own]
            result.site_paused = bool(site)
            result.retry_at = min(site or usable.values())


def _doi(record: Dict[str, Any]) -> str:
    match = re.search(r"10\.\d{4,9}/\S+", str(record.get("doi") or ""))
    return match.group(0) if match else ""


def _unique(values: Iterable[Any]) -> List[str]:
    return list(dict.fromkeys(str(value).strip() for value in values if value and str(value).strip()))


# ── Cola persistente ─────────────────────────────────────────────────────────
class RetryQueue:
    """CSV con los PDF no conseguidos. Los agotados se conservan como constancia."""

    FIELDS = ["record_id", "title", "doi", "pdf_url", "attempts", "last_reason",
              "first_failed", "last_attempt", "status", "next_retry"]

    # Días de espera: un error pasajero vuelve en la próxima corrida; un PDF que no está, a los
    # dos días y después al mes; los agotados, cada cuatro meses, porque los embargos vencen y las revistas migran.
    FIRST_WAIT_DAYS, WAIT_DAYS, EXHAUSTED_WAIT_DAYS = 2, 30, 120
    MAX_DEFERRED_DAYS = 14
    REFUSED_WAIT_DAYS = 14  # tras un rechazo del sitio
    MAX_PAUSE_DAYS = 30  # tope a la pausa que pide un sitio: un Retry-After de un año suele ser un error

    def __init__(self, path: Path, max_attempts: int = 4) -> None:
        self.path = path
        self.max_attempts = max(1, max_attempts)
        self.rows: Dict[str, Dict[str, Any]] = {}
        if path.exists():
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    row = {name: row.get(name) or "" for name in self.FIELDS}
                    row["attempts"] = int(row["attempts"]) if row["attempts"].isdigit() else 0
                    row["next_retry"] = row["next_retry"] or self._next(row)
                    self.rows[self.key(row)] = row

    @staticmethod
    def key(record: Dict[str, Any]) -> str:
        return str(record.get("record_id") or record.get("doi") or record.get("title") or "").strip()

    def add(self, record: Dict[str, Any], reason: str, wait: float = 0, asked: str = "") -> int:
        """`wait`: segundos de pausa que pidió el sitio; el reintento no se programa antes.
        `asked`: motivo de los enlaces ya consultados de un aplazado; ese sí gasta un intento."""
        key = self.key(record)
        today = date.today().isoformat()
        row = self.rows.setdefault(key, {"attempts": 0, "first_failed": today, "last_attempt": ""})
        row.update({name: str(record.get(name) or "") for name in ("record_id", "title", "doi", "pdf_url")})
        row["last_reason"] = reason
        if reason not in FREE_REASONS or asked:
            row["attempts"] += 1
            row["last_attempt"] = today
        row["status"] = "agotado" if row["attempts"] >= self.max_attempts else "pendiente"
        row["next_retry"] = self._next(row)
        if reason in {HOST_PAUSED, API_PAUSED}:
            # Un aplazado no gasta intentos; para no repetirlo en cada corrida sin fin, la espera
            # crece con su antigüedad en la cola: de un día a dos semanas.
            try:
                age = (date.today() - date.fromisoformat(row["first_failed"])).days
            except ValueError:
                age = 0
            delay = max(1, min(self.MAX_DEFERRED_DAYS, age // 4))
            if asked and row["status"] == "agotado":
                delay = self.EXHAUSTED_WAIT_DAYS
            elif asked in REFUSED_REASONS:  # la próxima vez se le vuelve a pedir al que rechazó
                delay = self.REFUSED_WAIT_DAYS
            row["next_retry"] = (date.today() + timedelta(days=delay)).isoformat()
        if wait > 0:
            # La cola guarda días: se redondea al siguiente, con un minuto de gracia para las cuotas
            # que se renuevan a medianoche.
            end = datetime.now() + timedelta(seconds=min(wait, self.MAX_PAUSE_DAYS * 86400) - 60)
            day = min(end.date() + timedelta(days=1), date.today() + timedelta(days=self.MAX_PAUSE_DAYS))
            row["next_retry"] = max(row["next_retry"], day.isoformat())
        return row["attempts"]

    def discard(self, record: Dict[str, Any]) -> None:
        self.rows.pop(self.key(record), None)

    def due(self, master: Iterable[Dict[str, Any]], skip: Set[str]) -> List[Dict[str, Any]]:
        """Pendientes con sus datos actuales; descarta los que ya no están en el corpus."""
        by_key: Dict[str, Dict[str, Any]] = {}
        by_doi: Dict[str, Dict[str, Any]] = {}
        for record in master:
            by_key[self.key(record)] = record
            if _doi(record):
                by_doi[_doi(record).lower()] = record
        if not by_key:  # maestro ilegible: no se puede armar el nombre ni depurar la cola
            return []
        selected = []
        for key, row in list(self.rows.items()):
            current = by_key.get(key) or by_doi.get(_doi(row).lower())
            if current is None:
                del self.rows[key]
                continue
            if current is not None and self.key(current) != key:
                # Quedó fusionado con otro registro del mismo DOI.
                del self.rows[key]
                key = self.key(current)
                if key in self.rows:
                    continue
                self.rows[key] = {**row, "record_id": current.get("record_id", "")}
            if key not in skip and self._ready(row):
                selected.append((row["attempts"], row["last_attempt"], len(selected), current))
        return [item[-1] for item in sorted(selected, key=lambda item: item[:3])]

    def _next(self, row):
        reason = row["last_reason"]
        try:
            last = date.fromisoformat(row["last_attempt"])
        except ValueError:
            last = date.today()
        if reason in FREE_REASONS:
            return date.today().isoformat()
        if row["status"] == "agotado":
            delay = self.EXHAUSTED_WAIT_DAYS
        elif reason in REFUSED_REASONS:
            delay = self.REFUSED_WAIT_DAYS
        elif reason in TRANSIENT_REASONS:
            delay = 0 if row["attempts"] < 2 else 2 ** min(4, row["attempts"] - 1)
        else:
            delay = self.FIRST_WAIT_DAYS if row["attempts"] < 2 else self.WAIT_DAYS
        return (last + timedelta(days=delay)).isoformat()

    def _ready(self, row):
        return (row.get("next_retry") or self._next(row)) <= date.today().isoformat()

    def count(self, status: str) -> int:
        return sum(row["status"] == status for row in self.rows.values())

    def save(self) -> None:
        temporary = self.path.with_name(self.path.name + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=self.FIELDS)
            writer.writeheader()
            writer.writerows(self.rows.values())
        temporary.replace(self.path)
