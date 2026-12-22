"""Nivel educativo que estudia cada trabajo.

Valores: Inicial, Primaria, Secundaria, Superior, Multinivel (combina dos o más) y General
(el trabajo no distingue niveles). La evidencia se busca en este orden y manda la primera que
nombra algún nivel: revisión manual, título, resumen. Si falta el resumen se usa el comienzo del
texto completo; el resto no se mira, porque allí los niveles suelen aparecer en citas ajenas.

Las mismas palabras nombran tramos distintos según el país («educación básica» es la primaria en
Chile y la secundaria baja en Guatemala). Por eso primero se identifica el país estudiado
(`pais_estudiado.py`) y sus términos se traducen con `POR_PAIS`. Sin país, o con países de
sistemas distintos, un término ambiguo no cuenta. «K-12» y «escolar» nunca distinguen un nivel.
"""
import csv
import re
import unicodedata
from collections import Counter
from pathlib import Path

import pais_estudiado

NIVELES = ("Inicial", "Primaria", "Secundaria", "Superior", "Multinivel", "General")
REVISIONES = Path("config/revisiones_nivel_y_pais.csv")
RESUMEN_MINIMO = 80
COMIENZO_DEL_TEXTO = 3000

_ESCUELA_ES = (r"(?:educacion|educativ[oa]s?|ensenanza|escuelas?|colegios?|centros?|instituci\w+|institutos?|nivel(?:es)?|"
               r"docentes?|maestr[oa]s?|profesor(?:es|as?)?|director(?:es|as?)?|directiv[oa]s?|estudiantes?|alumn[oa]s?|"
               r"educacao|ensino|escolas?|professor(?:es|as?)?|diretor(?:es|as?)?|gestor(?:es|as?)?|planteles?)")
_ESCUELA_EN = (r"(?:schools?|education|principals?|headteachers?|heads?|teachers?|headmasters?|students?|pupils|"
               r"grades?|leaders?|leadership|schooling|sector|levels?|phases?|stages?|settings?|institutions?|classrooms?)")
# Hasta tres palabras intermedias sin salir de la frase: «escuelas públicas de nivel primario y secundario».
_HUECO = r"(?:[\s,/-]+(?!data\b|sources?\b|datos\b|fuentes?\b|dados\b|fontes?\b)\w+){0,4}?[\s,/-]+"

# En inglés «primary» y «secondary» son adjetivos comunes («primary factors affecting principals»).
_HUECO_EN = r"(?:[\s,/&-]+(?:and|or|to|public|private|state|government|rural|urban|national|lower|upper|middle|junior|senior|high|primary|secondary|elementary|school|post|special|boarding|islamic|catholic|vocational|tertiary)\b){0,5}[\s,/&-]+"

# Aquí «básica» sí nombra un tramo, porque se la distingue del siguiente.
_BASICA_Y_MEDIA = r"\bbasica\s+[ye]\s+(?:de\s+)?media\b"
_BASICO_Y_SECUNDARIO = r"\bbasic[oa]\s+[ye]\s+(?:de\s+)?(?:do\s+)?secundari[oa]\b"

