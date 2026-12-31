#!/usr/bin/env python3
"""
Scraper acumulativo sobre dirección escolar / gestión escolar.
Fuentes:
- OpenAlex (API REST)
- CONICET Digital (OpenSearch/Atom + fallback REST)
- SEDICI - UNLP (OAI-PMH)
- RIAA - UNSAM (OAI-PMH)
Deduplicación por capas:
1. DOI exacto
2. Similitud de título > 92% + mismo año
3. Similitud de título > 80% + primer autor similar + mismo año
"""
from __future__ import annotations
import csv
import gzip
import heapq
import io
import json
import os
import re
import smtplib
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import parsedate_to_datetime
from functools import lru_cache
from pathlib import Path
from pdf_resolver import BUDGET, DEFERRED_REASONS, DRIVE_FAILED, NO_URL, OUT_OF_TIME, PdfResolver, PdfResult, RetryQueue, env_number
from vinculos_pdf import PdfsEnDrive, leer_manifiesto, clave
from publication_identity import canonical_url, same_publication_url, conflicting_dois, authors_compatible
from typing import Any, Deque, Dict, Iterator, List, Optional, Set, Tuple
from urllib.parse import urlparse
import requests
import openpyxl
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
try:
    from drive_uploader import DriveUploader
    DRIVE_AVAILABLE = True
except ImportError:
    DRIVE_AVAILABLE = False
# ── Configuración ─────────────────────────────────────────────────────────────
SEARCH_TERMS: List[str] = [
    "gestión escolar",
    "dirección escolar",
    "gestión educativa",
    "liderazgo escolar",
    "liderazgo directivo",
    "equipo directivo",
    "director escolar",
    "school management",
    "educational leadership",
    "school leadership",
    "school principal",
    "instructional leadership",
    "principalship",
    "gestão escolar",
    "diretor escolar",
    "dirección escolar Argentina",
    "gestión escolar Argentina",
    "liderazgo escolar Argentina",
    "equipo directivo escuela Argentina",
]
OAI_SOURCES = [
    {
        "name":          "SEDICI-UNLP",
        "url":           "https://sedici.unlp.edu.ar/oai/request",
        "recent_pages": 10,
        "max_pages":     60,
    },
    {
        "name":          "RIAA-UNSAM",
        "url":           "https://ri.unsam.edu.ar/server/oai/request",
        "alternate_url": "https://ri.unsam.edu.ar/oai/request",
        "recent_pages": 10,
        "max_pages":     30,
    },
]
# Términos ampliados para OAI-PMH
OAI_SEARCH_TERMS: List[str] = [
    "gestión escolar", "dirección escolar", "gestión educativa",
    "school management", "educational leadership",
    "school principal", "principalship", "headteacher",
    "conducción escolar", "administración escolar",
    "director escolar", "liderazgo educativo",
    "liderazgo escolar", "director de escuela",
]
CONICET_REST_URL = "https://ri.conicet.gov.ar/server/api/discover/search/objects"
CONICET_OPENSEARCH_URL = "https://ri.conicet.gov.ar/open-search/discover"
CONICET_SEARCH_TERMS: List[str] = [
    "gestión escolar", "gestion escolar",
    "dirección escolar", "direccion escolar",
    "gestión educativa", "gestion educativa",
    "school management", "educational leadership",
    "school principal", "principalship", "headteacher",
    "director escolar", "director de escuela",
    "liderazgo educativo", "liderazgo escolar",
    "conducción escolar", "conduccion escolar",
    "administración escolar", "administracion escolar",
]
# Para CONICET se usa sin recorte temporal por defecto, así coincide con el buscador del RI.
CONICET_START_YEAR: Optional[int] = None
START_DATE         = "2020-01-01"
# Pasada por relevancia: las 600 obras más relevantes de cada término desde START_DATE.
MAX_PAGES_PER_TERM: Optional[int] = 3
# Pasada de novedades: TODO lo publicado desde la última corrida completa menos un
# solapamiento, porque OpenAlex indexa muchas obras semanas después de su fecha de
# publicación. Buscar por fecha de alta (from_created_date) exige una clave paga.
OPENALEX_OVERLAP_DAYS   = 120
OPENALEX_WINDOW_PAGES   = 50
OAI_OVERLAP_DAYS        = 7
# Campos pedidos a OpenAlex (reduce mucho la respuesta).
OPENALEX_SELECT = ("id,ids,doi,title,display_name,publication_year,publication_date,type,"
                   "primary_location,best_oa_location,open_access,authorships,abstract_inverted_index,"
                   "keywords,topics,biblio,referenced_works")
# Red
HTTP_ATTEMPTS   = 4
HTTP_MAX_WAIT   = 120   # si la fuente pide esperar más, se da por agotado el cupo
MAX_FAILED_TERMS = 3    # términos seguidos con error antes de abandonar la fuente
CONTACT_FALLBACK = "scrapeadoracademico@users.noreply.github.com"
# Umbrales de deduplicación fuzzy
FUZZY_TITLE_HIGH   = 0.92   # título solo → duplicado
FUZZY_TITLE_LOW    = 0.80   # título + autor → duplicado
FUZZY_AUTHOR_MIN   = 0.85
EMAIL_ITEM_LIMIT   = 50
BASE_DIR   = Path(__file__).resolve().parent
DATA_DIR   = BASE_DIR / "data"
MASTER_CSV = DATA_DIR / "master_records.csv"
SEEN_IDS_JSON = DATA_DIR / "seen_ids.json"
EXCEL_FILE = DATA_DIR / "publicaciones.xlsx"
PDFS_DIR   = DATA_DIR / "pdfs"
LATEST_RELEVANT_CSV = DATA_DIR / "latest_relevant_records.csv"
PDF_UPLOAD_REPORT = DATA_DIR / "pdf_upload_report.json"
RUN_REPORT_JSON = DATA_DIR / "scraper_run_report.json"
OPENALEX_REFERENCES = DATA_DIR / "openalex_references.csv.gz"
REFERENCE_FIELDS = ["record_id", "openalex_id", "referenced_works"]
# Un resumen muy largo no debe impedir leer el maestro.
csv.field_size_limit(10_000_000)
PDF_RETRY_QUEUE = DATA_DIR / "pdf_retry_queue.csv"
CSV_FIELDS = [
    "record_id", "first_seen_date", "search_term", "source",
    "origin", "document_type", "authors", "title", "abstract",
    "keywords", "publication_year", "publication_date",
    "doi", "url", "openalex_id", "is_oa", "pdf_url",
    "keyword_provenance", "volume", "issue", "pages", "license",
]
# Procedencia de las palabras clave. OpenAlex las asigna con un algoritmo; los
# repositorios mezclan en dc:subject las del autor y las de catalogación.
PROV_OPENALEX_KEYWORDS = "OpenAlex · keywords de indexación automática (no de autor)"
PROV_OPENALEX_TOPICS = "OpenAlex · topics de clasificación automática (no de autor)"
def repository_provenance(source_name: str) -> str:
    return f"{source_name} · dc:subject del repositorio (autor y catalogación sin distinguir)"
# Namespaces OAI-PMH
OAI_NS = {
    "oai":    "http://www.openarchives.org/OAI/2.0/",
    "dc":     "http://purl.org/dc/elements/1.1/",
    "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/",
}
# ── Helpers ───────────────────────────────────────────────────────────────────
def as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}
@lru_cache(maxsize=100_000)
def normalize_text(text: Optional[str]) -> str:
    if not text:
        return ""
    text = text.casefold().strip()
    text = re.sub(r"\s+", " ", text)
    # quitar puntuación para comparación
    text = re.sub(r"[^\w\s]", "", text)
    return text
def normalize_doi(doi_value: Optional[str]) -> str:
    if not doi_value:
        return ""
    doi_value = doi_value.strip()
    if "doi.org/" in doi_value:
        doi_value = doi_value.split("doi.org/")[-1]
    return doi_value.lower().strip()
def build_signature(title: Optional[str], year: Any) -> str:
    return f"{normalize_text(title)}::{str(year or '').strip()}"
def get_first_author(authors_str: str) -> str:
    if not authors_str:
        return ""
    return normalize_text(authors_str.split(";")[0].strip())
def build_headers() -> Dict[str, str]:
    email = os.getenv("CONTACT_EMAIL", "").strip() or os.getenv("GMAIL_USER", "").strip() or CONTACT_FALLBACK
    return {"User-Agent": f"academic-scraper/3.0 (mailto:{email})"}
class SourceError(Exception):
    """Fallo de una fuente. El mensaje nunca incluye la URL: el informe es público
    y la URL puede llevar la clave de la API."""
    def __init__(self, message: str, status: int = 0, quota: bool = False):
        super().__init__(message)
        self.status = status
        self.quota = quota
