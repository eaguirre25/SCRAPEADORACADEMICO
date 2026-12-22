"""Qué dirección prueba cada plataforma para entregar el PDF de un artículo.

Funciones sin red: traducen el enlace o el DOI de un registro a la vía de descarga que cada sitio
publica, leen las respuestas de sus API y eligen, entre varios archivos, el del trabajo.
`pdf_resolver.py` hace los pedidos.
"""
from __future__ import annotations

import difflib
import re
import shutil
import subprocess
import unicodedata
from html import unescape
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple
from urllib.parse import parse_qs, quote, unquote, urlsplit

# API públicas pensadas para programas: no se rastrean, se consultan.
API_PUBLICAS = re.compile(r"https://(?:api\.figshare\.com/v2/articles/|doaj\.org/api/articles/)")
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
# Archivos que acompañan a una tesis en los repositorios y no son la tesis.
ANEXO = re.compile(r"autoriza|licen[cs]|acta\b|acta[_ -]|turnitin|similitud|similarity|antiplagio|originalidad|declara|formulario|"
                   r"formato|constancia|caratula|portada|cover|resumen|abstract|anexo|presentaci|poster", re.I)
_PARA_BAJAR = re.compile(r"\bpdf\b|descarg|baixar|download|texto completo|articulo completo|artigo completo|full[\s-]?text|\bver documento\b", re.I)
_OTRO_FORMATO = re.compile(r"\b(?:html|xml|epub|mp3|audio|visor|flip|resumen|abstract)\b", re.I)