_PATRONES = {
    "Inicial": [
        r"\b(?:educacion|escuelas?|nivel|docentes?|maestras?|ensenanza)\s+(?:de\s+|del\s+)?(?:nivel\s+)?(?:inicial(?:es)?|infantil(?:es)?|parvularia)\b",
        r"\b(?:educacao|escolas?|ensino)\s+(?:de\s+)?infantil\b", r"\bpre-?\s?escol(?:ar(?:es)?|as?)\b", r"\bpreescolar(?:es)?\b",
        r"\bjardin(?:es)?\s+(?:de\s+(?:infantes|infancia|ninos)|infantil(?:es)?)\b", r"\bjardim\s+de\s+infancia\b", r"\bcreches?\b",
        r"\bkindergartens?\b", r"\bpre-?\s?schools?\b", r"\bearly\s+(?:childhood|years)\b", r"\bnursery\s+schools?\b",
        r"\bpre-?k\b", r"\becole\s+maternelle\b", r"\braudhatul\s+athfal\b", r"\bpaud\b", r"\bprimaria\s+e\s+infantil\b", r"\banaokul\w*", r"\bokul\s?oncesi\b"],
    "Primaria": [
        rf"\b{_ESCUELA_ES}{_HUECO}primari[oa]s?\b", r"\b(?:en|de|la)\s+primaria\b(?!\s+(?:importancia|funcion))",
        rf"\bprimary{_HUECO_EN}{_ESCUELA_EN}\b", r"\belementary\b", r"\banos\s+iniciais\b", _BASICA_Y_MEDIA, _BASICO_Y_SECUNDARIO,
        r"\bescola\s+primaria\b", r"\becoles?\s+(?:primaires?|elementaires?)\b", r"\bsekolah\s+dasar\b", r"\bibtidaiyah\b", r"\bilkokul\w*",
        r"\bprimary\s*(?:/|and|or|&)\s*secondary\b"],
    "Secundaria": [
        rf"\b{_ESCUELA_ES}{_HUECO}secundari[oa]s?\b", r"\b(?:en|de|la)\s+secundaria\b",
        rf"\bsecondary{_HUECO_EN}{_ESCUELA_EN}\b", r"\b(?:junior|senior)\s+(?:high|secondary)\b",
        r"\bhigh[\s-]?schools?\b", r"\bmiddle[\s-](?:schools?|grades?|level)\b", r"\bensino\s+medio\b", r"\banos\s+finais\b",
        r"\b(?:educacion|ensenanza|escuelas?)\s+medias?\b", r"\b(?:educacion|ensenanza|escuelas?|profesional|tecnic[oa]|educacao)\s+(?:de\s+|del\s+)?nivel\s+medio\b",
        _BASICA_Y_MEDIA, r"\banos\s+iniciais\s+e\s+(?:anos\s+)?finais\b", r"\bmedia\s+superior\b", r"\bbachilleratos?\b", r"\bpreparatorias?\b(?=\s+(?:publicas?|oficial|de)|[.,;])",
        r"\bliceos?\b", r"\bliceus?\b", r"\blycees?\b", r"\btecnico[\s-]profesional(?:es)?\b", r"\bescuelas?\s+tecnicas?\b", r"\bescolas?\s+tecnicas?\b",
        r"\bvocational\s+(?:high|secondary)\b", r"\bvocational\s+schools?\b", r"\bsekolah\s+menengah\b", r"\btsanawiyah\b", r"\baliyah\b", r"\bortaokul\w*", r"\blise(?:ler\w*|si|lerde)?\b", r"\bsm[kp]\b", r"\bsma\s*(?:n\b|negeri\b)",
        r"\bprimary\s*(?:/|and|or|&)\s*secondary\b"],
    "Superior": [
        r"\b(?:educacion|ensenanza|educacao|ensino)\s+superior\b", r"\bhigher\s+education\b", r"\buniversidad(?:es)?\b", r"\buniversidades?\b",
        r"\buniversit(?:y|ies)\b", r"\bcolleges\b", r"\binstitutos?\s+(?:superior(?:es)?|de\s+formacion\s+docente)\b"],
}
_REGEX = {nivel: re.compile("|".join(f"(?:{p})" for p in patrones)) for nivel, patrones in _PATRONES.items()}
_FUNDAMENTAL = re.compile(r"\bensino\s+fundamental\b")
_FUNDAMENTAL_TRAMO = re.compile(r"\banos\s+(?:iniciais|finais)\b|\bfundamental\s+(?:i{1,2}|[12])\b")
_FUND_I, _FUND_II = re.compile(r"\bfundamental\s+(?:i|1)\b"), re.compile(r"\bfundamental\s+(?:ii|2)\b")
# Preescolar no es «escolar», y estas frases usan las mismas palabras con otro sentido.
_RUIDO = re.compile(r"\b(?:atencion|atencao)\s+primaria\b|\bprimary\s+(?:health\s*care|care|aims?|goals?|objectives?|purposes?|focus|data|sources?|reasons?|roles?|responsib\w+)\b"
                    r"|\bsecondary\s+(?:data|sources?|analys[ie]s|literature|research|documents?)\b"
                    r"|\b(?:fuentes?|datos?|fontes?|dados?|analisis|analise|informacion)\s+(?:primari|secundari)[oa]s?(?:\s+[yeo]\s+secundari[oa]s?)?\b"
                    r"|\belementary\s+and\s+secondary\s+education\s+act\b|\bposgrado\b|\bformacion\s+inicial\b")
