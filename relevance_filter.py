#!/usr/bin/env python3
"""
Filtro de pertinencia para el Scrapeador Académico.

Objetivo:
- Evitar que resultados amplios de OpenAlex, CONICET Digital, SEDICI o RIAA
  entren al dashboard si no tienen relación clara con dirección escolar.
- Mantener un archivo de revisión para casos dudosos.
- Mantener un archivo de rechazados para auditar por qué algo quedó afuera.

El filtro trabaja después de main.py y antes de generar el dashboard.
"""
from __future__ import annotations

import csv
import json
import sys
import re
import unicodedata
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from publication_identity import canonical_url, same_publication_url, conflicting_dois, publication_title
from topic_modeling.identifiers import normalize_doi
from typing import Any, Dict, Iterable, List, Tuple

import openpyxl
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


DATA_DIR = Path("data")
MASTER_CSV = DATA_DIR / "master_records.csv"
REVIEW_CSV = DATA_DIR / "review_records.csv"
REJECTED_CSV = DATA_DIR / "rejected_records.csv"
LATEST_RELEVANT_CSV = DATA_DIR / "latest_relevant_records.csv"
AUTO_REVIEW_PROMOTED_CSV = DATA_DIR / "auto_review_promoted.csv"
AUTO_REVIEW_REJECTED_CSV = DATA_DIR / "auto_review_rejected.csv"
REPORT_JSON = DATA_DIR / "relevance_filter_report.json"
RUN_REPORT_JSON = DATA_DIR / "scraper_run_report.json"
# Decisiones humanas que prevalecen sobre las reglas: record_id,decision,nota
# con decision «incluir» o «excluir».
OVERRIDES_CSV = Path("config") / "relevance_overrides.csv"
DUPLICATES_CSV = DATA_DIR / "duplicate_records.csv"
EXCEL_FILE = DATA_DIR / "publicaciones.xlsx"

CSV_FIELDS = [
    "record_id", "first_seen_date", "search_term", "source",
    "origin", "document_type", "authors", "title", "abstract",
    "keywords", "publication_year", "publication_date",
    "doi", "url", "openalex_id", "is_oa", "pdf_url",
    "keyword_provenance", "volume", "issue", "pages", "license",
]

# Frases que expresan relación directa con el objeto de interés.
STRONG_PHRASES = [
    "direccion escolar", "dirección escolar",
    "gestion escolar", "gestión escolar",
    "liderazgo escolar",
    "equipo directivo", "equipos directivos",
    "directivos escolares", "directivo escolar", "directiva escolar",
    "director escolar", "directora escolar", "director de escuela", "directora de escuela",
    "conduccion escolar", "conducción escolar",
    "gobierno escolar", "gobierno de la escuela",
    "school leadership", "school management", "school governance",
    "school principal", "school principals", "principalship", "headteacher", "head teacher",
    "school administration",
    "gestion directiva", "gestión directiva", "liderazgo directivo", "funcion directiva", "función directiva",
    "rol directivo", "cargos directivos", "cargo directivo", "liderazgo pedagogico", "liderazgo pedagógico",
    "instructional leadership", "school leaders", "school leader", "principal leadership",
    # Portugués
    "gestao escolar", "gestão escolar", "gestao democratica", "gestão democrática",
    "direcao escolar", "direção escolar", "diretor escolar", "diretora escolar", "diretores escolares",
    "gestor escolar", "gestores escolares", "equipe gestora", "lideranca escolar", "liderança escolar",
]

# Frases pertinentes pero demasiado amplias si aparecen solas.
MEDIUM_PHRASES = [
    "gestion educativa", "gestión educativa",
    "liderazgo educativo", "educational leadership",
    "administracion escolar", "administración escolar",
    "educational management", "educational administration", "educational leaders",
    "gerencia educativa", "gestor educativo", "gestores educativos",
    "gestao educacional", "gestão educacional", "lideranca educacional", "liderança educacional",
]

ROLE_TERMS = [
    "director", "directora", "directores", "directoras",
    "directivo", "directiva", "directivos", "directivas",
    "equipo directivo", "equipos directivos",
    # «principal» suelto es casi siempre el adjetivo castellano («el objetivo
    # principal»): se reconoce como cargo solo en contexto inglés (ver
    # english_principal_hit). «principals» no existe en castellano.
    "principals", "principalship", "headteacher", "head teacher",
    "gestor", "gestora", "gestores", "diretor", "diretora", "diretores", "diretoras",
    "rector", "rectora", "rectores", "supervisor", "supervisora", "supervisores",
]

ENGLISH_PRINCIPAL_RE = re.compile(
    r"\b(?:school|vice|assistant|deputy|elementary|secondary|primary|high school|middle school|"
    r"novice|beginning|turnaround)\s+principal\b"
    r"(?!\s+(?:component|aim|objective|goal|purpose|finding|reason|cause|source|factor|investigator|"
    r"axis|role|focus|feature|result|contribution|challenge|problem|issue|theme|outcome|concern|"
    r"characteristic|question|task|function|value|activity|instrument|method|approach|idea|motive)s?\b)"
)

# Usos de «escuela/school» que no refieren a establecimientos escolares.
NON_SCHOOL_PHRASES = [
    "escuela de pensamiento", "escuelas de pensamiento", "school of thought", "schools of thought",
    "escuela de frankfurt", "escuela de chicago", "escuela de los annales", "escuela austriaca",
    "escuela historica", "escuela clasica", "escuela neoclasica", "escuela de negocios",
    "escuela de posgrado", "escuela de medicina", "escuela de enfermeria", "escuela de verano",
    "escuela de derecho", "escuela de ingenieria", "business school", "business schools",
    "medical school", "medical schools", "graduate school", "summer school", "law school",
    "nursing school", "school of medicine", "school of nursing", "school of public health",
    "school of economics", "school of engineering", "school of business",
    # Cargos que no son de gestión institucional.
    "director de tesis", "directora de tesis", "directores de tesis", "thesis director", "thesis supervisor",
    "supervisor de tesis", "director del proyecto", "directora del proyecto", "project director",
    "director de la revista", "director de orquesta", "director de cine", "film director",
]

# Distancia máxima (en palabras) para considerar que un cargo o una acción de
# gestión se refiere a la escuela, y no a otra cosa mencionada en el resumen.
PROXIMITY_WINDOW = 8

MANAGEMENT_TERMS = [
    "gestion", "gestión", "management", "gestao", "gestão", "gerencia",
    "direccion", "dirección", "direcao", "direção", "lideranca", "liderança",
    "liderazgo", "leadership",
    "conduccion", "conducción",
    "gobierno", "governance",
    "administracion", "administración", "administration",
]

CORE_SCHOOL_TERMS = [
    "escuela", "escuelas", "escolar", "escolares",
    "secundaria", "secundario", "secondary school", "secondary education",
    "school", "schools", "schooling",
    "escola", "escolas",
]