def _retry_after(resp: Any) -> float:
    raw = str(resp.headers.get("Retry-After") or "").strip()
    if raw.isdigit():
        return float(raw)
    try:
        return max(0.0, (parsedate_to_datetime(raw) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return 0.0
def http_get(url: str, params: Optional[Dict[str, Any]] = None, timeout: int = 30,
             headers: Optional[Dict[str, str]] = None) -> Any:
    """GET con reintentos ante 429, 5xx y cortes de red, respetando Retry-After."""
    message = ""
    status = 0
    for attempt in range(HTTP_ATTEMPTS):
        wait = float(2 ** (attempt + 1))
        try:
            resp = requests.get(url, params=params, headers=headers or build_headers(), timeout=timeout)
        except requests.RequestException as exc:
            message, status = f"sin conexión ({type(exc).__name__})", 0
        else:
            status = resp.status_code
            if status < 400:
                return resp
            message = f"HTTP {status}"
            if status != 429 and status < 500:
                raise SourceError(message, status)
            asked = _retry_after(resp)
            if asked > HTTP_MAX_WAIT or (status == 429 and str(resp.headers.get("X-RateLimit-Remaining")) == "0"):
                raise SourceError(f"{message}: cupo diario agotado", status, quota=True)
            wait = max(wait, asked)
        if attempt < HTTP_ATTEMPTS - 1:
            time.sleep(wait)
    raise SourceError(f"{message} tras {HTTP_ATTEMPTS} intentos", status)
@dataclass
class SourceRun:
    """Lo que pasó con una fuente en esta corrida."""
    consultados: int = 0
    nuevos: int = 0
    reingresados: int = 0      # vistos antes y no conservados en el maestro (rechazados o duplicados)
    ya_en_maestro: int = 0
    omitidos: int = 0          # registros mal formados
    desde: str = ""
    truncada: bool = False
    errores: List[str] = field(default_factory=list)
    avisos: List[str] = field(default_factory=list)
    terminos: Dict[str, Any] = field(default_factory=dict)
    token: str = ""            # reanudación OAI-PMH
    _seguidos: int = 0
    @property
    def completa(self) -> bool:
        return not self.errores and not self.truncada
    def error(self, message: str) -> None:
        print(f"    Error: {message}")
        self.errores.append(message[:300])
    def term_failed(self, term: str, exc: Exception) -> bool:
        """Anota el error; True si conviene abandonar la fuente."""
        detail = str(exc) if isinstance(exc, SourceError) else type(exc).__name__
        self.error(f"«{term}»: {detail}")
        self._seguidos += 1
        if getattr(exc, "quota", False) or self._seguidos >= MAX_FAILED_TERMS:
            self.error("fuente abandonada en esta corrida; se retoma en la próxima")
            return True
        return False
    def term_ok(self) -> None:
        self._seguidos = 0
def load_run_state() -> Dict[str, Dict[str, Any]]:
    """Estado por fuente que dejó la corrida anterior."""
    try:
        sources = json.loads(RUN_REPORT_JSON.read_text(encoding="utf-8")).get("fuentes")
        return {k: v for k, v in sources.items() if isinstance(v, dict)}
    except Exception:
        return {}
def window_start(last_success: Any, overlap_days: int, default: date) -> str:
    """Inicio de la ventana: última corrida completa menos el solapamiento."""
    try:
        base = min(date.fromisoformat(str(last_success)[:10]), date.today())
    except ValueError:
        base = default
    return max((base - timedelta(days=overlap_days)).isoformat(), START_DATE)
def infer_source(row: Dict[str, Any]) -> str:
    source = str(row.get("source", "") or "").strip()
    if source:
        return source
    url = str(row.get("url", "") or "").lower()
    origin = str(row.get("origin", "") or "").lower()
    openalex_id = str(row.get("openalex_id", "") or "").strip()
    if "ri.conicet" in url or "conicet" in origin:
        return "CONICET Digital"
    if "ri.unsam.edu.ar" in url or "repositorio.unsam" in url or "unsam" in origin:
        return "RIAA-UNSAM"
    if "sedici.unlp.edu.ar" in url or "sedici" in origin:
        return "SEDICI-UNLP"
    if openalex_id or "api.openalex.org" in url or "doi.org" in url or "dx.doi.org" in url:
        return "OpenAlex"
    return "Repositorio / Otro"
def infer_origin(row: Dict[str, Any]) -> str:
    origin = str(row.get("origin", "") or "").strip()
    if origin:
        return origin
    return infer_source(row)
def normalize_bool(value: Any) -> str:
    if isinstance(value, bool):
        return "True" if value else "False"
    text = str(value or "").strip().lower()
    return "True" if text in {"1", "true", "yes", "sí", "si"} else "False"

def split_merged_values(value: Any) -> List[str]:
    text = str(value or "").strip()
    if not text:
        return []
    parts = re.split(r"\s*\|\s*", text)
    cleaned: List[str] = []
    seen: Set[str] = set()
    for part in parts:
        part = part.strip()
        key = normalize_text(part)
        if part and key and key not in seen:
            seen.add(key)
            cleaned.append(part)
    return cleaned

def merge_pipe_values(left: Any, right: Any) -> str:
    merged: List[str] = []
    seen: Set[str] = set()
    for raw in [left, right]:
        for part in split_merged_values(raw):
            key = normalize_text(part)
            if key and key not in seen:
                seen.add(key)
                merged.append(part)
    return " | ".join(merged)
def _write_master(rows: List[Dict[str, Any]]) -> None:
    """Escritura atómica: un corte a mitad de camino no deja el maestro truncado."""
    temporary = MASTER_CSV.with_suffix(".csv.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in CSV_FIELDS})
    temporary.replace(MASTER_CSV)
def migrate_master_csv_schema() -> None:
    if not MASTER_CSV.exists():
        return
    try:
        with MASTER_CSV.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            old_fields = list(reader.fieldnames or [])
            rows = list(reader)
    except Exception as exc:
        print(f"No se pudo leer CSV maestro para migración: {exc}")
        return
    # Preserve enrichment, review and future metadata columns during ingestion.
    CSV_FIELDS.extend(field for field in old_fields if field not in CSV_FIELDS)
    if old_fields == CSV_FIELDS:
        return
    migrated_rows: List[Dict[str, Any]] = []
    for row in rows:
        migrated_rows.append({
            **row,
            "record_id":        str(row.get("record_id", "") or "").strip(),
            "first_seen_date":  str(row.get("first_seen_date", "") or "").strip(),
            "search_term":      str(row.get("search_term", "") or "").strip(),
            "source":           infer_source(row),
            "origin":           infer_origin(row),
            "document_type":    str(row.get("document_type", "") or "").strip(),
            "authors":          str(row.get("authors", "") or "").strip(),
            "title":            str(row.get("title", "") or "").strip(),
            "abstract":         str(row.get("abstract", "") or "").strip(),
            "keywords":         str(row.get("keywords", "") or "").strip(),
            "publication_year": str(row.get("publication_year", "") or "").strip(),
            "publication_date": str(row.get("publication_date", "") or "").strip(),
            "doi":              normalize_doi(row.get("doi", "")),
            "url":              str(row.get("url", "") or "").strip(),
            "openalex_id":      str(row.get("openalex_id", "") or "").strip(),
            "is_oa":            normalize_bool(row.get("is_oa", "")),
            "pdf_url":          str(row.get("pdf_url", "") or "").strip(),
        })
    _write_master(migrated_rows)
    print(f"CSV maestro migrado a esquema actual ({len(migrated_rows)} registros).")
# ── Persistencia ──────────────────────────────────────────────────────────────
def ensure_storage() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PDFS_DIR.mkdir(parents=True, exist_ok=True)
    if not MASTER_CSV.exists():
        with MASTER_CSV.open("w", encoding="utf-8", newline="") as f:
            csv.DictWriter(f, fieldnames=CSV_FIELDS).writeheader()
    if not SEEN_IDS_JSON.exists():
        SEEN_IDS_JSON.write_text("{}", encoding="utf-8")
    migrate_master_csv_schema()
def load_seen_ids() -> Set[str]:
    try:
        data = json.loads(SEEN_IDS_JSON.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return set(data.keys())
    except Exception:
        pass
    return set()
def save_seen_ids(seen_ids: Set[str]) -> None:
    SEEN_IDS_JSON.write_text(
        json.dumps({k: True for k in sorted(seen_ids)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
def load_existing_signatures() -> Set[str]:
    sigs: Set[str] = set()
    if not MASTER_CSV.exists():
        return sigs
    try:
        with MASTER_CSV.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                sigs.add(build_signature(row.get("title", ""), row.get("publication_year", "")))
    except Exception as e:
        print(f"Error leyendo signatures: {e}")
    return sigs
def build_fuzzy_index() -> Dict[str, List[Tuple[str, str]]]:
    """Índice año → [(título_norm, primer_autor)] para dedup fuzzy."""
    index: Dict[str, List[Tuple[str, str]]] = {}
    if not MASTER_CSV.exists():
        return index
    try:
        with MASTER_CSV.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                year = str(row.get("publication_year", "") or "").strip()
                t    = normalize_text(row.get("title", ""))
                a    = get_first_author(row.get("authors", ""))
                index.setdefault(year, []).append((t, a))
    except Exception as e:
        print(f"Error construyendo índice fuzzy: {e}")
    return index
def is_fuzzy_duplicate(
    record: Dict[str, Any],
    fuzzy_index: Dict[str, List[Tuple[str, str]]],
) -> bool:
    """
    Tres capas de dedup:
    1. DOI exacto → manejado en seen_ids (antes de llamar esta función)
    2. sim(título) > 0.92 + mismo año → duplicado
    3. sim(título) > 0.80 + sim(primer autor) > 0.85 + mismo año → duplicado
    """
    year       = str(record.get("publication_year", "") or "").strip()
    title_norm = normalize_text(record.get("title", ""))
    first_auth = get_first_author(record.get("authors", ""))
    if not title_norm or not year:
        return False
    for (ex_title, ex_author) in fuzzy_index.get(year, []):
        if not ex_title:
            continue
        sim = SequenceMatcher(None, title_norm, ex_title).ratio()
        if sim >= FUZZY_TITLE_HIGH:
            return True
        if sim >= FUZZY_TITLE_LOW and first_auth and ex_author:
            if SequenceMatcher(None, first_auth, ex_author).ratio() >= FUZZY_AUTHOR_MIN:
                return True
    return False
def append_master_records(records: List[Dict[str, Any]]) -> None:
    if not records:
        return
    migrate_master_csv_schema()
    with MASTER_CSV.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        for record in records:
            writer.writerow({k: record.get(k, "") for k in CSV_FIELDS})

def write_all_records(rows: List[Dict[str, Any]]) -> None:
    migrate_master_csv_schema()
    _write_master(rows)

def find_fuzzy_duplicate_target(
    record: Dict[str, Any],
    fuzzy_index: Dict[str, List[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    year       = str(record.get("publication_year", "") or "").strip()
    title_norm = normalize_text(record.get("title", ""))
    if not title_norm or not year:
        return None
    for candidate in fuzzy_index.get(year, []):
        ex_title = normalize_text(candidate.get("title", ""))
        if not ex_title:
            continue
        # Cotas baratas de la similitud: con miles de registros por año, calcularla
        # siempre llevaría la corrida a horas. No cambian el resultado.
        shorter, longer = sorted((len(title_norm), len(ex_title)))
        if 2 * shorter < FUZZY_TITLE_LOW * (shorter + longer):
            continue
        matcher = SequenceMatcher(None, title_norm, ex_title)
        if matcher.quick_ratio() < FUZZY_TITLE_LOW or matcher.ratio() < FUZZY_TITLE_LOW:
            continue
        if conflicting_dois(record, candidate):
            continue
        if authors_compatible(record.get("authors"), candidate.get("authors")):
            return candidate
    return None

def count_master_records() -> int:
    if not MASTER_CSV.exists():
        return 0
    try:
        with MASTER_CSV.open("r", encoding="utf-8-sig", newline="") as f:
            return sum(1 for _ in csv.DictReader(f))
    except Exception:
        return 0
def read_all_records() -> List[Dict[str, str]]:
    if not MASTER_CSV.exists():
        print("CSV maestro no encontrado.")
        return []
    try:
        csv.field_size_limit(10_000_000)
        with MASTER_CSV.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            print(f"CSV leído: {len(rows)} registros")
            return rows
    except Exception as e:
        print(f"Error leyendo CSV maestro: {e}")
        return []
# ── OpenAlex ──────────────────────────────────────────────────────────────────
def reconstruct_abstract(abstract_inverted_index: Any) -> str:
    if not isinstance(abstract_inverted_index, dict):
        return ""
    tokens: List[Tuple[int, str]] = []
    for word, positions in abstract_inverted_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int):
                tokens.append((pos, word))
    if not tokens:
        return ""
    tokens.sort(key=lambda x: x[0])
    return " ".join(w for _, w in tokens)
def extract_authors(work: Dict[str, Any]) -> str:
    authorships = work.get("authorships") or []
    if not isinstance(authorships, list):
        return ""
    names: List[str] = []
    for authorship in authorships:
        if not isinstance(authorship, dict):
            continue
        author = as_dict(authorship.get("author"))
        raw_name = (author.get("display_name", "") or authorship.get("raw_author_name", "") or "").strip()
        if raw_name:
            names.append(raw_name)
    return "; ".join(names)
def extract_keywords(work: Dict[str, Any]) -> str:
    values: List[str] = []
    for item in work.get("keywords") or []:
        if isinstance(item, dict) and item.get("display_name"):
            values.append(str(item["display_name"]).strip())
    if not values:
        for item in (work.get("topics") or [])[:5]:
            if isinstance(item, dict) and item.get("display_name"):
                values.append(str(item["display_name"]).strip())
    seen: Set[str] = set()
    cleaned: List[str] = []
    for v in values:
        n = normalize_text(v)
        if n and n not in seen:
            seen.add(n)
            cleaned.append(v)
    return "; ".join(cleaned)
def openalex_short_id(value: Any) -> str:
    match = re.search(r"\bW\d+\b", str(value or ""), re.I)
    return match.group(0).upper() if match else ""
def keyword_provenance(work: Dict[str, Any]) -> str:
    """Coherente con extract_keywords: keywords y, si no hay, topics."""
    if not extract_keywords(work):
        return ""
    has_keywords = any(isinstance(k, dict) and k.get("display_name") for k in work.get("keywords") or [])
    return PROV_OPENALEX_KEYWORDS if has_keywords else PROV_OPENALEX_TOPICS
def keywords_come_from(row_keywords: Any, source_keywords: Any) -> bool:
    """¿Todas las palabras clave del registro están entre las de la fuente?"""
    own = {normalize_text(k) for k in str(row_keywords or "").split(";")} - {""}
    theirs = {normalize_text(k) for k in str(source_keywords or "").split(";")} - {""}
    return bool(own) and own <= theirs
def extract_biblio(work: Dict[str, Any]) -> Dict[str, str]:
    biblio = as_dict(work.get("biblio"))
    first, last = (str(biblio.get(k) or "").strip() for k in ("first_page", "last_page"))
    return {
        "volume": str(biblio.get("volume") or "").strip(),
        "issue":  str(biblio.get("issue") or "").strip(),
        "pages":  f"{first}-{last}" if first and last and first != last else first or last,
    }
def extract_license(work: Dict[str, Any]) -> str:
    """Licencia declarada por OpenAlex («cc-by», «cc-by-nc-nd»…).

    Vacío no significa «libre»: significa que OpenAlex no la conoce. `is_oa` solo
    dice que se puede leer gratis.
    """
    places = (as_dict(work.get(key)) for key in ("best_oa_location", "primary_location"))
    return next((value for value in (str(p.get("license") or "").strip().lower() for p in places) if value), "")
def fill_license(target: Dict[str, Any], incoming: Dict[str, Any]) -> bool:
    if str(target.get("license") or "").strip() or not incoming.get("license"):
        return False
    target["license"] = incoming["license"]
    return True
def fill_biblio(target: Dict[str, Any], incoming: Dict[str, Any]) -> bool:
    """Completa volumen, número y páginas en bloque: no mezcla ediciones distintas."""
    keys = ("volume", "issue", "pages")
    if any(str(target.get(k) or "").strip() for k in keys) or not any(incoming.get(k) for k in keys):
        return False
    target.update({k: incoming.get(k) or "" for k in keys})
    return True
def extract_references(work: Dict[str, Any]) -> List[str]:
    ids = (openalex_short_id(ref) for ref in work.get("referenced_works") or [])
    return list(dict.fromkeys(i for i in ids if i))
def load_references() -> Dict[str, Dict[str, str]]:
    """record_id → fila. Una fila sin referencias significa «consultado: no tiene»."""
    if not OPENALEX_REFERENCES.exists():
        return {}
    with gzip.open(OPENALEX_REFERENCES, "rt", encoding="utf-8", newline="") as f:
        return {row["record_id"]: row for row in csv.DictReader(f)}
def save_gzip_csv(path: Path, fields: List[str], rows: List[Dict[str, Any]]) -> None:
    """CSV comprimido, ordenado y sin fecha interna: si no hay cambios, git no ve diferencias."""
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda r: r["record_id"]))
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(gzip.compress(buffer.getvalue().encode("utf-8"), mtime=0))
    temporary.replace(path)
def save_references(rows: Dict[str, Dict[str, str]]) -> None:
    save_gzip_csv(OPENALEX_REFERENCES, REFERENCE_FIELDS, list(rows.values()))
def reference_row(record_id: str, work_id: Any, references: List[str]) -> Dict[str, str]:
    return {"record_id": record_id, "openalex_id": openalex_short_id(work_id),
            "referenced_works": ";".join(references)}
def openalex_get(params: Dict[str, Any], select: str = OPENALEX_SELECT) -> Dict[str, Any]:
    """Consulta /works. Si OpenAlex rechaza `select` (campo retirado), pide todo."""
    params = dict(params)
    api_key = os.getenv("OPENALEX_API_KEY", "").strip()
    if api_key:
        params["api_key"] = api_key
    url = "https://api.openalex.org/works"
    try:
        resp = http_get(url, {**params, "select": select})
    except SourceError as exc:
        if exc.status not in (400, 403):
            raise
        print(f"  OpenAlex rechazó la consulta con select ({exc}); se reintenta con todos los campos")
        resp = http_get(url, params)
    try:
        data = resp.json()
    except ValueError:
        raise SourceError("respuesta JSON inválida") from None
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise SourceError("respuesta sin resultados")
    return data
def query_openalex(search_term: str, from_date: str, run: Optional[SourceRun] = None,
                   recent: bool = False, until: Optional[str] = None) -> List[Dict[str, Any]]:
    """Recorre los resultados con cursor o paginación básica.

    recent=False: las más relevantes desde `from_date` (hasta MAX_PAGES_PER_TERM).
    recent=True: todas las publicadas desde `from_date`, buscando el término en
    título y resumen, que es lo que después evalúa el filtro de pertinencia.
    Lanza SourceError con las obras ya descargadas en `exc.partial`.
    """
    works: List[Dict[str, Any]] = []
    if recent:
        params = {"filter": f'title_and_abstract.search:"{search_term}",from_publication_date:{from_date}',
                  "sort": "publication_date:desc"}
        if until:
            params["filter"] += f",to_publication_date:{until}"
        max_pages: Optional[int] = OPENALEX_WINDOW_PAGES
    else:
        params = {"search": f'"{search_term}"', "filter": f"from_publication_date:{from_date}"}
        max_pages = MAX_PAGES_PER_TERM
    cursor = "*"
    pages = 0
    total: Optional[int] = None
    capped = False
    basic = False
    try:
        while True:
            # OpenAlex admite cursor=* sin clave, pero puede devolver 401 al
            # seguir next_cursor. La paginación básica admite 10.000 obras.
            if basic and (pages + 1) * 200 > 10000:
                capped = True
                break
            paging = {"page": pages + 1} if basic else {"cursor": cursor}
            try:
                data = openalex_get({**params, "per-page": 200, **paging})
            except SourceError as exc:
                if exc.status != 401 or basic or not pages:
                    raise
                basic = True
                warning = (f"«{search_term}»: HTTP 401 al seguir el cursor. "
                           f"Se continúa por página {pages + 1}. Revisar OPENALEX_API_KEY.")
                print(warning)
                if run is not None:
                    run.avisos.append(warning)
                continue
            batch = data["results"]
            meta = as_dict(data.get("meta"))
            if total is None and isinstance(meta.get("count"), int):
                total = meta["count"]
            works.extend(batch)
            pages += 1
            cursor = meta.get("next_cursor")
            if (not basic and not cursor) or not batch or (total is not None and len(works) >= total):
                break
            if basic and total is None and len(batch) < 200:
                break
            if max_pages is not None and pages >= max_pages:
                capped = True
                break
            time.sleep(1)
        # El índice cambia mientras se recorre: se tolera una diferencia mínima.
        if not capped and total and len(works) < total * 0.98:
            raise SourceError(f"paginación cortada: {len(works)} de {total}")
    except SourceError as exc:
        exc.partial = works
        raise
    finally:
        if run is not None:
            run.consultados += len(works)
            run.terminos.setdefault(search_term, {})["novedades" if recent else "relevancia"] = {
                "disponibles": total, "descargados": len(works)}
            if recent and capped:
                run.truncada = True
    return works
def extract_record_info(work: Dict[str, Any], search_term: str) -> Dict[str, Any]:
    ids         = as_dict(work.get("ids"))
    openalex_id = str(work.get("id", "")).strip()
    doi         = normalize_doi(ids.get("doi") or work.get("doi"))
    primary     = as_dict(work.get("primary_location"))
    source      = as_dict(primary.get("source"))
    host_venue  = as_dict(work.get("host_venue"))
    origin      = source.get("display_name") or host_venue.get("display_name") or ""
    doc_type    = primary.get("type") or work.get("type") or ""
    title       = (work.get("title") or work.get("display_name") or "").strip()
    oa_info     = as_dict(work.get("open_access"))
    is_oa       = bool(oa_info.get("is_oa", False))
    pdf_url     = primary.get("pdf_url") or oa_info.get("oa_url") or ""
    url         = (primary.get("landing_page_url") or primary.get("pdf_url")
                   or (f"https://doi.org/{doi}" if doi else "") or openalex_id)
    record_id   = doi or openalex_id
    return {
        "record_id":        record_id,
        "first_seen_date":  date.today().isoformat(),
        "search_term":      search_term,
        "source":           "OpenAlex",
        "origin":           origin,
        "document_type":    doc_type,
        "authors":          extract_authors(work),
        "title":            title,
        "abstract":         reconstruct_abstract(work.get("abstract_inverted_index")),
        "keywords":         extract_keywords(work),
        "publication_year": work.get("publication_year") or "",
        "publication_date": work.get("publication_date") or "",
        "doi":              doi,
        "url":              url,
        "openalex_id":      openalex_id,
        "is_oa":            is_oa,
        "pdf_url":          pdf_url,
        "keyword_provenance": keyword_provenance(work),
        **extract_biblio(work),
        "license":          extract_license(work),
        # Fuera del esquema del maestro: va a openalex_references.csv.gz.
        "_referenced_works": extract_references(work),
    }
# ── OAI-PMH (CONICET / SEDICI / RIAA) ────────────────────────────────────────
def _dc_texts(metadata: ET.Element, field: str) -> List[str]:
    els = metadata.findall(f"dc:{field}", OAI_NS)
    return [el.text.strip() for el in els if el.text and el.text.strip()]
def query_oai_pmh(
    base_url:  str,
    from_date: str,
    search_terms: List[str],
    source_name:  str,
    max_pages:    int = 50,
    run: Optional[SourceRun] = None,
    token: Optional[str] = None,
    alternate_url: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Consulta un repositorio OAI-PMH, descarga registros desde `from_date`
    y filtra localmente por `search_terms` en título, subjects y descripción.
    `token` reanuda una cosecha cortada; `run.token` deja el punto de reanudación.
    """
    run = run if run is not None else SourceRun()
    terms_norm = [normalize_text(strip_accents(t)) for t in search_terms]
    records: List[Dict[str, Any]] = []
    page = 0
    print(f"  Consultando {source_name}...")
    while True:
        params = (
            {"verb": "ListRecords", "resumptionToken": token}
            if token
            else {"verb": "ListRecords", "metadataPrefix": "oai_dc", "from": from_date}
        )
        try:
            resp = http_get(base_url, params, timeout=60)
            root = ET.fromstring(resp.content)
            if root.tag != "{" + OAI_NS["oai"] + "}OAI-PMH" or (
                root.find("oai:error", OAI_NS) is None and
                root.find("oai:ListRecords/oai:record", OAI_NS) is None
            ):
                raise SourceError("respuesta ajena a ListRecords")
        except (SourceError, ET.ParseError) as exc:
            detail = str(exc) if isinstance(exc, SourceError) else "XML inválido"
            if page == 0 and alternate_url and getattr(exc, "status", 0) not in (401, 403, 429):
                print(f"    {source_name}: {detail}; se prueba la ruta alternativa de OAI")
                base_url, alternate_url = alternate_url, None
                continue
            run.error(f"OAI-PMH página {page}: {detail}")
            run.token = token or ""
            break
        # Verificar error OAI
        error_el = root.find(".//oai:error", OAI_NS)
        if error_el is not None:
            code = error_el.get("code")
            if code == "badResumptionToken" and token and page == 0:
                run.avisos.append("el punto de reanudación venció; la cosecha vuelve a empezar")
                token = None
                run.desde = from_date
                continue
            if code != "noRecordsMatch":  # sin novedades no es un error
                run.error(f"OAI-PMH: {code} – {error_el.text}")
            break
        for record_el in root.findall(".//oai:record", OAI_NS):
            run.consultados += 1
            header = record_el.find("oai:header", OAI_NS)
            if header is not None and header.get("status") == "deleted":
                continue
            metadata = record_el.find(".//oai_dc:dc", OAI_NS)
            if metadata is None:
                continue
            titles       = _dc_texts(metadata, "title")
            if not titles:
                continue
            title = titles[0]
            subjects     = _dc_texts(metadata, "subject")
            descriptions = _dc_texts(metadata, "description")
            dates        = _dc_texts(metadata, "date")
            identifiers  = _dc_texts(metadata, "identifier")
            creators     = _dc_texts(metadata, "creator")
            sources      = _dc_texts(metadata, "source")
            types        = _dc_texts(metadata, "type")
            # Filtro por términos de búsqueda
            searchable = normalize_text(
                strip_accents(" ".join(titles + subjects + descriptions))
            )
            if not any(term in searchable for term in terms_norm):
                continue
            # DSpace publica en dc:date la carga y la publicación: vale la más antigua.
            dated = sorted((m.group(1), d) for d in dates
                           for m in [re.search(r"\b((?:19|20)\d{2})", d)] if m)
            year, pub_date = dated[0] if dated else ("", dates[0] if dates else "")
            if year and int(year) < 2020:
                continue
            # DOI y URL
            doi = ""
            url = ""
            for ident in identifiers:
                ident_lower = ident.lower()
                if "doi.org" in ident_lower or re.match(r"^10\.\d{4,}/", ident):
                    doi = normalize_doi(ident)
                elif ident.startswith("http") and not url:
                    url = ident
            if not url and doi:
                url = f"https://doi.org/{doi}"
            # OAI identifier como fallback de record_id
            id_el     = record_el.find(".//oai:identifier", OAI_NS)
            oai_id    = (id_el.text or "").strip() if id_el is not None else ""
            record_id = doi or oai_id
            if not record_id:
                continue
            records.append({
                "record_id":        record_id,
                "first_seen_date":  date.today().isoformat(),
                "search_term":      source_name,
                "source":           source_name,
                "origin":           sources[0] if sources else source_name,
                "document_type":    types[0] if types else "",
                "authors":          "; ".join(creators),
                "title":            title,
                "abstract":         descriptions[0] if descriptions else "",
                "keywords":         "; ".join(subjects[:10]),
                "keyword_provenance": repository_provenance(source_name) if subjects else "",
                "publication_year": year,
                "publication_date": pub_date,
                "doi":              doi,
                "url":              url,
                "openalex_id":      "",
                "is_oa":            True,
                "pdf_url":          "",
            })
        # Paginación OAI
        token_el = root.find(".//oai:resumptionToken", OAI_NS)
        if token_el is not None and token_el.text and token_el.text.strip():
            token  = token_el.text.strip()
            page  += 1
            print(f"    {source_name} pág {page} — {len(records)} registros relevantes...")
            time.sleep(2)
            if page >= max_pages:
                print(f"    {source_name}: límite de páginas alcanzado ({max_pages}); sigue en la próxima corrida")
                run.truncada = True
                run.token = token
                break
        else:
            break
    print(f"  {source_name}: {len(records)} registros con términos de búsqueda")
    return records
def _xml_local_name(tag: str) -> str:
    return tag.split("}")[-1].lower() if "}" in tag else tag.lower()

def _collect_entry_texts(entry: ET.Element, local_names: Set[str]) -> List[str]:
    wanted = {name.lower() for name in local_names}
    values: List[str] = []
    for el in entry.iter():
        if _xml_local_name(el.tag) in wanted:
            text = (el.text or "").strip()
            if text:
                values.append(text)
    return values

def strip_conicet_header(abstract: str, title: str) -> str:
    """El resumen del buscador de CONICET llega como «títulos\nautores\nresumen»."""
    lines = (abstract or "").split("\n")
    if len(lines) >= 3 and title and lines[0].strip().lower()[:25] == title.strip().lower()[:25]:
        return "\n".join(lines[2:]).strip()
    return abstract

def _extract_dspace_record_from_entry(
    entry: ET.Element,
    search_term: str,
    from_year: Optional[int],
    source_name: str = "CONICET Digital",
    host_marker: str = "ri.conicet",
    id_prefix: str = "conicet",
) -> Optional[Dict[str, Any]]:
    title = ""
    title_el = next((el for el in entry if _xml_local_name(el.tag) == "title" and (el.text or "").strip()), None)
    if title_el is not None:
        title = (title_el.text or "").strip()
    if not title:
        return None

    authors_list = _collect_entry_texts(entry, {"creator", "name"})
    subjects_list = _collect_entry_texts(entry, {"subject"})[:10]
    abstract_list = _collect_entry_texts(entry, {"summary", "description", "abstract"})
    types_list = _collect_entry_texts(entry, {"type"})
    source_list = _collect_entry_texts(entry, {"source", "relation", "publisher", "bibliographiccitation"})
    dates_raw = _collect_entry_texts(entry, {"issued", "date", "published", "updated"})

    year = ""
    for d in dates_raw:
        m_yr = re.search(r"\b(19\d{2}|20\d{2})\b", str(d))
        if m_yr:
            year = m_yr.group(1)
            break
    if from_year is not None and year and int(year) < from_year:
        return None

    type_lower = " ".join(str(t).lower() for t in types_list)
    if type_lower:
        accepted_types = {
            "article", "journal article", "artículo", "articulo",
            "thesis", "doctoral thesis", "master thesis", "tesis doctoral", "tesis de maestría", "tesis",
            "book chapter", "book section", "book part", "capítulo", "capitulo", "chapter",
            "conference paper", "conference object", "ponencia", "paper",
            "book", "libro", "review", "reseña", "report", "working paper",
        }
        if not any(t in type_lower for t in accepted_types):
            return None

    doi = ""
    url = ""
    pdf_url = ""
    identifiers = _collect_entry_texts(entry, {"identifier", "id"})
    for ident in identifiers:
        ident_str = str(ident).strip()
        ident_lower = ident_str.lower()
        if not doi and ("doi.org" in ident_lower or re.match(r"^10\.\d{4,}/", ident_str)):
            doi = normalize_doi(ident_str)
        if not url and ident_str.startswith("http") and (host_marker in ident_lower or "hdl.handle.net" in ident_lower):
            url = ident_str
    for link in entry.findall("{http://www.w3.org/2005/Atom}link"):
        href = (link.get("href") or "").strip()
        ltype = (link.get("type") or "").lower()
        if href and not url and (host_marker in href.lower() or "hdl.handle.net" in href.lower()):
            url = href
        if href and "pdf" in ltype and not pdf_url:
            pdf_url = href
    if not url:
        for ident in identifiers:
            ident_str = str(ident).strip()
            if ident_str.startswith("http"):
                url = ident_str
                break
    if not url:
        return None

    handle_match = re.search(r"/(?:handle|10915|20\.500\.\d+)/([^/?#]+(?:/[^/?#]+)?)", url)
    handle = handle_match.group(1) if handle_match else ""
    record_id = doi or (f"{id_prefix}:{handle}" if handle else f"{id_prefix}:{normalize_text(title)}::{year}")
    return {
        "record_id":        record_id,
        "first_seen_date":  date.today().isoformat(),
        "search_term":      search_term,
        "source":           source_name,
        "origin":           source_list[0] if source_list else source_name,
        "document_type":    types_list[0] if types_list else "",
        "authors":          "; ".join(str(a) for a in authors_list),
        "title":            title,
        "abstract":         strip_conicet_header(abstract_list[0] if abstract_list else "", title),
        "keywords":         "; ".join(str(s) for s in subjects_list),
        "keyword_provenance": repository_provenance(source_name) if subjects_list else "",
        "publication_year": year,
        "publication_date": dates_raw[0] if dates_raw else "",
        "doi":              doi,
        "url":              url,
        "openalex_id":      "",
        "is_oa":            True,
        "pdf_url":          pdf_url,
    }

def _extract_conicet_record_from_entry(entry: ET.Element, search_term: str, from_year: Optional[int]) -> Optional[Dict[str, Any]]:
    return _extract_dspace_record_from_entry(entry, search_term, from_year, "CONICET Digital", "ri.conicet", "conicet")

def query_dspace_opensearch(
    opensearch_url: str,
    search_terms: List[str],
    source_name: str,
    host_marker: str,
    id_prefix: str,
    from_year: Optional[int] = None,
    run: Optional[SourceRun] = None,
) -> List[Dict[str, Any]]:
    run = run if run is not None else SourceRun()
    all_records: List[Dict[str, Any]] = []
    seen_urls: Set[str] = set()
    abandoned = False
    print(f"  Consultando {source_name} (OpenSearch/Atom)...")
    for term in search_terms:
        start = 0
        rpp = 100
        term_count = 0
        total_results: Optional[int] = None
        while True:
            try:
                resp = http_get(opensearch_url, {"format": "atom", "query": f'"{term}"', "rpp": rpp, "start": start})
                root = ET.fromstring(resp.content)
                if root.tag != "{http://www.w3.org/2005/Atom}feed":
                    raise SourceError("respuesta ajena a Atom")
            except (SourceError, ET.ParseError) as e:
                abandoned = run.term_failed(term, e)
                break
            run.term_ok()
            entries = root.findall("{http://www.w3.org/2005/Atom}entry")
            if total_results is None:
                total_el = root.find("{http://a9.com/-/spec/opensearch/1.1/}totalResults")
                if total_el is not None and (total_el.text or "").strip().isdigit():
                    total_results = int((total_el.text or "0").strip())
            if not entries:
                if total_results and start < total_results:
                    run.error(f"«{term}»: paginación cortada en {start} de {total_results}")
                break
            run.consultados += len(entries)
            for entry in entries:
                rec = _extract_dspace_record_from_entry(entry, term, from_year, source_name, host_marker, id_prefix)
                if not rec:
                    continue
                key = rec.get("url", "") or rec.get("record_id", "")
                if key in seen_urls:
                    continue
                seen_urls.add(key)
                all_records.append(rec)
                term_count += 1
            # El servidor puede entregar menos de los pedidos por página: manda el total.
            start += len(entries)
            if start >= total_results if total_results is not None else len(entries) < rpp:
                break
            time.sleep(1)
        run.terminos[term] = {"disponibles": total_results, "descargados": start}
        print(f"    {source_name} OpenSearch '{term}': {term_count} registros")
        if abandoned:
            break
    print(f"  {source_name} OpenSearch total: {len(all_records)} registros")
    return all_records

def query_conicet_opensearch(from_year: Optional[int] = None, run: Optional[SourceRun] = None) -> List[Dict[str, Any]]:
    return query_dspace_opensearch(
        CONICET_OPENSEARCH_URL,
        CONICET_SEARCH_TERMS,
        "CONICET Digital",
        "ri.conicet",
        "conicet",
        from_year=from_year,
        run=run,
    )

def query_conicet_rest(from_year: Optional[int] = None, run: Optional[SourceRun] = None) -> List[Dict[str, Any]]:
    """Búsqueda pública paginada de DSpace Discovery."""
    run = run if run is not None else SourceRun()
    all_records: List[Dict[str, Any]] = []
    seen_handles: Set[str] = set()
    abandoned = False
    print("  Consultando CONICET Digital (REST API)...")
    for term in CONICET_SEARCH_TERMS:
        offset = 0
        limit  = 100
        term_count = 0
        while True:
            try:
                resp = http_get(
                    CONICET_REST_URL,
                    params={"query": f'"{term}"', "size": limit, "page": offset // limit},
                    timeout=45,
                )
                result = resp.json()["_embedded"]["searchResult"]
                page = result["page"]
                if page["number"] != offset // limit:
                    raise SourceError("página inesperada de Discovery")
                items = [hit["_embedded"]["indexableObject"]
                         for hit in result["_embedded"]["objects"]]
                if not items and page["totalElements"]:
                    raise SourceError("página vacía de Discovery")
            except (SourceError, ValueError, TypeError, KeyError) as e:
                abandoned = run.term_failed(term, e)
                break
            run.term_ok()
            if not items:
                break
            run.consultados += len(items)
            for item in items:
                handle = str(item.get("handle", "") or "").strip()
                if not handle or handle in seen_handles:
                    continue
                meta: Dict[str, List[str]] = {}
                for key, values in as_dict(item.get("metadata")).items():
                    meta[key] = [v["value"].strip() for v in values if v.get("value")]
                title = (meta.get("dc.title", [""]) or [""])[0].strip()
                if not title:
                    continue
                dates_raw = meta.get("dc.date.issued", []) or meta.get("dc.date", []) or []
                year = ""
                for d in dates_raw:
                    m_yr = re.search(r"\b(19\d{2}|20\d{2})\b", str(d))
                    if m_yr:
                        year = m_yr.group(1)
                        break
                if from_year is not None and year and int(year) < from_year:
                    continue
                doi = ""
                identifiers = meta.get("dc.identifier.uri", []) + meta.get("dc.identifier", []) + meta.get("dc.identifier.doi", [])
                url = f"https://ri.conicet.gov.ar/handle/{handle}"
                for ident in identifiers:
                    ident_lower = str(ident).lower()
                    if "doi.org" in ident_lower or re.match(r"^10\.\d{4,}/", str(ident)):
                        doi = normalize_doi(str(ident))
                    elif str(ident).startswith("http") and "ri.conicet" in str(ident).lower():
                        url = str(ident)
                record_id = doi or f"conicet:{handle}"
                seen_handles.add(handle)
                authors_list = meta.get("dc.contributor.author", []) or meta.get("dc.creator", []) or []
                subjects_list = (meta.get("dc.subject", []) or [])[:10]
                abstract_list = meta.get("dc.description.abstract", []) or meta.get("dc.description", []) or []
                types_list    = meta.get("dc.type", []) or []
                source_list   = meta.get("dc.journal.title", []) or meta.get("dc.relation.journal", []) or meta.get("dc.publisher", []) or []
                all_records.append({
                    "record_id":        record_id,
                    "first_seen_date":  date.today().isoformat(),
                    "search_term":      term,
                    "source":           "CONICET Digital",
                    "origin":           source_list[0] if source_list else "CONICET Digital",
                    "document_type":    types_list[0] if types_list else "",
                    "authors":          "; ".join(str(a) for a in authors_list),
                    "title":            title,
                    "abstract":         abstract_list[0] if abstract_list else "",
                    "keywords":         "; ".join(str(s) for s in subjects_list),
                    "keyword_provenance": repository_provenance("CONICET Digital") if subjects_list else "",
                    "publication_year": year,
                    "publication_date": dates_raw[0] if dates_raw else "",
                    "doi":              doi,
                    "url":              url,
                    "openalex_id":      "",
                    "is_oa":            True,
                    "pdf_url":          "",
                })
                term_count += 1
            if page["number"] + 1 >= page["totalPages"]:
                break
            offset += limit
            time.sleep(1)
        print(f"    CONICET REST '{term}': {term_count} registros")
        if abandoned:
            break
    print(f"  CONICET Digital REST total: {len(all_records)} registros")
    return all_records

# ── Recolección principal ─────────────────────────────────────────────────────
def write_run_report(runs: Dict[str, SourceRun], previous: Dict[str, Dict[str, Any]],
                     started: datetime, total: int) -> None:
    """Informe por fuente. También es la memoria de la próxima corrida: la fecha de
    última corrida exitosa solo avanza si la fuente se recorrió completa."""
    stamp = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    sources: Dict[str, Any] = {k: v for k, v in previous.items() if k not in runs
                               and k not in ("SEDICI-UNLP (OpenSearch)", "RIAA-UNSAM (OpenSearch)")
                               and not k.endswith(" novedades (OAI-PMH)")}
    for name, run in runs.items():
        state = previous.get(name, {})
        pending = as_dict(state.get("pendiente"))
        # Una cosecha OAI en varias corridas cubre hasta el día en que empezó.
        resumed = bool(pending.get("token")) and not any("venció" in a for a in run.avisos)
        harvest_start = pending.get("iniciada", stamp) if resumed else stamp
        entry: Dict[str, Any] = {
            "consultados": run.consultados, "nuevos": run.nuevos, "reingresados": run.reingresados,
            "ya_en_maestro": run.ya_en_maestro, "omitidos": run.omitidos,
            "completa": run.completa, "truncada": run.truncada,
            "errores": run.errores, "avisos": run.avisos,
            "desde": run.desde,
            "ultima_corrida_exitosa": harvest_start if run.completa else state.get("ultima_corrida_exitosa", ""),
        }
        if run.token:
            entry["pendiente"] = {"token": run.token, "iniciada": harvest_start, "desde": run.desde}
        if run.terminos:
            entry["terminos"] = run.terminos
        sources[name] = entry
        if not run.completa:
            print(f"::warning title=Fuente incompleta::{name}: " + ("; ".join(run.errores[:3]) or "quedaron páginas pendientes"))
    RUN_REPORT_JSON.write_text(json.dumps({
        "generado": stamp,
        "fin": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "completa": all(run.completa for run in runs.values()),
        "nuevos": sum(run.nuevos for run in runs.values()),
        "total_antes_del_filtro": total,
        "fuentes": sources,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
def recover_openalex(ingest: Any, started: datetime) -> None:
    """Barrido excepcional, de lo más reciente hacia atrás. Cada término
    conserva su propio avance. El estado se publica junto con el maestro."""
    path = DATA_DIR / "recuperacion_2026.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "desde": START_DATE, "hasta": started.date().isoformat(), "terminos": {}}
    first = date.fromisoformat(state["desde"])
    deadline = time.monotonic() + 900
    # Si se agota el cupo, priorizar los términos con menos períodos cubiertos.
    def priority(term):
        item = state["terminos"].get(term, {})
        return (len(item.get("lotes", [])), item.get("intentos", 0))
    for term in sorted(SEARCH_TERMS, key=priority):
        if time.monotonic() >= deadline:
            break
        entry = state["terminos"].setdefault(term, {"hasta_pendiente": state["hasta"], "lotes": []})
        if not entry["hasta_pendiente"]:
            continue
        end = date.fromisoformat(entry["hasta_pendiente"])
        entry["intentos"] = entry.get("intentos", 0) + 1
        start = max(first, end - timedelta(days=entry.get("dias", 120) - 1))
        run = SourceRun()
        quota = False
        try:
            works = query_openalex(term, start.isoformat(), run, True, until=end.isoformat())
        except SourceError as exc:
            works = getattr(exc, "partial", [])
            run.error(str(exc))
            quota = exc.quota
        ingest(works, run, lambda w: extract_record_info(w, term))
        count = run.terminos.get(term, {}).get("novedades", {}).get("disponibles")
        unique = len({w["id"] for w in works if isinstance(w, dict) and w.get("id")})
        batch = {"desde": start.isoformat(), "hasta": end.isoformat(),
                 "disponibles": count, "unicos": unique, "omitidos": run.omitidos,
                 "nuevos_antes_del_filtro": run.nuevos, "errores": run.errores}
        if run.completa and not run.omitidos and count == unique:
            entry["lotes"].append(batch)
            entry.pop("incompleto", None)
            entry["hasta_pendiente"] = (start - timedelta(days=1)).isoformat() if start > first else None
            entry["dias"] = 120
        else:
            entry["incompleto"] = batch
            if not quota and start < end and (run.truncada or works):
                entry["dias"] = max(1, ((end - start).days + 1) // 2)
            print(f"::warning::Recuperación parcial de {term} entre {start} y {end}")
        if quota:
            break
    state["completa"] = all(t in state["terminos"] and not state["terminos"][t]["hasta_pendiente"]
                            for t in SEARCH_TERMS)
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def collect_new_records() -> Tuple[List[Dict[str, Any]], int]:
    ensure_storage()
    seen_ids = load_seen_ids()
    seen_before = frozenset(seen_ids)
    existing_rows = read_all_records()
    if not existing_rows and seen_before:
        # Seguir trataría todo como nuevo y duplicaría o pisaría el corpus.
        raise RuntimeError("El maestro está vacío o ilegible pero hay registros vistos: se aborta sin escribir.")
    existing_row_ids = {id(row) for row in existing_rows}
    previous_state = load_run_state()
    runs: Dict[str, SourceRun] = {}
    started = datetime.now(timezone.utc)
    try:
        references: Optional[Dict[str, Dict[str, str]]] = load_references()
    except Exception as exc:
        print(f"No se pudo leer {OPENALEX_REFERENCES.name} ({type(exc).__name__}); no se modifica en esta corrida.")
        references = None
    new_records: List[Dict[str, Any]] = []
    dirty_existing = False

    existing_by_id: Dict[str, Dict[str, Any]] = {}
    by_openalex: Dict[str, Dict[str, Any]] = {}
    existing_by_url: Dict[str, List[Dict[str, Any]]] = {}
    existing_by_sig: Dict[str, Dict[str, Any]] = {}
    existing_fuzzy: Dict[str, List[Dict[str, Any]]] = {}
    for row in existing_rows:
        rid = str(row.get("record_id", "") or "").strip()
        sig = build_signature(row.get("title", ""), row.get("publication_year", ""))
        year = str(row.get("publication_year", "") or "").strip()
        if rid:
            existing_by_id[rid] = row
        if openalex_short_id(row.get("openalex_id")):
            by_openalex[openalex_short_id(row.get("openalex_id"))] = row
        if sig:
            existing_by_sig[sig] = row
        existing_fuzzy.setdefault(year, []).append(row)
        url = canonical_url(row.get("url"))
        if url:
            existing_by_url.setdefault(url, []).append(row)

    session_by_id: Dict[str, Dict[str, Any]] = {}
    session_by_url: Dict[str, List[Dict[str, Any]]] = {}
    session_by_sig: Dict[str, Dict[str, Any]] = {}
    session_fuzzy: Dict[str, List[Dict[str, Any]]] = {}

    def _merge_provenance(target: Dict[str, Any], incoming: Dict[str, Any]) -> None:
        target["source"] = merge_pipe_values(target.get("source", ""), incoming.get("source", ""))
        target["origin"] = merge_pipe_values(target.get("origin", ""), incoming.get("origin", ""))
        target["search_term"] = merge_pipe_values(target.get("search_term", ""), incoming.get("search_term", ""))
        if not str(target.get("url", "") or "").strip() and str(incoming.get("url", "") or "").strip():
            target["url"] = incoming.get("url", "")
        if not normalize_doi(target.get("doi", "")) and normalize_doi(incoming.get("doi", "")):
            target["doi"] = normalize_doi(incoming.get("doi", ""))
        if not str(target.get("pdf_url", "") or "").strip() and str(incoming.get("pdf_url", "") or "").strip():
            target["pdf_url"] = incoming.get("pdf_url", "")
        if not str(target.get("abstract", "") or "").strip() and str(incoming.get("abstract", "") or "").strip():
            target["abstract"] = incoming.get("abstract", "")
        if not str(target.get("keywords", "") or "").strip() and str(incoming.get("keywords", "") or "").strip():
            target["keywords"] = incoming.get("keywords", "")
            target["keyword_provenance"] = incoming.get("keyword_provenance", "")
        if not str(target.get("document_type", "") or "").strip() and str(incoming.get("document_type", "") or "").strip():
            target["document_type"] = incoming.get("document_type", "")
        if str(target.get("is_oa", "") or "").strip().lower() not in {"true", "1", "yes", "sí", "si"}:
            target["is_oa"] = incoming.get("is_oa", target.get("is_oa", ""))
        work_id = openalex_short_id(incoming.get("openalex_id"))
        if work_id and not openalex_short_id(target.get("openalex_id")):
            target["openalex_id"] = incoming["openalex_id"]
        if work_id and work_id == openalex_short_id(target.get("openalex_id")):
            # Misma obra de OpenAlex: completa lo que el maestro no guardaba.
            fill_biblio(target, incoming)
            fill_license(target, incoming)
            if not str(target.get("keyword_provenance") or "").strip() and keywords_come_from(
                    target.get("keywords"), incoming.get("keywords")):
                target["keyword_provenance"] = incoming.get("keyword_provenance", "")
            _store_references(target, incoming)

    def _store_references(target: Dict[str, Any], incoming: Dict[str, Any]) -> None:
        found = incoming.get("_referenced_works")
        rid = str(target.get("record_id", "") or "").strip()
        if references is None or found is None or not rid:
            return
        if found or rid not in references:
            references[rid] = reference_row(rid, incoming.get("openalex_id"), found)

    def _register_new(record: Dict[str, Any]) -> None:
        rid = str(record.get("record_id", "") or "").strip()
        sig = build_signature(record.get("title", ""), record.get("publication_year", ""))
        year = str(record.get("publication_year", "") or "").strip()
        if rid:
            seen_ids.add(rid)
            session_by_id[rid] = record
        if sig:
            session_by_sig[sig] = record
        session_fuzzy.setdefault(year, []).append(record)
        url = canonical_url(record.get("url"))
        if url:
            session_by_url.setdefault(url, []).append(record)
        work_id = openalex_short_id(record.get("openalex_id"))
        if work_id:
            by_openalex.setdefault(work_id, record)
            _store_references(record, record)

    def _find_duplicate_target(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        rid = str(record.get("record_id", "") or "").strip()
        sig = build_signature(record.get("title", ""), record.get("publication_year", ""))
        if rid and rid in session_by_id:
            return session_by_id[rid]
        if rid and rid in existing_by_id:
            return existing_by_id[rid]
        work_id = openalex_short_id(record.get("openalex_id"))
        if work_id in by_openalex:
            return by_openalex[work_id]
        url = canonical_url(record.get("url"))
        for candidate in session_by_url.get(url, []) + existing_by_url.get(url, []):
            if same_publication_url(record, candidate):
                return candidate
        for candidate in (session_by_sig.get(sig), existing_by_sig.get(sig)):
            if candidate is not None and not conflicting_dois(record, candidate) and authors_compatible(record.get("authors"), candidate.get("authors")):
                return candidate
        target = find_fuzzy_duplicate_target(record, session_fuzzy)
        if target is not None:
            return target
        return find_fuzzy_duplicate_target(record, existing_fuzzy)

    def _ingest(record: Dict[str, Any], run: SourceRun) -> None:
        nonlocal dirty_existing
        rid = str(record.get("record_id", "") or "").strip()
        if not rid:
            run.omitidos += 1
            return
        duplicate = _find_duplicate_target(record)
        if duplicate is not None:
            before = dict(duplicate)
            _merge_provenance(duplicate, record)
            if id(duplicate) in existing_row_ids:
                run.ya_en_maestro += 1
                if before != duplicate:
                    dirty_existing = True
            seen_ids.add(rid)
            return
        if rid in seen_before:
            run.reingresados += 1
        else:
            run.nuevos += 1
        new_records.append(record)
        _register_new(record)

    def _harvest(name: str, title: str, collect: Any) -> None:
        """Una fuente que falla no arrastra a las demás ni avanza su fecha."""
        print(f"\n=== {title} ===")
        run = runs[name] = SourceRun()
        try:
            collect(run, previous_state.get(name, {}))
        except Exception as exc:
            run.error(str(exc) if isinstance(exc, SourceError) else f"{type(exc).__name__} inesperado")
        if not run.consultados and not run.errores and not name.endswith("(OAI-PMH)"):
            run.error("la fuente respondió pero no devolvió ningún registro")

    def _ingest_all(records: List[Any], run: SourceRun, convert: Any = None) -> None:
        for item in records:
            try:
                _ingest(convert(item) if convert else item, run)
            except Exception as exc:  # un registro raro no frena la corrida
                run.omitidos += 1
                print(f"    Registro omitido: {type(exc).__name__}: {exc}")

    def _openalex(run: SourceRun, state: Dict[str, Any]) -> None:
        run.desde = os.getenv("OPENALEX_DESDE", "").strip() or window_start(
            state.get("ultima_corrida_exitosa"), OPENALEX_OVERLAP_DAYS, date.today())
        date.fromisoformat(run.desde)
        # Primero las novedades: si el cupo se agota, lo que falta es lo repetible.
        for recent, since in ((True, run.desde), (False, START_DATE)):
            print(f"{'Novedades' if recent else 'Más relevantes'} desde {since}")
            for term in SEARCH_TERMS:
                abandoned = False
                try:
                    works = query_openalex(term, since, run, recent)
                    run.term_ok()
                except SourceError as exc:
                    works = getattr(exc, "partial", [])
                    abandoned = run.term_failed(term, exc)
                print(f"  {term}: {len(works)} resultados")
                _ingest_all(works, run, lambda work, term=term: extract_record_info(work, term))
                if abandoned:
                    return

    def _conicet(run: SourceRun, state: Dict[str, Any]) -> None:
        records = query_conicet_opensearch(from_year=CONICET_START_YEAR, run=run)
        _ingest_all(records, run)
        if not records or not run.completa:
            rest = SourceRun()
            recovered = query_conicet_rest(CONICET_START_YEAR, rest)
            run.consultados += rest.consultados
            if recovered and rest.completa:
                run.avisos.extend(f"OpenSearch: {e}" for e in run.errores)
                run.errores.clear()
                run.truncada = False
            else:
                run.errores.extend(f"Discovery: {e}" for e in rest.errores)
            _ingest_all(recovered, run)

    def _repo_opensearch(src: Dict[str, Any]) -> Any:
        sedici = "sedici" in src["name"].lower()
        return lambda run, state: _ingest_all(query_dspace_opensearch(
            opensearch_url = src["opensearch_url"],
            search_terms   = OAI_SEARCH_TERMS,
            source_name    = src["name"],
            host_marker    = "sedici.unlp" if sedici else "unsam",
            id_prefix      = "sedici" if sedici else "riaa",
            from_year      = 2020,
            run            = run,
        ), run)

    def _repo_oai(src: Dict[str, Any]) -> Any:
        def collect(run: SourceRun, state: Dict[str, Any]) -> None:
            last = state.get("ultima_corrida_exitosa")
            since = window_start(last, OAI_OVERLAP_DAYS, date.today()) if last else src.get("start", START_DATE)
            pending = as_dict(state.get("pendiente"))
            run.desde = str(pending.get("desde") or since)
            _ingest_all(query_oai_pmh(
                base_url     = src["url"],
                from_date    = since,
                search_terms = OAI_SEARCH_TERMS,
                source_name  = src["name"],
                max_pages    = src["max_pages"],
                run          = run,
                token        = pending.get("token"),
                alternate_url = src.get("alternate_url"),
            ), run)
        return collect

    _harvest("OpenAlex", "OpenAlex", _openalex)
    _harvest("CONICET Digital", "CONICET Digital (OpenSearch / Discovery)", _conicet)
    for src in OAI_SOURCES:
        if src.get("opensearch_url"):
            _harvest(f"{src['name']} (OpenSearch)", f"{src['name']} (OpenSearch)", _repo_opensearch(src))
        _harvest(f"{src['name']} (OAI-PMH)", f"{src['name']} (OAI-PMH)", _repo_oai(src))

    # Las páginas históricas pueden demorar meses. No esperar para leer
    # altas recientes mientras quede una cosecha de fondo pendiente.
    for src in OAI_SOURCES:
        name = src["name"]
        key = f"{name} (OAI-PMH)"
        if src.get("recent_pages") and runs[key].truncada:
            recent = dict(src, start=window_start(None, OAI_OVERLAP_DAYS, date.today()),
                          max_pages=src["recent_pages"])
            _harvest(f"{name} novedades (OAI-PMH)", f"{name} novedades", _repo_oai(recent))

    if env_flag("RECUPERAR_2026"):
        recover_openalex(_ingest_all, started)

    if dirty_existing:
        write_all_records(existing_rows)
    append_master_records(new_records)
    save_seen_ids(seen_ids)
    if references is not None:
        current = {str(r.get("record_id") or "").strip() for r in existing_rows + new_records}
        save_references({k: v for k, v in references.items() if k in current})
    total = count_master_records()
    write_run_report(runs, previous_state, started, total)
    print(f"\nNuevos registros: {len(new_records)} | Total acumulado: {total}")
    return new_records, total

# ── Excel ─────────────────────────────────────────────────────────────────────
EXCEL_HEADERS = [
    "Título", "Año", "Fecha publicación", "Autores", "Revista/Fuente",
    "Fuente", "Tipo", "Término búsqueda", "DOI", "URL", "Acceso abierto",
    "PDF URL", "Abstract", "Palabras clave", "Fecha registro",
]
EXCEL_KEYS = [
    "title", "publication_year", "publication_date", "authors", "origin",
    "source", "document_type", "search_term", "doi", "url", "is_oa",
    "pdf_url", "abstract", "keywords", "first_seen_date",
]
def update_excel(new_record_ids: Set[str]) -> None:
    all_records = read_all_records()
    if not all_records:
        print("ADVERTENCIA: No se encontraron registros para generar el Excel.")
        return
    print(f"Generando Excel con {len(all_records)} registros...")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Publicaciones"
    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(bold=True, color="FFFFFF", size=10)
    for col, header in enumerate(EXCEL_HEADERS, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 28
    ws.freeze_panes = "A2"
    new_fill = PatternFill("solid", fgColor="FFF2CC")
    for row_idx, record in enumerate(all_records, 2):
        is_new = record.get("record_id", "") in new_record_ids
        for col_idx, key in enumerate(EXCEL_KEYS, 1):
            val = record.get(key, "") or ""
            if key == "is_oa":
                val = "Sí" if str(val).lower() in ("true", "1", "yes", "sí") else "No"
            if isinstance(val, str):  # openpyxl aborta ante caracteres de control
                val = ILLEGAL_CHARACTERS_RE.sub("", val)
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.alignment = Alignment(vertical="top", wrap_text=(key in ("title", "abstract", "keywords")))
            if is_new:
                cell.fill = new_fill
    col_widths = [55, 6, 14, 40, 30, 14, 12, 18, 38, 38, 12, 38, 60, 40, 14]
    for i, w in enumerate(col_widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    try:
        wb.save(EXCEL_FILE)
        print(f"Excel guardado: {len(all_records)} registros")
    except Exception as e:
        print(f"Error al guardar Excel: {e}")
# ── PDFs ──────────────────────────────────────────────────────────────────────
def env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "si", "sí"}


def parse_iso_date(value: Any) -> Optional[date]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def sanitize_filename_part(value: Any, max_len: int) -> str:
    text = strip_accents(str(value or ""))
    text = re.sub(r"[\\/:*?\"<>|]", " ", text)
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .-_")
    text = text[:max_len].strip(" .-_")
    return text or "sin dato"


def author_surname(author: str) -> str:
    author = re.sub(r"\s+", " ", str(author or "")).strip()
    if not author:
        return ""
    if "," in author:
        return author.split(",", 1)[0].strip()
    particles = {"da", "de", "del", "de la", "di", "dos", "do", "van", "von"}
    parts = author.split()
    if len(parts) >= 4 and parts[-2].casefold() in particles:
        return " ".join(parts[-2:])
    if len(parts) >= 3:
        return " ".join(parts[-2:])
    return parts[-1]


def author_label(authors: Any) -> str:
    author_list = [item.strip() for item in str(authors or "").split(";") if item.strip()]
    surnames = [author_surname(author) for author in author_list]
    surnames = [surname for surname in surnames if surname]
    if not surnames:
        return "Autor desconocido"
    if len(surnames) > 2:
        return f"{surnames[0]} et al"
    return " ".join(surnames[:2])


def build_pdf_filename(record: Dict[str, Any]) -> str:
    authors = sanitize_filename_part(author_label(record.get("authors", "")), 60)
    year = sanitize_filename_part(record.get("publication_year", "") or "s-f", 12)
    title = sanitize_filename_part(record.get("title", "") or record.get("record_id", ""), 90)
    # El sistema de archivos admite 255 bytes: en árabe, cirílico o tailandés cada letra ocupa dos o tres.
    stem = f"{authors} - {year} - {title}".encode("utf-8")[:226].decode("utf-8", "ignore").strip()
    return f"{stem}.pdf"


def should_upload_record(record: Dict[str, Any], after_date: Optional[date]) -> bool:
    if not after_date:
        return True
    first_seen = parse_iso_date(record.get("first_seen_date"))
    return bool(first_seen and first_seen > after_date)


def build_pdf_resolver(run_deadline: Optional[float] = None) -> PdfResolver:
    return PdfResolver(
        build_headers(),
        unpaywall_email=os.getenv("UNPAYWALL_EMAIL", ""),
        openalex_key=os.getenv("OPENALEX_API_KEY", ""),
        semantic_key=os.getenv("SEMANTIC_SCHOLAR_API_KEY", ""),
        core_key=os.getenv("CORE_API_KEY", ""),
        title_searches=int(env_number("PDF_TITLE_SEARCHES", 500)),
        host_delay=env_number("PDF_HOST_DELAY_SECONDS", 1.5),
        run_deadline=run_deadline,
    )


def download_pdf(record: Dict[str, Any], resolver: Optional[PdfResolver] = None) -> PdfResult:
    return (resolver or build_pdf_resolver()).resolve(record, PDFS_DIR / build_pdf_filename(record))


def records_missing_pdf(master: List[Dict[str, Any]], known: PdfsEnDrive, skip: Set[str]) -> List[Dict[str, Any]]:
    """Registros sin PDF en Drive que no están en la tanda ni en la cola.

    Primero los de acceso abierto, por pertinencia, y al final los cerrados con DOI, por si
    hay una copia abierta. Se alternan los sitios para no esperar siempre al mismo.
    """
    groups: Dict[int, Dict[str, List[Dict[str, Any]]]] = {0: {}, 1: {}}
    for record in master:
        is_open = bool(str(record.get("pdf_url") or "").strip()) or str(record.get("is_oa") or "").lower() == "true"
        if RetryQueue.key(record) in skip or not (is_open or record.get("doi")) or known.buscar(record):
            continue
        host = pdf_site(record)
        groups[0 if is_open else 1].setdefault(host, []).append(record)
    ordered: List[Dict[str, Any]] = []
    for hosts in groups.values():
        for items in hosts.values():
            items.sort(key=lambda r: -int(float(r.get("relevance_score") or 0)))
        for position in range(max(map(len, hosts.values()), default=0)):
            ordered += [items[position] for items in hosts.values() if position < len(items)]
    return ordered


def pdf_site(record: Dict[str, Any]) -> str:
    """Sitio que atenderá el pedido. Detrás de doi.org o hdl.handle.net, lo identifica el prefijo."""
    try:
        url = urlparse(str(record.get("pdf_url") or record.get("url") or ""))
    except ValueError:  # dirección malformada
        return ""
    host = url.netloc.lower()
    if host in {"doi.org", "dx.doi.org", "hdl.handle.net"}:
        return f"{url.path.strip('/').split('/')[0]}"
    return host or str(record.get("doi") or "").split("/")[0]


MAX_PAUSES = 3  # veces que una tanda espera por un mismo artículo o por un mismo sitio


def in_parallel(jobs: List[Any], work: Callable[[Any], Any], site: Callable[[Any], str], workers: int,
                stop: Callable[[], bool], max_pauses: int = MAX_PAUSES) -> Iterator[Tuple[Any, Any]]:
    """Atiende varios trabajos a la vez, nunca dos del mismo sitio, respetando el orden de prioridad.

    Entrega (trabajo, resultado) en el hilo principal. Los que no llegó a empezar salen con None.
    Si un resultado trae `retry_at`, el trabajo se repite a partir de ese momento. Con `site_paused`
    descansa toda la fila de su sitio; si lo que espera es otro servidor, la fila sigue sin él.
    Cada trabajo y cada sitio se esperan hasta `max_pauses` veces; después, o si se acaba el
    tiempo, vale el último resultado."""
    waiting: Dict[str, Deque[Tuple[int, Any]]] = {}
    for position, job in enumerate(jobs):
        waiting.setdefault(site(job), deque()).append((position, job))
    free = [(items[0][0], name) for name, items in waiting.items()]  # sitios sin pedidos en curso
    heapq.heapify(free)
    idle: Set[str] = set()  # sitios sin trabajos por ahora: solo les quedan retenidos, o ninguno
    paused: List[Tuple[float, str]] = []  # sitios en pausa, por hora de vuelta
    held: List[Tuple[float, int, str, Any]] = []  # trabajos que esperan a otro servidor
    pauses: Dict[Tuple[str, Any], int] = {}  # esperas ya hechas por cada trabajo y cada sitio
    partial: Dict[int, Any] = {}  # último resultado de los reprogramados
    running: Dict[Any, Tuple[str, int, Any]] = {}

    def release(name: str) -> None:
        if waiting[name]:
            idle.discard(name)
            heapq.heappush(free, (waiting[name][0][0], name))
        else:
            idle.add(name)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        while free or running or paused or held:
            now = time.monotonic()
            while held and held[0][0] <= now:
                _, position, name, job = heapq.heappop(held)
                waiting[name].appendleft((position, job))
                if name in idle:
                    release(name)
            while paused and paused[0][0] <= now:
                release(heapq.heappop(paused)[1])
            while free and len(running) < max(1, workers) and not stop():
                name = heapq.heappop(free)[1]
                position, job = waiting[name].popleft()
                running[pool.submit(work, job)] = (name, position, job)
            back = min([item[0][0] for item in (paused, held) if item], default=None)
            left = None if back is None else max(0.0, back - time.monotonic())
            if not running:
                if left is None or stop():
                    break
                time.sleep(min(left, 1))  # solo quedan esperas
                continue
            for future in wait(running, timeout=left, return_when=FIRST_COMPLETED).done:
                name, position, job = running.pop(future)
                result = future.result()
                retry_at = getattr(result, "retry_at", 0)
                site_paused = getattr(result, "site_paused", False)
                keys = [("trabajo", position), ("sitio", name)] if site_paused else [("trabajo", position)]
                if retry_at and all(pauses.get(key, 0) < max_pauses for key in keys) and not stop():
                    for key in keys:
                        pauses[key] = pauses.get(key, 0) + 1
                    partial[position] = result
                    if site_paused:
                        waiting[name].append((position, job))
                        heapq.heappush(paused, (retry_at, name))
                    else:
                        heapq.heappush(held, (retry_at, position, name, job))
                        release(name)
                    continue
                partial.pop(position, None)
                release(name)
                yield job, result
    left_over = [item for items in waiting.values() for item in items] + [(position, job) for _, position, _, job in held]
    for position, job in sorted(left_over, key=lambda item: item[0]):
        yield job, partial.get(position)


def ambiguous_pdf_names(records):
    owners = {}
    conflicts = set()
    for record in records:
        name = clave(build_pdf_filename(record))
        key = RetryQueue.key(record)
        if owners.setdefault(name, key) != key:
            conflicts.add(name)
    return conflicts


def bulk_download_and_upload(uploader: Optional[Any]) -> None:
    upload_after = parse_iso_date(os.getenv("PDF_UPLOAD_AFTER_DATE", ""))
    if not upload_after and env_flag("UPLOAD_LATEST_RELEVANT_ONLY") and LATEST_RELEVANT_CSV.exists():
        try:
            with LATEST_RELEVANT_CSV.open("r", encoding="utf-8-sig", newline="") as f:
                all_records = list(csv.DictReader(f))
            print(f"\nUsando solo novedades validadas: {LATEST_RELEVANT_CSV} ({len(all_records)} registros)")
        except Exception as exc:
            print(f"No se pudo leer {LATEST_RELEVANT_CSV}: {exc}. Usando master completo.")
            all_records = read_all_records()
    else:
        all_records = read_all_records()
    if upload_after:
        all_records = [record for record in all_records if should_upload_record(record, upload_after)]
        print(f"\nDescarga masiva de PDFs validados posteriores a {upload_after.isoformat()}: {len(all_records)} registros...")
    else:
        print(f"\nDescarga masiva de PDFs validados: {len(all_records)} registros...")
    counters = (
        "records_considered", "with_pdf_url", "without_pdf_url", "downloaded_now", "already_local",
        "download_failed", "uploaded_to_drive", "already_in_drive", "drive_upload_failed", "not_attempted", "deferred",
    )
    # Las claves históricas del informe cuentan solo la tanda principal; "retries", la cola.
    report: Dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "upload_after_date": upload_after.isoformat() if upload_after else "",
        **dict.fromkeys(counters, 0),
        "retries": dict.fromkeys(counters, 0),
        "recovery": dict.fromkeys(counters, 0),
        "failure_reasons": {},
        "sources": {},
        "items": [],
        "failures": [],
    }
    deadline = time.monotonic() + 60 * env_number("PDF_TIME_BUDGET_MINUTES", 50)
    resolver = build_pdf_resolver(deadline)
    queue = RetryQueue(PDF_RETRY_QUEUE, int(env_number("PDF_RETRY_MAX_ATTEMPTS", 4)))
    master = read_all_records()
    ambiguous = ambiguous_pdf_names(master)
    control = DATA_DIR / "extraccion_2026_12_31.csv"
    verified_names, review_ids = set(), set()
    if control.exists():
        with control.open(encoding="utf-8-sig", newline="") as stream:
            for entry in csv.DictReader(stream):
                if entry["status"] == "ok":
                    verified_names.add(entry["filename"])
                else:
                    review_ids.add(entry["record_id"])
    retries = queue.due(master, {queue.key(record) for record in all_records})
    report["records_considered"] = len(all_records)
    report["retries"]["records_considered"] = len(retries)
    print(f"PDFs pendientes de corridas anteriores: {len(retries)}")
    # Artículos que entraron sin que se intentara bajar su PDF (p. ej. la carga masiva de octubre de 2026).
    recovery: List[Dict[str, Any]] = []
    live_names = uploader.existing_names() if hasattr(uploader, "existing_names") else set()
    live_names = set(live_names) | verified_names
    known = PdfsEnDrive((r for r in leer_manifiesto() if r.get("filename") in live_names), live_names)
    if env_flag("PDF_RECOVER_MISSING"):
        recovery = records_missing_pdf(master, known, {queue.key(r) for r in all_records} | set(queue.rows))
    report["recovery"]["records_considered"] = len(recovery)
    print(f"Artículos sin PDF que nunca se intentaron: {len(recovery)}")
    if hasattr(uploader, "free_gb"):
        report["drive_free_gb"] = uploader.free_gb()
        print(f"Espacio libre en Drive: {report['drive_free_gb']} GB")
    drive_errors = 0
    # Una corrida sobre todo el maestro no encola lo que no llegó a intentar.
    is_batch = bool(upload_after) or env_flag("UPLOAD_LATEST_RELEVANT_ONLY")

    def save_progress() -> None:
        report["retry_queue"] = {"pending": queue.count("pendiente"), "exhausted": queue.count("agotado")}
        PDF_UPLOAD_REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        queue.save()

    def note_failure(record: Dict[str, Any], reason: str, tried: List[Dict[str, str]], wait: float = 0, asked: str = "") -> None:
        attempts = queue.add(record, reason, wait, asked)
        report["failure_reasons"][reason] = report["failure_reasons"].get(reason, 0) + 1
        report["failures"].append({
            "record_id": record.get("record_id", ""),
            "title": record.get("title", ""),
            "doi": record.get("doi", ""),
            "pdf_url": record.get("pdf_url", ""),
            "reason": reason,
            "attempts": attempts,
            "tried": tried,
        })

    def in_drive(job: Tuple[Dict[str, Any], Dict[str, Any]]) -> bool:
        return bool(uploader and (known.buscar(job[0]) or (hasattr(uploader, "exists") and uploader.exists(build_pdf_filename(job[0])))))

    def finish(record: Dict[str, Any], totals: Dict[str, Any], result: Optional[PdfResult]) -> None:
        """Anota el resultado y sube el archivo. Corre siempre en el hilo principal."""
        nonlocal drive_errors
        file_name = build_pdf_filename(record)
        item = {
            "title": record.get("title", ""),
            "year": record.get("publication_year", ""),
            "pdf_file": file_name,
            "pdf_url": record.get("pdf_url", ""),
            "drive_status": "not_configured",
        }
        if result is None or (result.path and in_drive((record, totals))):
            totals["with_pdf_url"] += 1
            totals["already_in_drive"] += 1
            item["drive_status"] = "already_exists"
            report["items"].append(item)
            queue.discard(record)
            return
        if not result.path:
            if result.reason == BUDGET or (result.reason == OUT_OF_TIME and time.monotonic() >= deadline):
                result.reason = BUDGET
                totals["not_attempted"] += 1
            elif result.reason in DEFERRED_REASONS:
                totals["deferred"] += 1
            elif result.reason == NO_URL:
                totals["without_pdf_url"] += 1
            else:
                totals["with_pdf_url"] += 1
                totals["download_failed"] += 1
            print(f"  Sin PDF ({result.reason}): {file_name}")
            note_failure(record, result.reason, result.tried, result.wait, result.asked)
            return
        totals["with_pdf_url"] += 1
        totals["already_local" if result.already_local else "downloaded_now"] += 1
        item["pdf_url"] = result.url
        item["source"] = result.source
        if not result.already_local:
            report["sources"][result.source] = report["sources"].get(result.source, 0) + 1
        if uploader:
            try:
                duplicate_id = uploader.same_content(result.path) if hasattr(uploader, "same_content") else None
                if duplicate_id:
                    item.update(drive_file_id=duplicate_id, drive_status="already_exists")
                    totals["already_in_drive"] += 1
                    report["items"].append(item)
                    queue.discard(record)
                    return
                item["drive_file_id"] = uploader.upload(result.path) or ""
                uploaded = bool(item["drive_file_id"])
                item["drive_status"] = "uploaded" if uploaded else "failed"
            except Exception as exc:
                print(f"  Error subiendo a Drive: {exc}")
                uploaded = False
                item["drive_status"] = f"failed: {exc}"
            totals["uploaded_to_drive" if uploaded else "drive_upload_failed"] += 1
            drive_errors = 0 if uploaded else drive_errors + 1
            if uploaded and os.getenv("GITHUB_ACTIONS") == "true":
                result.path.unlink(missing_ok=True)  # el disco del servidor es limitado
        report["items"].append(item)
        if item["drive_status"].startswith("failed"):
            note_failure(record, DRIVE_FAILED, [])
        else:
            queue.discard(record)

    save_progress()
    # Novedades, después lo que nunca se intentó y al final lo que ya falló alguna vez.
    batch = [(record, report) for record in all_records] + [(record, report["recovery"]) for record in recovery]
    batch += [(record, report["retries"]) for record in retries]
    pending = []
    for job in batch:
        if queue.key(job[0]) in review_ids:
            # No cerrar casos con contenido incorrecto o pendiente de lectura por coincidencia de nombre.
            job[1]["not_attempted"] += 1
            continue
        if clave(build_pdf_filename(job[0])) in ambiguous:
            # Dos DOI pueden producir el mismo nombre truncado: no descartar ni sobrescribir.
            note_failure(job[0], "revisar_identidad", [])
            continue
        if in_drive(job):
            finish(*job, None)
        else:
            pending.append(job)

    def download(job: Tuple[Dict[str, Any], Dict[str, Any]]) -> PdfResult:
        try:
            return download_pdf(job[0], resolver)
        except Exception as exc:  # un artículo raro no debe frenar a los demás
            print(f"  Error inesperado: {type(exc).__name__}")
            return PdfResult(reason="error_inesperado")

    downloads = in_parallel(pending, download, lambda job: pdf_site(job[0]),
                            int(env_number("PDF_WORKERS", 8)), lambda: drive_errors >= 5 or time.monotonic() >= deadline)
    for i, ((record, totals), result) in enumerate(downloads, 1):
        if result is None:
            totals["not_attempted"] += 1
            if totals is report and is_batch:
                queue.add(record, BUDGET)
            continue
        finish(record, totals, result)
        if i % 10 == 0:
            save_progress()
        if i % 100 == 0:
            done = sum(t["uploaded_to_drive"] for t in (report, report["retries"], report["recovery"]))
            print(f"  {i}/{len(pending)} - subidos a Drive: {done}")
    if drive_errors >= 5:
        print("::error title=Drive no acepta archivos::Fallaron cinco subidas seguidas. ¿Queda espacio en la cuenta?")
    save_progress()
    for label, totals in (("PDFs", report), ("Reintentos", report["retries"]), ("Recuperados", report["recovery"])):
        print(
            f"{label}: "
            f"nuevos locales={totals['downloaded_now']} | ya locales={totals['already_local']} | "
            f"subidos a Drive={totals['uploaded_to_drive']} | ya estaban en Drive={totals['already_in_drive']} | "
            f"sin URL={totals['without_pdf_url']} | descarga fallida={totals['download_failed']} | "
            f"subida fallida={totals['drive_upload_failed']} | aplazados={totals['deferred']} | "
            f"sin tiempo={totals['not_attempted']}"
        )
    print(f"Motivos: {report['failure_reasons']} | Cola: {report['retry_queue']}")
    write_pdf_summary(report)


def write_pdf_summary(report: Dict[str, Any]) -> None:
    """Resumen legible en la página de la corrida, en GitHub Actions."""
    path = os.getenv("GITHUB_STEP_SUMMARY", "")
    if not path:
        return
    rows = ["### PDF de los artículos", "", "| Tanda | Considerados | Subidos a Drive | Sin versión accesible | Aplazados | Sin tiempo |", "|---|---|---|---|---|---|"]
    for label, t in (("Novedades", report), ("Nunca intentados", report["recovery"]), ("Reintentos", report["retries"])):
        rows.append(f"| {label} | {t['records_considered']} | {t['uploaded_to_drive']} | {t['download_failed'] + t['without_pdf_url']} | {t['deferred']} | {t['not_attempted']} |")
    for title, data in (("De dónde salieron", report["sources"]), ("Por qué no se pudo", report["failure_reasons"])):
        if data:
            rows += ["", f"**{title}:** " + ", ".join(f"{k} {v}" for k, v in sorted(data.items(), key=lambda kv: -kv[1]))]
    if report.get("drive_free_gb") is not None:
        rows += ["", f"Espacio libre en Drive: {report['drive_free_gb']} GB"]
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(rows) + "\n")
# ── Correo ────────────────────────────────────────────────────────────────────
def generate_email_body(new_records: List[Dict[str, Any]], total_records: int) -> str:
    lines = [
        f"Informe diario – dirección/gestión escolar – {date.today().isoformat()}",
        "",
        f"Base acumulada: {total_records} registros",
        f"Nuevos en esta corrida: {len(new_records)}",
        "",
    ]
    if not new_records:
        lines += ["Sin novedades. Excel adjunto actualizado."]
        return "\n".join(lines)
    # Agrupar por fuente
    from collections import Counter
    fuentes = Counter(r.get("source", "OpenAlex") for r in new_records)
    lines.append("Fuentes:")
    for fuente, cnt in fuentes.most_common():
        lines.append(f"  {fuente}: {cnt} nuevos")
    lines.append("")
    sorted_records = sorted(
        new_records,
        key=lambda x: (str(x.get("publication_date") or ""), int(x.get("publication_year") or 0)),
        reverse=True,
    )
    lines.append(f"Hasta {EMAIL_ITEM_LIMIT} novedades (ver Excel para el resto):")
    lines.append("")
    for i, rec in enumerate(sorted_records[:EMAIL_ITEM_LIMIT], 1):
        lines += [
            f"{i}. {rec.get('title','Sin título')} ({rec.get('publication_year','s/f')})",
            f"   Autores: {rec.get('authors','—')}",
            f"   Fuente: {rec.get('source','—')} | {rec.get('origin','—')}",
            f"   DOI: {rec.get('doi','Sin DOI')}",
            f"   URL: {rec.get('url','Sin URL')}",
            "",
        ]
    if len(sorted_records) > EMAIL_ITEM_LIMIT:
        lines.append(f"... y {len(sorted_records) - EMAIL_ITEM_LIMIT} más en el Excel adjunto.")
    return "\n".join(lines)
def send_email(subject: str, body: str, gmail_user: str, gmail_password: str, recipient: str) -> None:
    import io
    import zipfile
    msg = MIMEMultipart()
    msg["Subject"] = subject
    msg["From"]    = gmail_user
    msg["To"]      = recipient
    msg.attach(MIMEText(body, _subtype="plain", _charset="utf-8"))
    if EXCEL_FILE.exists():
        raw_bytes = EXCEL_FILE.read_bytes()
        # Si el Excel supera 7 MB, comprimirlo en .zip evita rechazos o timeouts de SMTP
        if len(raw_bytes) > 7 * 1024 * 1024:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
                zf.writestr(EXCEL_FILE.name, raw_bytes)
            payload = buf.getvalue()
            attach_name = f"{EXCEL_FILE.stem}.zip"
        else:
            payload = raw_bytes
            attach_name = EXCEL_FILE.name
        if len(payload) <= 18 * 1024 * 1024:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(payload)
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", f"attachment; filename={attach_name}")
            msg.attach(part)
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=45) as server:
        server.ehlo(); server.starttls(); server.ehlo()
        server.login(gmail_user, gmail_password)
        server.sendmail(gmail_user, [recipient], msg.as_string())
# ── Main ──────────────────────────────────────────────────────────────────────
def main() -> None:
    new_records, total_records = collect_new_records()
    new_record_ids = {str(r.get("record_id", "")) for r in new_records}
    update_excel(new_record_ids)
    drive_folder_id = os.getenv("DRIVE_FOLDER_ID", "").strip()
    uploader = None
    if DRIVE_AVAILABLE and drive_folder_id:
        try:
            uploader = DriveUploader(drive_folder_id)
            print("Google Drive conectado.")
        except Exception as exc:
            print(f"Drive no disponible: {exc}")
    if env_flag("SKIP_PDF_UPLOAD"):
        print("Subida de PDFs omitida en esta etapa (SKIP_PDF_UPLOAD=true).")
    else:
        bulk_download_and_upload(uploader)
    gmail_user     = os.getenv("GMAIL_USER", "").strip()
    gmail_password = (os.getenv("GMAIL_APP_PASSWORD", "") or os.getenv("GMAIL_PASSWORD", "")).strip()
    recipient      = os.getenv("RECIPIENT_EMAIL", "").strip()
    body           = generate_email_body(new_records, total_records)
    subject        = "Informe diario – dirección/gestión escolar"
    if env_flag("SKIP_EMAIL"):
        print("Correo omitido en esta etapa (SKIP_EMAIL=true).")
    elif gmail_user and gmail_password and recipient:
        send_email(subject, body, gmail_user, gmail_password, recipient)
        print("Correo enviado.")
    else:
        print("Faltan credenciales de correo. Informe en consola:")
        print(body)
if __name__ == "__main__":
    main()