_ESCOLAR = re.compile(r"\b(?:escuelas?|escolar(?:es)?|escolas?|schools?|k-12|principalship)\b")


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", re.sub(r"<[^>]+>", " ", str(texto or "")))
    return "".join(c for c in texto if not unicodedata.combining(c)).lower()


# ── Equivalencias ─────────────────────────────────────────────────────────────
# Cada regla cambia un término por su equivalente reconocible antes de contar.
_I, _P, _S = " educacion infantil ", " escuela primaria ", " escuela secundaria "
_BASICA = r"\b(?:(?:educacion|ensenanza|escuelas?|nivel|centros?\s+de\s+educacion)\s+(?:general\s+|escolar\s+)?basic[oa]s?|basica\s+general|egb|eeb|basic\s+(?:general\s+)?(?:education|schools?)|ensino\s+basico|escolas?\s+basicas?)\b(?!\s+(?:especial|alternativa))"
_CICLO = r"\s+ciclos?\s+(?:(?:de|da|do|del|en)\s+)?(?:la\s+)?(?:educacion|ensenanza|ensino|escuela)?\s*(?:general\s+|escolar\s+)?(?:basic[oa]|egb|eeb)\b"

COMUNES = [
    (r"\b(?:post|pos)-?\s?primary\b(?:\s+(?:schools?|education))?", _S),
    (r"\bpre-?\s?primar(?:y|i[oa]s?)\b(?:\s+(?:schools?|education))?|\b(?:educacion\s+|nivel\s+)?pre-?\s?basica\b", _I),
    (r"\b(?:tercer|iii|3er|3[.\s]?[oº]?)" + _CICLO + r"|\b(?:7|septimo|setimo)[o°]?\s+(?:a|al|y)\s+(?:9|noveno)[o°]?\s+(?:grados?|anos?)\b", _S),
    (r"\b(?:primer|segundo|i|ii|1er|1[.\s]?[oº]?|2do|2[.\s]?[oº]?)(?:\s+[ye]\s+(?:segundo|ii|2[.\s]?[oº]?))?" + _CICLO, _P),
    (r"\b1[o°]?\s+(?:ao|a)\s+5[o°]?\s+anos?\b", " anos iniciais "), (r"\b6[o°]?\s+(?:ao|a)\s+9[o°]?\s+anos?\b", " anos finais "),
    (r"\bbasica\s+(primaria|secundaria)\b", r" educacion \1 "),
    (r"\b(primaria|secundaria)\s+(?:basica|comunitaria)\b", r" educacion \1 "),
    (r"\b(?:emei|cmei|cemei)s?\b", _I), (r"\bemefs?\b", " ensino fundamental "), (r"\bceips?\b", _I + _P),
    (r"\b(?:telesecundarias?|telebachilleratos?|conalep|cecyte[ms]?|cbtis|polimodal|bachillerato\s+general\s+unificado)\b", _S),
    (r"\beducacion\s+diversificada\b|\bciclo\s+diversificado\b|\bsixth[\s-]form\b|\bcourses?\s+a-levels?\b", _S),
    (r"\b(?:grades?\s+)?k\s?-\s?[56]\b", _P), (r"\bgrades?\s+(?:9|nine)\s?(?:-|to|through)\s?(?:12|twelve)\b", _S), (r"\bk\s?-\s?8\b", _P + _S),
]
# Qué abarca «educación básica» en cada sistema. Fuentes: SITEAL-UNESCO, Panorama de educación
# básica (2019); Eurydice (Portugal); leyes generales de educación. En Brasil, Perú, Venezuela y
# Nicaragua cubre toda la escolaridad, así que no distingue un nivel y no figura.
BASICA = {
    "CL": _P, "DO": _P, "GT": _S,
    **{iso: _P + _S for iso in ("CO", "CR", "EC", "SV", "HN", "PY", "PT", "AR", "UY", "ES")},
    **{iso: _I + _P + _S for iso in ("MX", "PA", "GH")},
}
_ESCUELA_UNICA = [(r"\b(?:comprehensive|compulsory|basic)\s+schools?\b", _P + _S)]
POR_PAIS = {
    "EC": [(r"\bbasica\s+superior\b", _S), (r"\bbasica\s+(?:elemental|media)\b", _P), (r"\b(?:octavo|noveno|decimo)\s+(?:ano|grado)\b", _S)],
    "CL": [(r"\b(?:[1-8][o°]?|primer[oa]?|segundo|tercer[oa]?|cuarto|quinto|sexto|septimo|octavo)\s+(?:ano\s+)?basico\b", _P)],
    "GT": [(r"\bciclo\s+basico\b|\bnivel\s+basico\b|\bdiversificado\b", _S)],
    "AR": [(r"\bciclo\s+(?:basico|orientado)\b|\bel\s+secundario\b|\bnivel\s+medio\b", _S)],
    "UY": [(r"\bciclo\s+basico\b|\bnivel\s+medio\b|\butu\b", _S)],
    "PA": [(r"\bpre-?\s?media\b", _S)],
    "CU": [(r"\bpreuniversitari[oa]s?\b", _S)],
    "PR": [(r"\b(?:escuelas?|nivel)\s+(?:superior(?:es)?|intermedi[oa]s?)\b", _S), (r"\b(?:escuelas?|nivel)\s+elemental(?:es)?\b", _P)],
    "ES": [(r"\bies\b", _S)],
    "KE": [(r"\bjunior\s+schools?\b", _S)],
    **{iso: _ESCUELA_UNICA for iso in ("FI", "SE", "NO", "DK", "IS", "EE")},
}
COMUNES = [(re.compile(a), b) for a, b in COMUNES]
POR_PAIS = {iso: [(re.compile(a), b) for a, b in reglas] for iso, reglas in POR_PAIS.items()}
_BASICA = re.compile(_BASICA)
# «Básica y bachillerato», «inicial y básica»: al lado de otro nivel, «básica» nombra un tramo.
_Y_MEDIA = re.compile(r"\bbasica(?:\s*,\s*|\s+[ye]\s+|\s*/\s*)(?:(?:de|la|educacion|ensenanza)\s+)*media\b")
_OTRO = r"(?:bachillerato|media|secundari[oa]s?|inicial|infantil|preescolar|parvularia|medio)"
_COORDINADA = re.compile(rf"\bbasic[oa]\b(?=(?:\s*,\s*|\s+[ye]\s+|\s*/\s*)(?:(?:de|la|el|do|educacion|ensenanza|ensino|nivel)\s+)*{_OTRO}\b)"
                         rf"|(?<=\b)(?P<antes>{_OTRO}(?:\s*,\s*|\s+[ye]\s+|\s*/\s*)(?:(?:de|la|educacion|ensenanza|nivel|general)\s+)*)basica\b")