EDUCATION_CONTEXT_TERMS = [
    "educacion", "educación", "educativa", "educativo", "educativas", "educativos",
    "educacao", "educação", "educacional",
    "institucion educativa", "institución educativa",
    "instituciones educativas",
    "docente", "docentes", "profesor", "profesores",
    "estudiante", "estudiantes", "alumno", "alumnos",
]

SCHOOL_SYSTEM_TERMS = [
    "educacion basica", "educación básica", "basic education",
    "educacion secundaria", "educación secundaria", "secondary education",
    "educacion primaria", "educación primaria", "primary education",
    "bachillerato", "k-12", "k12",
    "colegio", "colegios", "liceo", "liceos",
    "centro educativo", "centros educativos",
    "institucion educativa", "institución educativa", "instituciones educativas",
    "unidad educativa", "unidades educativas",
    "comunidad educativa", "comunidades educativas",
    "establecimiento educativo", "establecimientos educativos", "centro escolar", "centros escolares",
    "unidad escolar", "unidades escolares", "instituicao escolar", "instituição escolar",
]

SCHOOL_AUTHORITY_TERMS = [
    "autoridad", "autoridades",
    "administrador escolar", "administradores escolares",
    "gestion institucional", "gestión institucional",
    "gestion administrativa", "gestión administrativa",
    "school administrator", "school administrators",
    "school leader", "school leaders",
    "management committee", "management committees",
]

HIGHER_ED_NOISE_TERMS = [
    "universidad", "universitario", "universitaria", "universitarias",
    "higher education", "educacion superior", "educación superior",
    "postgrado", "postgrados", "posgrado", "posgrados",
]

SECTOR_NOISE_TERMS = [
    "educacion fisica", "educación física", "physical education",
    "salud", "health", "medicine", "medical",
    "sexuality education", "educacion sexual", "educación sexual",
    "covid", "pandemia", "pandemic",
]

OWNERSHIP_MANAGEMENT_NOISE_TERMS = [
    "gestion privada", "gestión privada",
    "gestion publica", "gestión pública",
    "gestion estatal", "gestión estatal",
    "gestion social", "gestión social",
    "public management", "private management",
]

# Ruido frecuente: solo penaliza cuando no hay señales fuertes de dirección escolar.
NOISE_TERMS = [
    "tourism", "turismo", "penguin", "penguins", "pinguino", "pingüino",
    "magellanic", "conservation", "conservacion", "conservación",
    "competencias parentales", "parentales percibidas", "parental competencies",
    "salud", "health", "agricultura", "agriculture",
]

STRICT_SOURCES = {"CONICET Digital", "SEDICI-UNLP", "RIAA-UNSAM", "Repositorio / Otro"}


def strip_accents(text: str) -> str:
    text = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


def norm(value: Any) -> str:
    text = str(value or "").casefold()
    text = strip_accents(text)
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def phrase_hit(text: str, phrases: Iterable[str]) -> List[str]:
    hits: List[str] = []
    padded = f" {text} "
    for phrase in phrases:
        p = norm(phrase)
        if p and f" {p} " in padded:
            hits.append(phrase)
    return hits


def term_hit(text: str, terms: Iterable[str]) -> List[str]:
    hits: List[str] = []
    padded = f" {text} "
    for term in terms:
        t = norm(term)
        if not t:
            continue
        if " " in t:
            ok = f" {t} " in padded
        else:
            ok = re.search(rf"\b{re.escape(t)}\b", text) is not None
        if ok:
            hits.append(term)
    return hits


def _positions(tokens: List[str], term: str) -> List[int]:
    parts = norm(term).split()
    if not parts:
        return []
    n = len(parts)
    return [i for i in range(len(tokens) - n + 1) if tokens[i:i + n] == parts]


def near_hit(text: str, left: Iterable[str], right: Iterable[str], window: int = PROXIMITY_WINDOW) -> bool:
    """True si algún término de `left` aparece a <= `window` palabras de uno de `right`."""
    tokens = text.split()
    a = sorted(p for term in left for p in _positions(tokens, term))
    b = sorted(p for term in right for p in _positions(tokens, term))
    if not a or not b:
        return False
    j = 0
    for pos in a:
        while j < len(b) and b[j] < pos - window:
            j += 1
        if j < len(b) and abs(b[j] - pos) <= window:
            return True
    return False


PRINCIPAL_NOUN_RE = re.compile(r"\bprincipal\b(?!\s+(?:component|aim|objective|goal|purpose|finding|reason|cause|"
    r"source|factor|investigator|axis|role|focus|feature|result|contribution|challenge|problem|issue|theme|"
    r"outcome|concern|characteristic|question|task|function|value|activity|instrument|method|approach|idea|"
    r"motive|brain|illness|disease|pathway|gabor|space|ideal|agent|bundle|series|stress|strain|curvature)\w*\b)")


def english_principal_hit(text: str) -> bool:
    """«principal» como cargo: con prefijo escolar, o junto a school/teacher."""
    if ENGLISH_PRINCIPAL_RE.search(text):
        return True
    tokens = text.split()
    for match in PRINCIPAL_NOUN_RE.finditer(text):
        pos = len(text[:match.start()].split())
        window = tokens[max(0, pos - 4):pos + 5]
        if any(tok in {"school", "schools", "teacher", "teachers"} for tok in window):
            return True
    return False


def clean_abstract(row: Dict[str, Any]) -> str:
    """Quita la cabecera que CONICET antepone al resumen (títulos y autores)."""
    abstract = str(row.get("abstract") or "")
    lines = abstract.split("\n")
    title = str(row.get("title") or "").strip().lower()
    if len(lines) >= 3 and title and lines[0].strip().lower()[:25] == title[:25]:
        return "\n".join(lines[2:]).strip()
    return abstract


def drop_non_school(text: str) -> str:
    padded = f" {text} "
    for phrase in NON_SCHOOL_PHRASES:
        padded = padded.replace(f" {norm(phrase)} ", " ")
    return padded.strip()


def row_text(row: Dict[str, Any]) -> Tuple[str, str, str]:
    title = drop_non_school(norm(row.get("title")))
    body = drop_non_school(norm(" ".join([
        clean_abstract(row),
        str(row.get("keywords") or ""),
        str(row.get("document_type") or ""),
    ])))
    all_text = f"{title} {body}".strip()
    return title, body, all_text


SCHOOL_CONTEXT_TERMS = CORE_SCHOOL_TERMS + SCHOOL_SYSTEM_TERMS + EDUCATION_CONTEXT_TERMS


