#!/usr/bin/env python3
"""Qué dice cada texto sobre su licencia y qué parte se publica en docs/.

«Acceso abierto» (is_oa) significa que se puede leer gratis, no que se pueda
volver a publicar. Este módulo busca en el propio texto la licencia declarada y,
si config/publicacion_textos.json lo pide, limita lo publicado a un extracto con
enlace a la fuente cuando no hay una licencia compatible.

La detección es automática y orientativa: no es asesoramiento legal.

Uso: python licencias_textos.py    # recuento de lo publicado; no escribe nada
"""
from __future__ import annotations

import csv
import gzip
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

CONFIG = Path("config/publicacion_textos.json")
MODOS = ("completo", "segun_licencia")
PREDETERMINADO = {
    "modo": "completo",
    "licencias_texto_completo": ["CC0", "CC-BY", "CC-BY-SA", "CC-BY-NC", "CC-BY-NC-SA"],
    "caracteres_extracto": 1000,
}

# Prefijos DOI de editoriales que por defecto conservan los derechos. MDPI,
# Frontiers, PLOS y similares quedan afuera: publican con licencia Creative Commons.
PREFIJOS_COMERCIALES = {
    "10.1016": "Elsevier", "10.1007": "Springer", "10.1057": "Palgrave", "10.1080": "Taylor & Francis",
    "10.4324": "Routledge", "10.1201": "CRC Press", "10.1177": "SAGE", "10.4135": "SAGE",
    "10.1108": "Emerald", "10.1111": "Wiley", "10.1002": "Wiley", "10.1093": "Oxford",
    "10.1017": "Cambridge", "10.1163": "Brill", "10.1515": "De Gruyter", "10.4018": "IGI Global",
}

_ATRIB = r"(?:attribution|atribuci\w*|atribuica\w*|reconocimiento|reconeixement|namensnennung)"
_NC = r"non[\s-]*commercial|no[\s-]*comercial|nao[\s-]*comercial"
_ND = r"no[\s-]*deriv\w*|sin[\s-]*(?:obra[\s-]*)?deriv\w*|sem[\s-]*deriv\w*"
_SA = r"share[\s-]*alike|compartir[\s-]*igual|compartilha\w*[\s-]*igual"
# Mención de la licencia con sus condiciones pegadas: enlace, sigla o nombre.
URL_CC = re.compile(r"creativecommons\s?\.\s?org\s?/\s?licen[sc]\w*\s?/\s?(by(?:\s?-\s?(?:nc|nd|sa))*)")
URL_CC0 = re.compile(r"creativecommons\s?\.\s?org\s?/\s?publicdomain|\bcc[\s-]?0\b|\bcc[\s-]?zero\b")
SIGLA_CC = re.compile(r"\bcc[\s:.-]{0,3}(by(?:[\s-]{0,3}(?:nc|nd|sa)\b)*)")
NOMBRE_CC = re.compile(rf"\b{_ATRIB}((?:[\s,:/&()-]|\band\b|\by\b|{_NC}|{_ND}|{_SA})*)")
CC = re.compile(r"creative\s?-?\s?commons|creativecommons")
CLAVE = re.compile(r"licen|open[\s-]?access|acceso abierto|acesso aberto|distribut|distribuid|creativecommons|copyright|©")
RESERVADOS = re.compile(
    r"all rights? (?:are )?reserved|derechos (?:estan )?reservados|direitos (?:sao )?reservados|"
    r"no part of this (?:publication|book|article|work)|prohibida (?:la|su) reproduccion|"
    r"protected by copyright|proibida a reproducao")
COMERCIAL = re.compile(
    r"(?:©|\(c\)|copyright)[^.]{0,60}\b(?:elsevier|springer|taylor\s?&\s?francis|informa uk|routledge|"
    r"sage publications|emerald (?:publishing|group)|wiley|oxford university press|"
    r"cambridge university press|igi global|palgrave)|journals-permissions|article reuse guidelines")
AVISO = re.compile(r"©|\(c\)\s?(?:19|20)\d\d|\bcopyright\b(?!\s?=)")


def normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c)).lower()
    texto = re.sub(r"[\u2010-\u2015\u2212\u00ad]", "-", texto)
    return re.sub(r"\s+", " ", texto)


def _nombre(condiciones: str) -> str:
    partes = [sigla for sigla in ("nc", "nd", "sa") if sigla in condiciones]
    # ND y SA no conviven en una misma licencia: ante la duda vale la restrictiva.
    if "nd" in partes and "sa" in partes:
        partes.remove("sa")
    return "-".join(["CC-BY", *(p.upper() for p in partes)])


def _condiciones(tramo: str) -> str:
    return " ".join(s for s, patron in (("nc", _NC), ("nd", _ND), ("sa", _SA)) if re.search(patron, tramo))


def _restriccion(licencia: str) -> int:
    return 4 * ("ND" in licencia) + 2 * ("NC" in licencia) + ("SA" in licencia)