def _comun(valores):
    """El valor compartido por todos los países, o nada si difieren: el término queda ambiguo."""
    valores = list(valores)
    return valores[0] if valores and all(v == valores[0] for v in valores) else None


def traducir(texto, paises=(), abarcadores=False):
    """Reemplaza los términos propios de un sistema educativo por su equivalente común.

    Donde «básica» reúne varios niveles es un término abarcador: solo se traduce si se pide, cuando
    el trabajo no nombra ningún nivel concreto."""
    basica = _comun(BASICA.get(iso) for iso in paises)
    if basica not in (None, _P, _S) and not abarcadores:
        basica = None
    texto = _Y_MEDIA.sub(_P + _S, texto)
    texto = _COORDINADA.sub(lambda m: (m["antes"] or "") + (basica or _P), texto)
    for regex, equivalente in (_comun(POR_PAIS.get(iso) for iso in paises) or []) + COMUNES + ([(_BASICA, basica)] if basica else []):
        texto = regex.sub(equivalente, texto)
    return texto


def contar_niveles(texto, superior=False):
    """Menciones de cada nivel. Superior solo se mira donde define el objeto (el título) y nunca
    cuando el título habla de la escuela: «universidad-escuela» suele ser formación de directivos."""
    texto = _RUIDO.sub(" | ", texto)
    superior = superior and not _ESCOLAR.search(texto)
    cuenta = Counter()
    for nivel, regex in _REGEX.items():
        if nivel == "Superior" and not superior:
            continue
        cuenta[nivel] = sum(1 for _ in regex.finditer(texto))
    cuenta["Primaria"] += len(_FUND_I.findall(texto))
    cuenta["Secundaria"] += len(_FUND_II.findall(texto))
    fundamental = len(_FUNDAMENTAL.findall(texto))
    if fundamental and not _FUNDAMENTAL_TRAMO.search(texto):
        cuenta["Primaria"] += fundamental
        cuenta["Secundaria"] += fundamental
    return +cuenta