def sin_acentos(texto: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", unescape(str(texto or ""))) if not unicodedata.combining(c))


def _palabras(texto: Any) -> List[str]:
    return re.findall(r"\w+", re.sub(r"<[^>]+>", " ", sin_acentos(texto)).casefold())


def direcciones_por_plataforma(url: str) -> List[str]:
    """Vías de descarga que corresponden a este enlace; [] si no es una plataforma conocida."""
    try:
        partes = urlsplit(url)
    except ValueError:  # dirección malformada
        return []
    host, ruta = (partes.hostname or "").lower().removeprefix("www."), partes.path
    doi = unquote(ruta).lstrip("/") if host in {"doi.org", "dx.doi.org"} else ""

    def hallar(patron: str, texto: str) -> str:
        m = re.search(patron, texto, re.I)
        return m.group(1) if m else ""

    if n := (hallar(r"^10\.5281/zenodo\.(\d+)", doi) or (hallar(r"/records?/(\d+)", ruta) if host == "zenodo.org" else "")):
        return [f"https://zenodo.org/api/records/{n}/files"]
    if n := (hallar(r"figshare\.(\d+)", doi) or (hallar(r"/(\d{5,})(?:/\d+)?/?$", ruta) if host.endswith("figshare.com") and "/articles/" in ruta else "")):
        return [f"https://api.figshare.com/v2/articles/{n}"]
    if n := (hallar(r"osf\.io/([a-z0-9]{5,})", doi) or (hallar(r"^/(?:preprints/(?:\w+/)?)?([a-z0-9]{5})(?:_v\d+)?/?$", ruta) if host == "osf.io" else "")):
        return [f"https://osf.io/{n}/download"]
    if n := hallar(r"^10\.48550/arxiv\.(.+)$", doi) or (hallar(r"^/abs/(.+)$", ruta) if host == "arxiv.org" else ""):
        return [f"https://arxiv.org/pdf/{n}"]
    if host == "doaj.org" and (n := hallar(r"/article/([0-9a-f]{32})", ruta)):
        return [f"https://doaj.org/api/articles/{n}"]
    if host in {"ncbi.nlm.nih.gov", "pmc.ncbi.nlm.nih.gov", "europepmc.org"} and (n := hallar(r"/(?:pmc/)?articles?/(?:pmc)?/?(?:pmc)?(\d+)", ruta)):
        return [f"https://europepmc.org/articles/PMC{n}?pdf=render"]
    if host == "dialnet.unirioja.es" and (n := (parse_qs(partes.query).get("codigo") or [""])[0]) and n.isdigit():
        carpeta = "tesis" if "tesis" in ruta else "libro" if "libro" in ruta else "articulo"
        return [f"https://dialnet.unirioja.es/descarga/{carpeta}/{n}.pdf"]
    if "scielo" in host:
        if "script=sci_arttext" in partes.query or "script=sci_abstract" in partes.query:
            return [re.sub(r"script=sci_(?:arttext|abstract)", "script=sci_pdf", url)]
        if re.match(r"/j/[^/]+/a/[^/]+/?", ruta) and "format=pdf" not in partes.query:
            idioma = (parse_qs(partes.query).get("lang") or [""])[0]
            return [f"{partes.scheme}://{partes.netloc}{ruta}?format=pdf" + (f"&lang={idioma}" if idioma else "")]
    if re.search(r"(?:^|\.)hal\.|archives-ouvertes\.fr$|hal\.science$", host) and (n := hallar(r"^/([a-z]+-\d+)(?:v\d+)?/?$", ruta)):
        return [f"{partes.scheme}://{partes.netloc}/{n}/document"]
    if host == "eric.ed.gov" and (n := hallar(r"id=((?:EJ|ED)\d+)", partes.query)):
        return [f"https://files.eric.ed.gov/fulltext/{n.upper()}.pdf"]
    if "/doi/epdf/" in ruta or "/doi/epub/" in ruta:
        return [re.sub(r"/doi/(?:epdf|epub)/", "/doi/pdf/", url.partition("?")[0])]
    return []


def pagina_del_articulo(url: str) -> str:
    """OJS: de un archivo que ya no está (la revista migró) a la página que enlaza el vigente."""
    m = re.match(r"(.*/article)/(?:download|view|viewFile)/([^/?#]+)/[^/?#]+", url)
    return f"{m.group(1)}/view/{m.group(2)}" if m else ""


def ordenar_archivos(archivos: Iterable[Tuple[str, str]]) -> List[str]:
    """[(nombre, dirección)] -> direcciones de los PDF, con autorizaciones y anexos al final."""
    pdfs = [(bool(ANEXO.search(sin_acentos(unquote(nombre)))), i, url) for i, (nombre, url) in enumerate(archivos) if url]
    return list(dict.fromkeys(url for _, _, url in sorted(pdfs)))


def archivos_de_api(datos: Any) -> List[str]:
    """PDF, o próximo paso, que informa la API de Zenodo, Figshare, DOAJ o DSpace 7."""
    if not isinstance(datos, dict):
        return []
    pares: List[Tuple[str, str]] = []
    for f in datos.get("entries") or []:  # Zenodo
        pares.append((str(f.get("key", "")), (f.get("links") or {}).get("content", "")))
    for f in datos.get("files") or []:  # Figshare
        if isinstance(f, dict):
            pares.append((str(f.get("name", "")), f.get("download_url", "")))
    if pares:
        return ordenar_archivos((n, u) for n, u in pares if n.lower().endswith(".pdf"))
    enlaces = (datos.get("bibjson") or {}).get("link") or []  # DOAJ
    if enlaces:
        return [e["url"] for e in enlaces if isinstance(e, dict) and e.get("type") == "fulltext" and e.get("url")]
    embebido = datos.get("_embedded") or {}  # DSpace 7: los archivos del grupo ORIGINAL
    for grupo in embebido.get("bundles") or []:
        if grupo.get("name") == "ORIGINAL":
            archivos = ((grupo.get("_embedded") or {}).get("bitstreams") or {}).get("_embedded", {}).get("bitstreams") or []
            pares += [(str(a.get("name", "")), ((a.get("_links") or {}).get("content") or {}).get("href", "")) for a in archivos]
    if pares:
        return ordenar_archivos((n, u) for n, u in pares if n.lower().endswith(".pdf"))
    item = ((datos.get("_links") or {}).get("bundles") or {}).get("href", "")
    return [item + "?embed=bitstreams"] if item and datos.get("type") == "item" else []


def api_dspace(url: str, html: str) -> List[str]:
    """DSpace 7 arma la página en el navegador: si vino vacía, se le pregunta a su API."""
    if not re.search(r"dspace|<ds-app|/server/api", html[:200_000], re.I):
        return []
    partes = urlsplit(url)
    base = f"{partes.scheme}://{partes.netloc}/server/api"
    if m := re.search(rf"/items/({UUID})(?:/?$)", partes.path, re.I):
        return [f"{base}/core/items/{m.group(1)}/bundles?embed=bitstreams"]
    if m := re.search(r"/handle/([^/?#]+/[^/?#]+)", partes.path):
        return [f"{base}/pid/find?id={quote(m.group(1), safe='/')}"]
    return []


def es_enlace_de_descarga(texto: str, clase: str) -> bool:
    texto = sin_acentos(texto)
    return bool(re.search(r"pdf", clase) or _PARA_BAJAR.search(texto) or ("galley" in clase and not _OTRO_FORMATO.search(texto)))


# ── ¿Es el mismo trabajo? ────────────────────────────────────────────────────
def apellidos(autores: Any) -> set:
    """Palabras de los nombres de los autores: alcanza para comprobar que comparten alguno."""
    if isinstance(autores, str):
        autores = autores.split(";")
    return {p for a in autores or [] for p in _palabras(a) if len(p) > 2}


def mismo_trabajo(registro: Dict[str, Any], titulo: Any, autores: Any, anio: Any = None) -> bool:
    a, b = " ".join(_palabras(registro.get("title"))), " ".join(_palabras(titulo))
    if len(a.split()) < 4 or difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() < 0.93:
        return False
    propios = str(registro.get("publication_year") or "")[:4]
    if propios.isdigit() and str(anio or "")[:4].isdigit() and abs(int(propios) - int(str(anio)[:4])) > 3:
        return False
    return bool(apellidos(registro.get("authors")) & apellidos(autores))


def pdf_corresponde(path: Path, registro: Dict[str, Any]) -> bool:
    """El título figura en las primeras páginas. Sin `pdftotext` o sin texto legible, no consta."""
    programa = shutil.which("pdftotext")
    titulo = {p for p in _palabras(registro.get("title")) if len(p) > 3}
    if not programa or len(titulo) < 3:
        return False
    try:
        texto = subprocess.run([programa, "-l", "4", "-q", str(path), "-"], capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return False
    return len(titulo & set(_palabras(texto))) / len(titulo) >= 0.75