def role_in_school_context(text: str, title: str = "") -> bool:
    """Cargo directivo cerca de un término escolar o educativo.

    En el título (texto corto y central) alcanza con que el cargo figure y el
    trabajo tenga contexto escolar o educativo.
    """
    if english_principal_hit(text) or near_hit(text, ROLE_TERMS, SCHOOL_CONTEXT_TERMS):
        return True
    return bool(title and term_hit(title, ROLE_TERMS) and term_hit(text, SCHOOL_CONTEXT_TERMS))


# En la Argentina «escuela de gestión estatal/privada/social» indica quién
# sostiene la escuela, no su gestión directiva.
OWNERSHIP_PHRASES = OWNERSHIP_MANAGEMENT_NOISE_TERMS + [
    "gestion oficial", "gestion comunitaria", "gestion cooperativa", "gestion social indigena",
    "gestion privada y estatal", "gestion estatal y privada", "under private management",
    "under public management", "management located", "community management",
    # Gestión de un recurso o de la clase, no de la escuela.
    "gestion del agua", "gestion de los recursos hidricos", "gestion integrada de los recursos hidricos",
    "water management", "management of water resources", "gestion de residuos", "waste management",
    "gestion ambiental", "environmental management", "gestion del riesgo", "risk management",
    "gestion de riesgos", "gestion del aula", "gestion de aula", "classroom management",
    "gestion de la clase", "gestion del conocimiento", "knowledge management",
]


def role_near_school(text: str, title: str = "") -> bool:
    """Cargo directivo a pocas palabras de un término escolar (no de «educación» en general)."""
    school = CORE_SCHOOL_TERMS + SCHOOL_SYSTEM_TERMS
    if english_principal_hit(text) or near_hit(text, ROLE_TERMS, school, 6):
        return True
    return bool(title and term_hit(title, ROLE_TERMS) and term_hit(text, school))


def management_near_school(text: str) -> bool:
    padded = f" {text} "
    for phrase in OWNERSHIP_PHRASES:
        padded = padded.replace(f" {norm(phrase)} ", " | ")
    return near_hit(padded.strip(), MANAGEMENT_TERMS, CORE_SCHOOL_TERMS + SCHOOL_SYSTEM_TERMS)


def management_in_title(title: str) -> bool:
    """Gestión/liderazgo y escuela o institución educativa en el mismo título."""
    padded = f" {title} "
    for phrase in OWNERSHIP_PHRASES:
        padded = padded.replace(f" {norm(phrase)} ", " | ")
    return bool(term_hit(padded, MANAGEMENT_TERMS) and term_hit(padded, CORE_SCHOOL_TERMS + SCHOOL_SYSTEM_TERMS))


def source_name(row: Dict[str, Any]) -> str:
    return str(row.get("source") or "Repositorio / Otro").strip() or "Repositorio / Otro"


def source_is_strict(source: str) -> bool:
    parts = [part.strip() for part in source.split("|")]
    return any(part in STRICT_SOURCES for part in parts)


# Reglas de diciembre de 2026. Lista de casos: data/validacion/cambios_filtro_2026-12.csv.
# Decisión del investigador (22/12/2026): excluir lo que trata de educación superior y
# conservar, hasta revisarlo, lo que en repositorios menciona la dirección de paso.
EXCLUIR_EDUCACION_SUPERIOR = True
EXCLUIR_MENCION_DE_PASO = False

# Términos de educación superior para decidir si es el FOCO del trabajo. Más
# amplios que HIGHER_ED_NOISE_TERMS, que solo penaliza.
HIGHER_ED_FOCUS_TERMS = HIGHER_ED_NOISE_TERMS + [
    "universidades", "universitarios", "university", "universities", "college", "colleges",
    "postsecondary", "tertiary education", "higher educational", "adjunct faculty",
    "instituto superior", "institutos superiores", "instituto tecnologico superior", "ensino superior",
]
# En portugués el resumen suele nombrar la universidad de los autores: estos
# términos solo cuentan en el título.
HIGHER_ED_TITLE_TERMS = HIGHER_ED_FOCUS_TERMS + ["universidade", "universidades", "pos graduacao", "graduacao"]

# Nivel o cargo escolar explícito: si aparece, no se descarta por educación superior
# (p. ej., un posgrado para formar directores de escuela).
SCHOOL_LEVEL_TERMS = [
    "primaria", "primarias", "primary", "elementary", "secundaria", "secundarias", "secundario", "secondary",
    "kindergarten", "preescolar", "preschool", "jardin de infantes", "educacion inicial", "nivel inicial",
    "early childhood", "educacion basica", "educacion general basica", "basic education", "educacao basica",
    "ensino fundamental", "ensino medio", "educacao infantil", "k 12", "k12", "pk 12", "pk12", "prek 12", "p 12", "high school", "high schools",
    "middle school", "middle schools", "bachillerato", "liceo", "liceos", "colegio", "colegios",
    "escuelas", "escolas", "schools", "school principal", "school principals", "school leader", "school leaders",
    "principals", "principalship", "headteacher", "headteachers", "head teacher", "head teachers",
    "director escolar", "directores escolares", "directivos escolares", "diretor escolar", "diretores escolares",
    "gestor escolar", "gestores escolares", "director de escuela", "directores de escuela", "directoras de escuela",
    "unidad educativa", "unidades educativas", "centro educativo", "centros educativos", "centros escolares",
    "instituciones escolares", "distrito educativo", "superintendent", "superintendents", "district",
]


def count_mentions(text: str, terms: Iterable[str]) -> int:
    """Menciones distintas (por posición) de cualquiera de los términos."""
    tokens = text.split()
    return len({pos for term in terms for pos in _positions(tokens, term)})


def higher_ed_is_focus(title: str, text: str) -> bool:
    """El trabajo trata de educación superior y no nombra ningún nivel ni cargo escolar.

    La gestión en educación superior quedó fuera del alcance (decisión del
    investigador, 5/10/2026). Ver docs/informe-pertinencia-2026-12.md.
    """
    title, text = (re.sub(r"\b(?:no universitari[ao]s?|non university)\b", " ", part) for part in (title, text))
    if term_hit(text, SCHOOL_LEVEL_TERMS) or term_hit(title, ["escolar", "escolares", "escuela", "escola", "school"]):
        return False
    return bool(term_hit(title, HIGHER_ED_TITLE_TERMS)) or count_mentions(text, HIGHER_ED_FOCUS_TERMS) >= 3


# En los repositorios, uno o dos «directivos» en el resumen suelen ser los
# entrevistados de una investigación sobre otro tema, no su objeto.
DIRECTIVE_SIGNALS = [
    "director", "directora", "directores", "directoras", "directivo", "directiva", "directivos", "directivas",
    "principals", "headteacher", "headteachers", "liderazgo", "leadership",
    "gestion escolar", "direccion escolar", "gobierno escolar", "gobernanza escolar",
    "school management", "school governance",
]
MIN_DIRECTIVE_SIGNALS = 3