def _resolver(niveles):
    niveles = [n for n in NIVELES if n in niveles]
    return niveles[0] if len(niveles) == 1 else "Multinivel" if niveles else ""


def leer_revisiones(path=REVISIONES):
    """{record_id: {"nivel": ..., "paises": [ISO] o None}}. Lo que se deja vacío sigue siendo automático."""
    if not Path(path).exists():
        return {}
    revisiones = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for fila in csv.DictReader(f):
            clave, nivel, paises = ((fila.get(c) or "").strip() for c in ("record_id", "nivel", "paises"))
            if not clave:
                continue
            if nivel and nivel.capitalize() not in NIVELES:
                raise ValueError(f"{path}: «{nivel}» no es un nivel. Usar uno de: {', '.join(NIVELES)}")
            lista = [p.strip() for p in paises.split(";") if p.strip()]
            general = [p.casefold() for p in lista] == [pais_estudiado.GENERAL.casefold()]
            revisiones[clave] = {"nivel": nivel.capitalize(), "paises": [] if general else [pais_estudiado.codigo(p) for p in lista] if lista else None}
    return revisiones


def clasificar(titulo, resumen="", texto="", revision="", paises=()):
    """Devuelve (nivel, niveles nombrados, de dónde sale)."""
    if revision:
        return revision, [], "revisión manual"
    cuerpo = ("resumen", resumen) if len(resumen or "") >= RESUMEN_MINIMO else ("comienzo del texto", (texto or "")[:COMIENZO_DEL_TEXTO])
    for abarcadores, (fuente, contenido) in ((a, c) for a in (False, True) for c in (("título", titulo), cuerpo)):
        if "ES" in paises and not str(contenido or "").isupper():
            contenido = re.sub(r"\bESO\b", "educación secundaria", str(contenido or ""))
        niveles = set(contar_niveles(traducir(normalizar(contenido), paises, abarcadores), superior=fuente == "título"))
        if niveles:
            return _resolver(niveles), [n for n in NIVELES if n in niveles], fuente
    return "General", [], "no distingue niveles" if cuerpo[1] else "sin resumen ni texto para comprobarlo"


def clasificar_registros(registros, corpus=(), revisiones=None):
    """{record_id: nivel y países estudiados} para todo el catálogo."""
    revisiones = leer_revisiones() if revisiones is None else revisiones
    textos = {(fila.get("doi") or "").strip().lower(): fila.get("texto") or "" for fila in corpus if fila.get("doi")}
    resultado = {}
    for fila in registros:
        clave = (fila.get("record_id") or "").strip()
        texto, revision = textos.get((fila.get("doi") or "").strip().lower(), ""), revisiones.get(clave, {})
        if revision.get("paises") is not None:
            paises, pais_segun = revision["paises"], "revisión manual"
        else:
            paises, pais_segun = pais_estudiado.detectar(fila.get("title"), fila.get("abstract"), fila.get("keywords"), texto)
        nivel, niveles, segun = clasificar(fila.get("title"), fila.get("abstract"), texto, revision.get("nivel", ""), paises)
        resultado[clave] = {"nivel": nivel, "niveles": niveles if nivel == "Multinivel" else [], "nivel_segun": segun,
                            "paises": pais_estudiado.nombres(paises), "pais_segun": pais_segun}
    return resultado