def _menciones(t: str) -> list[str]:
    encontradas = [_nombre(re.sub(r"\s", "", m.group(1))) for m in URL_CC.finditer(t)]

    def declara(m: re.Match) -> bool:
        return bool(CLAVE.search(t[max(0, m.start() - 160):m.end() + 100]))

    encontradas += [_nombre(re.sub(r"\s", "", m.group(1))) for m in SIGLA_CC.finditer(t) if declara(m)]
    for m in NOMBRE_CC.finditer(t):
        antes = t[max(0, m.start() - 60):m.start()]
        # El extractor puede partir «Creative» y «Commons» entre dos columnas.
        if CC.search(antes) or re.search(r"\bcommons\W*$", antes) or (re.search(r"licen", antes) and _condiciones(m.group(1))):
            encontradas.append(_nombre(_condiciones(m.group(1))))
    encontradas += ["CC0" for m in URL_CC0.finditer(t) if declara(m)]
    return encontradas


def detectar(texto: str, doi: str = "") -> dict[str, str]:
    """{'categoria': cc | reservados | comercial | aviso | sin_senal, 'licencia': …}

    Con varias licencias mencionadas se queda con la más restrictiva. Un «todos
    los derechos reservados» junto a una licencia Creative Commons no la anula:
    es habitual en editoriales universitarias.
    """
    t = normalizar(texto)
    licencias = _menciones(t)
    if licencias:
        return {"categoria": "cc", "licencia": max(licencias, key=_restriccion)}
    if any(CLAVE.search(t[max(0, m.start() - 160):m.end() + 100]) for m in CC.finditer(t)):
        return {"categoria": "cc", "licencia": "CC sin especificar"}
    if RESERVADOS.search(t):
        return {"categoria": "reservados", "licencia": ""}
    prefijo = (doi or "").strip().lower().split("/", 1)[0]
    if prefijo in PREFIJOS_COMERCIALES or COMERCIAL.search(t):
        return {"categoria": "comercial", "licencia": ""}
    if AVISO.search(t):
        return {"categoria": "aviso", "licencia": ""}
    return {"categoria": "sin_senal", "licencia": ""}


def normalizar_licencia(valor: object) -> str:
    """Licencia de OpenAlex («cc-by-nc-nd», «public-domain») con los nombres de este módulo."""
    v = str(valor or "").strip().lower()
    if v in {"cc0", "public-domain", "cc-zero"}:
        return "CC0"
    return _nombre(v[5:]) if re.fullmatch(r"cc-by(-(nc|nd|sa))*", v) else ""


def leer_config(ruta: Path = CONFIG) -> dict:
    """Sin archivo de configuración rige el modo «completo»."""
    config = dict(PREDETERMINADO)
    if ruta.exists():
        config.update({k: v for k, v in json.loads(ruta.read_text(encoding="utf-8")).items() if k in config})
    if config["modo"] not in MODOS:
        raise SystemExit(f"{ruta}: modo «{config['modo']}» desconocido; usar {' o '.join(MODOS)}")
    return config


def permite_completo(texto: str, doi: str, licencia_registro: str, config: dict) -> bool:
    """La licencia declarada en el texto manda; la del registro solo vale si el texto calla."""
    if config["modo"] == "completo":
        return True
    hallado = detectar(texto, doi)
    licencia = hallado["licencia"]
    if licencia in ("", "CC sin especificar") and hallado["categoria"] != "reservados":
        licencia = normalizar_licencia(licencia_registro)
    return licencia in config["licencias_texto_completo"]


def extracto(texto: str, config: dict) -> str:
    """Primeros caracteres, cortados en un espacio."""
    limite = int(config["caracteres_extracto"])
    if len(texto) <= limite:
        return texto
    corte = texto[:limite]
    return (corte.rsplit(None, 1)[0] if re.search(r"\s", corte) else corte).rstrip() + " […]"


def licencias_del_maestro(ruta: Path = Path("data/master_records.csv")) -> dict[str, str]:
    if not ruta.exists():
        return {}
    csv.field_size_limit(250_000_000)
    with ruta.open(encoding="utf-8-sig", newline="", errors="replace") as f:
        return {r["doi"].strip().lower(): r.get("license") or "" for r in csv.DictReader(f) if r.get("doi")}


def main() -> None:
    licencias = licencias_del_maestro()
    config = {**leer_config(), "modo": "segun_licencia"}
    textos = {}
    with gzip.open("data/corpus.csv.gz", "rt", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            doi = (r.get("doi") or "").strip().lower()
            if doi in licencias and r.get("status") == "ok" and len(r.get("texto") or "") >= 120:
                textos[doi] = r["texto"]
    recuento: Counter = Counter()
    completos = 0
    for doi, texto in textos.items():
        hallado = detectar(texto, doi)
        recuento[hallado["licencia"] or hallado["categoria"]] += 1
        completos += permite_completo(texto, doi, licencias[doi], config)
    print(f"Textos publicados: {len(textos)}")
    for nombre, n in recuento.most_common():
        print(f"  {nombre}: {n}")
    print(f"Con «segun_licencia» quedarían completos {completos} y como extracto {len(textos) - completos}.")


if __name__ == "__main__":
    main()