def directive_is_incidental(title: str, body: str) -> bool:
    """Ninguna señal directiva en el título y menos de tres en el resumen."""
    if (phrase_hit(title, STRONG_PHRASES + MEDIUM_PHRASES) or term_hit(title, ROLE_TERMS)
            or english_principal_hit(title) or management_in_title(title)):
        return False
    return count_mentions(body, DIRECTIVE_SIGNALS) < MIN_DIRECTIVE_SIGNALS


# Páginas de guías de biblioteca (LibGuides) que OpenAlex indexa como obras.
LIBRARY_GUIDE_RE = re.compile(r"^\s*(libguides|research guides?|subject guides?|library guides?)\s*:", re.I)


def classify_relevance(row: Dict[str, Any]) -> Tuple[str, int, str, List[str]]:
    """Devuelve categoría, puntaje, motivo y evidencias."""
    title, body, text = row_text(row)
    source = source_name(row)
    if not str(row.get("title") or "").strip():
        return "rechazada", 0, "registro sin título", ["sin título"]
    if LIBRARY_GUIDE_RE.match(str(row.get("title") or "")) or "libguides." in str(row.get("url") or "").lower():
        return "rechazada", 0, "no es un trabajo académico: guía de biblioteca", ["guía de biblioteca"]

    strong_title = phrase_hit(title, STRONG_PHRASES)
    strong_body = phrase_hit(body, STRONG_PHRASES)
    medium_title = phrase_hit(title, MEDIUM_PHRASES)
    medium_body = phrase_hit(body, MEDIUM_PHRASES)

    role_near = role_in_school_context(text, title)
    management_near = management_near_school(text) or management_in_title(title)
    management_hits = term_hit(text, MANAGEMENT_TERMS)
    core_school_hits = term_hit(text, CORE_SCHOOL_TERMS)
    school_system_hits = term_hit(text, SCHOOL_SYSTEM_TERMS)
    education_hits = term_hit(text, EDUCATION_CONTEXT_TERMS)
    higher_ed_noise = term_hit(text, HIGHER_ED_NOISE_TERMS)
    sector_noise = term_hit(text, SECTOR_NOISE_TERMS)
    ownership_noise = term_hit(text, OWNERSHIP_MANAGEMENT_NOISE_TERMS)
    noise_hits = term_hit(text, NOISE_TERMS)
    school_anchor = bool(core_school_hits or school_system_hits)

    evidence: List[str] = []
    score = 0

    if strong_title:
        score += 7
        evidence.append("frase fuerte en título: " + ", ".join(strong_title[:3]))
    if strong_body:
        score += 5
        evidence.append("frase fuerte en resumen/palabras clave: " + ", ".join(strong_body[:3]))
    if medium_title:
        score += 3
        evidence.append("frase media en título: " + ", ".join(medium_title[:3]))
    if medium_body:
        score += 2
        evidence.append("frase media en resumen/palabras clave: " + ", ".join(medium_body[:3]))

    if role_near:
        score += 5
        evidence.append("rol directivo junto a contexto escolar/educativo")
    if management_near:
        score += 4
        evidence.append("gestión/liderazgo/gobierno junto a escuela/escolaridad")
    elif management_hits and education_hits:
        score += 1
        evidence.append("gestión/liderazgo + educación genérica")

    direct_focus = bool(strong_title or strong_body or role_near)
    if noise_hits and not direct_focus:
        score -= 4
        evidence.append("ruido temático: " + ", ".join(noise_hits[:3]))
    if ownership_noise and not direct_focus:
        score -= 3
        evidence.append("gestión como dependencia/sector, no como objeto directivo: " + ", ".join(ownership_noise[:3]))

    strict = source_is_strict(source)

    # Educación superior como foco: en el título o con varias menciones; una
    # sola mención en el resumen (p. ej., la universidad de los autores) no alcanza.
    higher_ed_focus = bool(term_hit(title, HIGHER_ED_NOISE_TERMS)) or len(higher_ed_noise) >= 2
    if higher_ed_noise and not (direct_focus or school_anchor) and (higher_ed_focus or not medium_title):
        evidence.append("ruido de nivel: " + ", ".join(higher_ed_noise[:3]))
        return "rechazada", score, "fuera de foco: educación superior sin dirección o gestión escolar", evidence
    # Una mención a covid, salud o ESI no descarta un trabajo que relaciona
    # gestión y escuela: la pandemia es contexto frecuente de estudios de gestión.
    if sector_noise and not (direct_focus or medium_title or management_near):
        evidence.append("ruido de sector: " + ", ".join(sector_noise[:3]))
        return "rechazada", score, "fuera de foco: nivel/sector sin dirección o gestión escolar como objeto", evidence

    if EXCLUIR_EDUCACION_SUPERIOR and higher_ed_is_focus(title, text):
        evidence.append("foco en educación superior, sin nivel ni cargo escolar")
        return "rechazada", score, "fuera de foco: educación superior sin dirección o gestión escolar", evidence

    # Repositorios institucionales (CONICET, SEDICI, RIAA): su buscador devuelve
    # mucha investigación educativa general. La validación manual de octubre de
    # 2026 mostró que «gestión cerca de escuela» o un cargo junto a «educación»
    # dejaban pasar sobre todo historia y sociología de la escolaridad. Se exige
    # una frase directa, el campo en el título o un cargo directivo junto a un
    # término escolar.
    if strict:
        if EXCLUIR_MENCION_DE_PASO and directive_is_incidental(title, body):
            return "rechazada", score, "repositorio: la dirección escolar solo se menciona de paso", evidence
        if strong_title or strong_body:
            return "alta", score, "coincidencia directa con dirección/gestión/liderazgo escolar", evidence
        if role_near_school(text, title):
            return "alta", score, "menciona rol/equipo directivo junto a la escuela", evidence
        if medium_title:
            return "alta", score, "el título nombra el campo (gestión/liderazgo educativo)", evidence
        return "rechazada", score, "repositorio: sin frase directa ni cargo directivo junto a la escuela", evidence

    # Alta pertinencia: lo que entra al master y al dashboard.
    if strong_title or strong_body:
        return "alta", score, "coincidencia directa con dirección/gestión/liderazgo escolar", evidence
    if role_near:
        return "alta", score, "menciona rol/equipo directivo en contexto educativo", evidence
    # «Gestión educativa» o «educational leadership» en el título nombran el
    # campo de estudio; con educación superior sin anclaje escolar ya se descartó.
    if medium_title:
        return "alta", score, "el título nombra el campo (gestión/liderazgo educativo)", evidence
    if management_near:
        if strict:
            return "revisar", score, "fuente externa con gestión + escuela, requiere confirmar foco directivo", evidence
        if score >= 4:
            return "alta", score, "articula gestión/liderazgo/gobierno con escuela/escolaridad", evidence

    if strict:
        if score >= 3:
            return "revisar", score, "fuente externa con coincidencia amplia, requiere revisión", evidence
        return "rechazada", score, "sin señales suficientes de dirección escolar", evidence

    if medium_body:
        return "revisar", score, "coincidencia amplia con gestión/liderazgo educativo", evidence
    if score >= 3:
        return "revisar", score, "coincidencia parcial, requiere revisión", evidence

    return "rechazada", score, "sin relación clara con dirección escolar", evidence


def second_review(row: Dict[str, Any]) -> Tuple[str, str, List[str]]:
    """Resuelve casos en revisión con reglas conservadoras de segunda lectura."""
    title, body, text = row_text(row)
    search_term = norm(row.get("search_term"))
    evidence: List[str] = []

    strong_hits = phrase_hit(text, STRONG_PHRASES)
    medium_hits = phrase_hit(text, MEDIUM_PHRASES)
    role_near = role_in_school_context(text, title)
    management_near = management_near_school(text) or management_in_title(title)
    core_school_hits = term_hit(text, CORE_SCHOOL_TERMS)
    school_system_hits = term_hit(text, SCHOOL_SYSTEM_TERMS)
    authority_near = near_hit(text, SCHOOL_AUTHORITY_TERMS, CORE_SCHOOL_TERMS + SCHOOL_SYSTEM_TERMS)
    higher_ed_noise = term_hit(text, HIGHER_ED_NOISE_TERMS)
    sector_noise = term_hit(text, SECTOR_NOISE_TERMS)
    noise_hits = term_hit(text, NOISE_TERMS)
    school_anchor = bool(core_school_hits or school_system_hits)

    if strong_hits:
        evidence.append("segunda revisión: frase directa: " + ", ".join(strong_hits[:3]))
        return "promover", "segunda revisión confirma relación directa", evidence

    if role_near:
        evidence.append("segunda revisión: rol directivo junto a sistema escolar")
        return "promover", "segunda revisión confirma rol directivo en contexto escolar", evidence

    if authority_near:
        evidence.append("segunda revisión: autoridad/gestión institucional junto a escuela")
        return "promover", "segunda revisión confirma gestión institucional escolar", evidence

    # Gestión y escuela deben aparecer juntas: en resúmenes largos ambas
    # palabras suelen estar en frases distintas sin relación entre sí.
    if management_near and not (higher_ed_noise or sector_noise or noise_hits):
        evidence.append("segunda revisión: gestión/liderazgo junto a escuela sin ruido sectorial")
        return "promover", "segunda revisión confirma gestión escolar", evidence

    broad_only = bool(medium_hits) and not (role_near or school_anchor or authority_near)
    if broad_only:
        evidence.append("segunda revisión: coincidencia demasiado amplia: " + ", ".join(medium_hits[:3]))
        return "descartar", "gestión/liderazgo educativo sin foco escolar/directivo", evidence

    if higher_ed_noise and not school_anchor:
        evidence.append("segunda revisión: foco en educación superior/postgrado")
        return "descartar", "fuera de dirección escolar: educación superior o postgrado", evidence

    if sector_noise and not (role_near or authority_near):
        evidence.append("segunda revisión: foco sectorial no directivo: " + ", ".join(sector_noise[:3]))
        return "descartar", "fuera de dirección escolar: tema educativo sectorial", evidence

    if noise_hits and not (role_near or authority_near):
        evidence.append("segunda revisión: ruido temático: " + ", ".join(noise_hits[:3]))
        return "descartar", "fuera de dirección escolar: ruido temático", evidence

    if not management_near:
        evidence.append("segunda revisión: gestión y escuela no aparecen relacionadas")
        return "descartar", "sin relación entre gestión/liderazgo y escuela en el texto", evidence

    if search_term in {norm(term) for term in MEDIUM_PHRASES} and not school_anchor:
        evidence.append("segunda revisión: término de búsqueda amplio sin anclaje escolar")
        return "descartar", "coincidencia por término amplio, sin anclaje escolar suficiente", evidence

    evidence.append("segunda revisión: requiere lectura humana")
    return "duda", "caso ambiguo para revisión manual", evidence


def read_csv_if_exists(path: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    if not path.exists():
        return [], []
    csv.field_size_limit(20_000_000)
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def read_master() -> Tuple[List[str], List[Dict[str, str]]]:
    master_fields, master_rows = read_csv_if_exists(MASTER_CSV)
    review_fields, review_rows = read_csv_if_exists(REVIEW_CSV)

    fieldnames = list(master_fields or CSV_FIELDS)
    for field in review_fields:
        if field not in fieldnames:
            fieldnames.append(field)
    for field in CSV_FIELDS:
        if field not in fieldnames:
            fieldnames.append(field)

    rows: List[Dict[str, str]] = []
    seen: set[str] = set()
    for source_rows in [master_rows, review_rows]:
        for row in source_rows:
            rid = str(row.get("record_id") or "").strip()
            fallback = "::".join([
                norm(row.get("title")),
                str(row.get("publication_year") or "").strip(),
                norm(row.get("doi") or row.get("url")),
            ])
            key = rid or fallback
            if key in seen:
                continue
            seen.add(key)
            rows.append(row)
    return fieldnames, rows


def record_key(row: Dict[str, Any]) -> str:
    rid = str(row.get("record_id") or "").strip()
    if rid:
        return rid
    return "::".join([
        norm(row.get("title")),
        str(row.get("publication_year") or "").strip(),
        norm(row.get("doi") or row.get("url")),
    ])


def append_unique(target: List[Dict[str, Any]], rows: List[Dict[str, Any]]) -> None:
    seen = {record_key(row) for row in target}
    for row in rows:
        key = record_key(row)
        if key in seen:
            continue
        seen.add(key)
        target.append(row)


def write_csv(path: Path, fieldnames: List[str], rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    extra_fields = [
        "relevance_status", "relevance_score", "relevance_reason", "relevance_evidence",
        "second_review_status", "second_review_reason", "second_review_evidence",
    ]
    final_fields = list(fieldnames)
    for field in extra_fields:
        if rows and field in rows[0] and field not in final_fields:
            final_fields.append(field)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=final_fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    temporary.replace(path)


def write_excel(relevant: List[Dict[str, Any]], review: List[Dict[str, Any]], rejected: List[Dict[str, Any]], fieldnames: List[str]) -> None:
    wb = openpyxl.Workbook()
    sheets = [
        ("Alta pertinencia", relevant),
        ("Revisar", review),
        ("Rechazados", rejected[:5000]),
    ]
    for idx, (name, rows) in enumerate(sheets):
        ws = wb.active if idx == 0 else wb.create_sheet(title=name)
        ws.title = name
        sheet_fields = list(fieldnames)
        for extra in [
            "relevance_status", "relevance_score", "relevance_reason", "relevance_evidence",
            "second_review_status", "second_review_reason", "second_review_evidence",
        ]:
            if rows and extra in rows[0] and extra not in sheet_fields:
                sheet_fields.append(extra)
        ws.append(sheet_fields)
        for row in rows:
            values = [row.get(field, "") for field in sheet_fields]
            ws.append([ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in values])
        header_fill = PatternFill("solid", fgColor="1F4E78")
        header_font = Font(color="FFFFFF", bold=True)
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.freeze_panes = "A2"
        for col_idx, field in enumerate(sheet_fields, start=1):
            width = 18
            if field in {"title", "abstract", "keywords", "relevance_evidence", "second_review_evidence"}:
                width = 55
            elif field in {"url", "pdf_url", "doi"}:
                width = 34
            elif field in {"authors", "origin"}:
                width = 36
            ws.column_dimensions[get_column_letter(col_idx)].width = width
        for row_cells in ws.iter_rows(min_row=2):
            for cell in row_cells:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
    EXCEL_FILE.parent.mkdir(parents=True, exist_ok=True)
    wb.save(EXCEL_FILE)


def _surnames(authors: Any) -> set:
    out = set()
    for part in re.split(r";|\|", str(authors or "")):
        part = part.strip()
        if not part:
            continue
        family = part.split(",")[0] if "," in part else part.split()[-1]
        out.update(tok for tok in norm(family).split() if len(tok) >= 3)
    return out


def _name_tokens(authors: Any) -> set:
    """Todos los tokens de los nombres: cubre apellidos compuestos o invertidos
    ("De la Vega" frente a "de la Vega Rodríguez")."""
    return {tok for tok in norm(str(authors or "").replace(";", " ").replace("|", " ")).split()
            if len(tok) >= 4 and tok not in {"dela", "della", "van", "von"}}


def _distinct_dois(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    da, db = (str(r.get("doi") or "").strip().lower() for r in (a, b))
    return bool(da and db and da != db)


def _close_years(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    try:
        return abs(int(str(a.get("publication_year"))[:4]) - int(str(b.get("publication_year"))[:4])) <= 1
    except ValueError:
        return False


def _completeness(row: Dict[str, Any]) -> Tuple[int, int, int]:
    """Preferencia del registro que se conserva: con DOI, de OpenAlex, más completo."""
    filled = sum(bool(str(row.get(f) or "").strip()) for f in ("abstract", "keywords", "authors", "origin", "pdf_url"))
    pdf = str(row.get("pdf_url") or "").strip()
    actual_pdf = bool(pdf and "doi.org/" not in pdf)
    return (actual_pdf, bool(str(row.get("doi") or "").strip()), filled)


def merge_keywords(keep: Dict[str, Any], other: Dict[str, Any]) -> None:
    """Suma las palabras clave y deja dicho de dónde viene cada parte."""
    def split(row: Dict[str, Any]) -> List[str]:
        return [k.strip() for k in str(row.get("keywords") or "").split(";") if k.strip()]
    own, theirs = split(keep), split(other)
    if set(theirs) <= set(own):
        return
    before, added = (str(r.get("keyword_provenance") or "").strip() for r in (keep, other))
    if not own:
        keep["keyword_provenance"] = added
    elif before or added:
        parts = [p for label, row in ((before, keep), (added, other))
                 for p in (label or f"sin registrar ({source_name(row)})").split(" | ")]
        keep["keyword_provenance"] = " | ".join(dict.fromkeys(parts))
    keep["keywords"] = "; ".join(dict.fromkeys(own + theirs))


def same_text_republished(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """El mismo texto con dos DOI: preprint y revista, DOI provisorio y definitivo,
    cambio de editorial. Exige título idéntico, resumen largo idéntico, al menos dos
    nombres de autor en común y años vecinos; un libro y su capítulo no se unen."""
    title = publication_title(a.get("title"))
    abstract = norm(a.get("abstract"))
    return (len(title) >= 20 and title == publication_title(b.get("title"))
            and len(abstract) >= 350 and abstract == norm(b.get("abstract"))
            and len(_name_tokens(a.get("authors")) & _name_tokens(b.get("authors"))) >= 2
            and _close_years(a, b)
            and (str(a.get("document_type")) == "book") == (str(b.get("document_type")) == "book"))


def _is_secondary_copy(row: Dict[str, Any]) -> bool:
    """Preprints, datos y depósitos ceden ante la versión de revista."""
    return (str(row.get("document_type") or "") in {"preprint", "dataset", "paratext"}
            or bool(re.match(r"10\.(5281/zenodo|6084/m9|31219/osf|13140/rg|1590/scielopreprints)", normalize_doi(row.get("doi")))))


def deduplicate(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Unifica el mismo trabajo cargado más de una vez.

    Son duplicados los registros con el mismo DOI, o con el mismo título
    normalizado y al menos un apellido de autor en común. Títulos iguales con
    autores distintos se conservan (p. ej., «La dirección escolar en España»
    de dos autorías). El año no se exige: OpenAlex repite obras con años
    distintos y CONICET registra el año de carga. Si a uno le faltan los autores,
    se exige un título largo y años vecinos. Se conserva primero la versión con PDF, después la que tiene
    DOI y más datos, se completan sus campos vacíos con los del duplicado y se
    suman las fuentes.

    Dos DOI distintos nunca se unen por parecido; solo si el texto es idéntico
    (ver same_text_republished). En ese caso se prefiere la versión de revista.
    """
    def _doi_group_key(row: Dict[str, Any]) -> str:
        d = normalize_doi(row.get("doi"))
        if not d:
            return ""
        if d.startswith("10.5281/zenodo.") and len(publication_title(row.get("title"))) >= 20:
            return f"zenodo:{publication_title(row.get('title'))}"
        return re.sub(r"(?:[./]v\d+)$", "", d)

    parent = list(range(len(rows)))
    component_dois = [{_doi_group_key(row)} - {""} for row in rows]

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb and len(component_dois[ra] | component_dois[rb]) <= 1:
            parent[ra] = rb
            component_dois[rb] |= component_dois[ra]

    by_doi: Dict[str, int] = {}
    by_title: Dict[str, List[int]] = {}
    by_url: Dict[str, List[int]] = {}
    by_abstract: Dict[str, List[int]] = {}
    for i, row in enumerate(rows):
        doi = normalize_doi(row.get("doi"))
        if doi:
            if doi in by_doi:
                union(i, by_doi[doi])
            else:
                by_doi[doi] = i
        abstract = norm(row.get("abstract"))
        if len(abstract) >= 350:
            by_abstract.setdefault(abstract, []).append(i)
        url = canonical_url(row.get("url"))
        if url:
            for previous in by_url.get(url, []):
                if same_publication_url(row, rows[previous]):
                    union(i, previous)
            by_url.setdefault(url, []).append(i)
        title = publication_title(row.get("title"))
        if len(title) >= 15:
            by_title.setdefault(title, []).append(i)
    for idxs in by_title.values():
        for a in range(len(idxs)):
            for b in range(a + 1, len(idxs)):
                i, j = idxs[a], idxs[b]
                if conflicting_dois(rows[i], rows[j]):
                    continue
                ai, aj = _surnames(rows[i].get("authors")), _surnames(rows[j].get("authors"))
                if ai & aj:
                    union(i, j)
                elif (len(norm(rows[i].get("title"))) >= 35 and not _distinct_dois(rows[i], rows[j])
                      and _name_tokens(rows[i].get("authors")) & _name_tokens(rows[j].get("authors"))):
                    union(i, j)
                elif (not ai or not aj) and len(norm(rows[i].get("title"))) >= 35 and _close_years(rows[i], rows[j]):
                    # Un registro sin autores con el mismo título largo y año
                    # vecino es la misma obra cargada con metadatos incompletos.
                    union(i, j)

    from publication_identity import authors_compatible
    for idxs in by_abstract.values():
        for pos, i in enumerate(idxs):
            for j in idxs[pos + 1:]:
                a, b = rows[i], rows[j]
                if (not conflicting_dois(a, b) and authors_compatible(a.get("authors"), b.get("authors"))
                        and _close_years(a, b) and a.get("document_type") == b.get("document_type")):
                    union(i, j)

    # Al final, para que un grupo con dos DOI no bloquee las uniones anteriores.
    republished: set[int] = set()
    for idxs in by_abstract.values():
        for pos, i in enumerate(idxs):
            for j in idxs[pos + 1:]:
                if find(i) != find(j) and same_text_republished(rows[i], rows[j]):
                    parent[find(i)] = find(j)
                    republished.update((i, j))

    groups: Dict[int, List[int]] = {}
    for i in range(len(rows)):
        groups.setdefault(find(i), []).append(i)
    kept: List[Dict[str, Any]] = []
    removed: List[Dict[str, Any]] = []
    for idxs in groups.values():
        two_dois = any(i in republished for i in idxs)
        members = sorted((rows[i] for i in idxs), reverse=True,
                         key=lambda r: (not (two_dois and _is_secondary_copy(r)), _completeness(r)))
        keep = members[0]
        for other in members[1:]:
            merge_keywords(keep, other)
            for field in ("doi", "abstract", "authors", "origin", "document_type", "pdf_url", "url", "openalex_id"):
                if not str(keep.get(field) or "").strip() and str(other.get(field) or "").strip():
                    keep[field] = other[field]
            # Reencontrar una obra no la vuelve novedad.
            seen = [str(r.get("first_seen_date") or "") for r in (keep, other) if r.get("first_seen_date")]
            if seen:
                keep["first_seen_date"] = min(seen)
            if _completeness(other)[0] and not _completeness(keep)[0]:
                keep["pdf_url"] = other["pdf_url"]
            # Volumen, número y páginas van en bloque: son de una misma edición.
            biblio = ("volume", "issue", "pages")
            if not any(str(keep.get(f) or "").strip() for f in biblio) and any(other.get(f) for f in biblio):
                keep.update({f: other.get(f, "") for f in biblio})
            # La licencia es de una copia concreta: solo se hereda de la misma publicación.
            same_work = any(str(keep.get(f) or "").strip().lower() == str(other.get(f) or "").strip().lower() != ""
                            for f in ("doi", "openalex_id"))
            if same_work and not str(keep.get("license") or "").strip() and other.get("license"):
                keep["license"] = other["license"]
            for field in ("source", "origin", "search_term"):
                keep[field] = " | ".join(dict.fromkeys(
                    p.strip() for p in f"{keep.get(field, '')}|{other.get(field, '')}".split("|") if p.strip()))
            removed.append({**other, "duplicate_of": record_key(keep)})
        kept.append(keep)
    order = {id(row): i for i, row in enumerate(rows)}
    kept.sort(key=lambda r: order.get(id(r), 0))
    return kept, removed


def load_overrides() -> Dict[str, Tuple[str, str]]:
    _, rows = read_csv_if_exists(OVERRIDES_CSV)
    out: Dict[str, Tuple[str, str]] = {}
    for row in rows:
        rid = str(row.get("record_id") or "").strip()
        decision = norm(row.get("decision"))
        if rid and decision in {"incluir", "excluir"}:
            out[rid] = (decision, str(row.get("nota") or "").strip())
    return out


def novelty_start() -> str:
    """Día desde el que un registro es novedad: hoy, o ayer si la búsqueda empezó antes
    de la medianoche UTC (las 21 en Argentina). Si no, sus PDF no se intentarían nunca."""
    today = date.today()
    try:
        started = date.fromisoformat(json.loads(RUN_REPORT_JSON.read_text(encoding="utf-8"))["generado"][:10])
    except (OSError, ValueError, KeyError, TypeError):
        return today.isoformat()
    return max(min(started, today), today - timedelta(days=1)).isoformat()


def main() -> None:
    fieldnames, rows = read_master()
    apply_verified_corrections(rows)
    rejected_fields, previously_rejected = read_csv_if_exists(REJECTED_CSV)
    for field in rejected_fields:
        if field not in fieldnames:
            fieldnames.append(field)
    # Los rechazados también se reevalúan: así las correcciones del filtro
    # recuperan trabajos descartados por error en corridas anteriores.
    append_unique(rows, previously_rejected)
    overrides = load_overrides()

    relevant: List[Dict[str, Any]] = []
    review: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    auto_promoted: List[Dict[str, Any]] = []
    auto_rejected: List[Dict[str, Any]] = []

    today = date.today().isoformat()
    novelty_from = novelty_start()

    for row in rows:
        status, score, reason, evidence = classify_relevance(row)
        row_out: Dict[str, Any] = dict(row)
        for field in ("second_review_status", "second_review_reason", "second_review_evidence"):
            row_out[field] = ""
        override = overrides.get(record_key(row))
        if override:
            status = "alta" if override[0] == "incluir" else "rechazada"
            reason = f"decisión manual: {override[0]}" + (f" ({override[1]})" if override[1] else "")
            evidence = ["config/relevance_overrides.csv"]
        row_out["relevance_status"] = status
        row_out["relevance_score"] = score
        row_out["relevance_reason"] = reason
        row_out["relevance_evidence"] = " | ".join(evidence)
        if status == "alta":
            relevant.append(row_out)
        elif status == "revisar":
            second_status, second_reason, second_evidence = second_review(row_out)
            row_out["second_review_status"] = second_status
            row_out["second_review_reason"] = second_reason
            row_out["second_review_evidence"] = " | ".join(second_evidence)
            if second_status == "promover":
                row_out["relevance_status"] = "alta"
                row_out["relevance_reason"] = f"{reason}; {second_reason}"
                relevant.append(row_out)
                auto_promoted.append(row_out)
            elif second_status == "descartar":
                row_out["relevance_status"] = "rechazada"
                row_out["relevance_reason"] = f"{reason}; {second_reason}"
                rejected.append(row_out)
                auto_rejected.append(row_out)
            else:
                review.append(row_out)
        else:
            rejected.append(row_out)


    relevant, duplicates = deduplicate(relevant)
    latest_relevant = [r for r in relevant if str(r.get("first_seen_date") or "") >= novelty_from]

    # El master queda curado: solo alta pertinencia.
    write_csv(MASTER_CSV, fieldnames, relevant)
    write_csv(REVIEW_CSV, fieldnames, review)
    write_csv(REJECTED_CSV, fieldnames, rejected)
    write_csv(LATEST_RELEVANT_CSV, fieldnames, latest_relevant)
    write_csv(AUTO_REVIEW_PROMOTED_CSV, fieldnames, auto_promoted)
    write_csv(AUTO_REVIEW_REJECTED_CSV, fieldnames, auto_rejected)
    previous_fields, previous_duplicates = read_csv_if_exists(DUPLICATES_CSV)
    archived = {record_key(r): r for r in previous_duplicates + duplicates}
    write_csv(DUPLICATES_CSV, list(dict.fromkeys(previous_fields + fieldnames + ["duplicate_of"])), list(archived.values()))
    write_excel(relevant, review, rejected, fieldnames)

    report = {
        "generated": today,
        "input_total": len(rows),
        "kept_high_relevance": len(relevant),
        "review_records": len(review),
        "rejected_records": len(rejected),
        "latest_high_relevance": len(latest_relevant),
        "duplicates_merged": len(duplicates),
        "second_review": {
            "input_review_candidates": len(review) + len(auto_promoted) + len(auto_rejected),
            "auto_promoted_to_high_relevance": len(auto_promoted),
            "auto_rejected": len(auto_rejected),
            "remaining_manual_review": len(review),
        },
        "by_source_input": Counter(source_name(r) for r in rows),
        "by_source_kept": Counter(source_name(r) for r in relevant),
        "by_source_review": Counter(source_name(r) for r in review),
        "by_source_rejected": Counter(source_name(r) for r in rejected),
        "by_source_second_review_promoted": Counter(source_name(r) for r in auto_promoted),
        "by_source_second_review_rejected": Counter(source_name(r) for r in auto_rejected),
        "policy": {
            "master_records_csv": "solo alta pertinencia",
            "review_records_csv": "dudas reales que sobrevivieron a la segunda revisión automática",
            "rejected_records_csv": "descartes automáticos auditables",
            "auto_review_promoted_csv": "casos promovidos automáticamente desde revisión a alta pertinencia",
            "auto_review_rejected_csv": "casos descartados automáticamente en segunda revisión",
        },
    }
    # Convertir Counter a dict normal para JSON.
    for key in [
        "by_source_input", "by_source_kept", "by_source_review", "by_source_rejected",
        "by_source_second_review_promoted", "by_source_second_review_rejected",
    ]:
        report[key] = dict(report[key])

    REPORT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=== Relevance filter ===")
    print(f"Entrada total: {len(rows)}")
    print(f"Alta pertinencia: {len(relevant)}")
    print(f"Revisar: {len(review)}")
    print(f"Rechazados: {len(rejected)}")
    print(f"Segunda revisión - promovidos: {len(auto_promoted)}")
    print(f"Segunda revisión - descartados: {len(auto_rejected)}")
    print(f"Segunda revisión - dudas reales: {len(review)}")
    print(f"Alta pertinencia de hoy: {len(latest_relevant)}")
    print(f"Reporte: {REPORT_JSON}")


def apply_verified_corrections(rows):
    _, corrections = read_csv_if_exists(Path("config/verified_metadata_corrections.csv"))
    by_id = {r.get("record_id"): r for r in rows}
    changed = 0
    for correction in corrections:
        row = by_id.get(correction.get("record_id"))
        field = correction.get("field")
        if row is not None and field in {"doi", "title", "abstract", "pdf_url", "publication_year"} and correction.get("evidence_url"):
            value = correction.get("value", "")
            if row.get(field) != value:
                row[field] = value
                changed += 1
    return changed


def deduplicate_master() -> None:
    """Segunda pasada sobre el master ya curado. El enriquecimiento agrega DOI
    a registros de CONICET después del filtro y así aparecen duplicados con
    las versiones de OpenAlex que la primera pasada no podía ver."""
    fieldnames, rows = read_csv_if_exists(MASTER_CSV)
    if not rows:
        return
    corrections_applied = apply_verified_corrections(rows)
    # Recover useful keywords from archived source variants, including earlier merges.
    _, aliases = read_csv_if_exists(DUPLICATES_CSV)
    by_id = {r.get("record_id"): r for r in rows}
    for alias in aliases:
        target = by_id.get(alias.get("duplicate_of"))
        if target is None:
            continue
        before = target.get("keywords", "")
        merge_keywords(target, alias)
        if target.get("keywords", "") != before:
            corrections_applied += 1
    kept, duplicates = deduplicate(rows)
    if not duplicates and not corrections_applied:
        print("Sin duplicados nuevos tras el enriquecimiento.")
        return
    write_csv(MASTER_CSV, fieldnames, kept)
    kept_ids = {r.get("record_id") for r in kept}
    latest_fields, latest = read_csv_if_exists(LATEST_RELEVANT_CSV)
    write_csv(LATEST_RELEVANT_CSV, latest_fields or fieldnames, [r for r in latest if r.get("record_id") in kept_ids])
    dup_fields, previous = read_csv_if_exists(DUPLICATES_CSV)
    write_csv(DUPLICATES_CSV, dup_fields or fieldnames + ["duplicate_of"], previous + duplicates)
    _, review = read_csv_if_exists(REVIEW_CSV)
    _, rejected = read_csv_if_exists(REJECTED_CSV)
    write_excel(kept, review, rejected, fieldnames)
    if REPORT_JSON.exists():
        report = json.loads(REPORT_JSON.read_text(encoding="utf-8"))
        report["kept_high_relevance"] = len(kept)
        report["latest_high_relevance"] = sum(1 for r in latest if r.get("record_id") in kept_ids)
        report["duplicates_merged"] = report.get("duplicates_merged", 0) + len(duplicates)
        report["by_source_kept"] = dict(Counter(source_name(r) for r in kept))
        REPORT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Duplicados fusionados tras el enriquecimiento: {len(duplicates)}")


if __name__ == "__main__":
    if "--solo-duplicados" in sys.argv:
        deduplicate_master()
    else:
        main()
