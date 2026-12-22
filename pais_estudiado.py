"""País o países donde se sitúa cada investigación.

Es el lugar estudiado, no el país de los autores ni el de la revista. La evidencia se busca en este
orden y manda la primera que nombra algún país: revisión manual, título, resumen, palabras clave y,
por último, el texto completo si un país predomina con claridad. Si nada lo dice, queda sin países
y la página lo muestra como «General».

Los términos están en `config/paises.csv` (nombres, gentilicios, provincias, ciudades y siglas):
  término    sin acentos ni mayúsculas; `*` al final admite terminaciones (`chilen*`).
  =Término   exacto, con mayúsculas y acentos, para nombres que también son otra palabra (`=Pará`).
  ?término   lugar que existe en varios países: solo cuenta si no se nombra ningún país.
"""
import csv
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

CONFIG = Path(__file__).resolve().parent / "config" / "paises.csv"
GENERAL = "General"
# Texto completo: el país debe repetirse y reunir la mayoría de las menciones a países.
MIN_MENCIONES_TEXTO = 8
MIN_PROPORCION_TEXTO = 0.7
SALTEAR_INICIO_TEXTO = 1500  # carátula y filiación de los autores

# «Latino» o la lengua en que se escribe no son un lugar de estudio.
_RUIDO = re.compile(
    r"\b(?:lengua|lingua|idioma|language|literatura|literature)\s+(?:espanola|portuguesa|inglesa|francesa|italiana|alemana|chinese|turkish|indonesian|malay|greek|german|japanese)\b"
    r"|\b(?:spanish|english|portuguese|french|chinese|german|turkish|indonesian|arabic)[\s-]+(?:language|speaking|speakers?|version|translation|learners?|abstract|literature)\b"
    r"|\b(?:bahasa|islamic)\s+indonesia\b|\b(?:in|to|into)\s+(?:spanish|english|portuguese|french|turkish)\b(?!\s+(?:schools?|education))"
    r"|\b(?:revista|journal|editorial|universidad autonoma de|asociacion)\s+(?:\w+\s+){0,3}?(?:mexicana|colombiana|chilena|argentina|espanola|brasileira|peruana)\b"
    r"|\bflorida christian university\b"
    r"|\bcolegio\s+(?:de\s+)?(?:mexico|argentina|chile|colombia|ecuador|peru|espana|brasil)\b(?=\s*[,.]?\s+(?:de|en)\s)")
_RUIDO_EXACTO = re.compile(r"\bUS\s?\$|\bJava\s?[Ss]cript\b|\bJava\s+(?:programming|EE)\b|\bGeorgia Tech\b")
_REGIONES = [("América Latina", r"\b(?:america latina|latino\s?america\w*|latin america\w*|sudamerica\w*|south america\w*|america do sul)\b"),
             ("Iberoamérica", r"\b(?:iberoameric\w*|ibero-americ\w*)\b"), ("Centroamérica", r"\b(?:centroameric\w*|central america\w*)\b"),
             ("el Caribe", r"\b(?:caribe\w*|caribbean)\b"), ("Europa", r"\b(?:europa|europe|european\w*|europe[oa]s?)\b"),
             ("África", r"\b(?:africa|african[oa]?s?)\b"), ("Asia", r"\b(?:asia\w*|southeast asia\w*)\b"), ("Medio Oriente", r"\b(?:middle east\w*|medio oriente)\b")]
_REGIONES = [(nombre, re.compile(patron)) for nombre, patron in _REGIONES]
_COMPARA = re.compile(r"\bcompar\w+|\bcross[\s-](?:country|national|cultural)\b|\b(?:inter|trans|multi)na[ct]ional\w*|\b(?:countries|paises)\b")


def _sin_acentos(texto):
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def normalizar(texto):
    return _sin_acentos(re.sub(r"<[^>]+>", " ", str(texto or ""))).lower().replace("’", "'")


def _unir(terminos):
    """Un solo patrón, los más largos primero: «south africa» antes que «africa»."""
    if not terminos:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(sorted(terminos, key=len, reverse=True)) + r")(?!\w)")


@lru_cache(maxsize=1)
def tabla():
    paises, seguros, exactos, dudosos, prefijos = {}, {}, {}, {}, {}
    with open(CONFIG, encoding="utf-8-sig", newline="") as f:
        for fila in csv.DictReader(f):
            iso = fila["iso"].strip()
            paises[iso] = {"nombre": fila["pais"].strip(), "iberoamerica": bool(fila["iberoamerica"].strip())}
            for termino in filter(None, map(str.strip, fila["terminos"].split(";"))):
                destino, clave = (exactos, unicodedata.normalize("NFC", termino[1:])) if termino[0] == "=" else \
                                 (dudosos, normalizar(termino[1:])) if termino[0] == "?" else \
                                 (prefijos, normalizar(termino[:-1])) if termino[-1] == "*" else (seguros, normalizar(termino))
                if destino.setdefault(clave, iso) != iso:
                    raise ValueError(f"{CONFIG}: «{termino}» figura en {destino[clave]} y en {iso}")
    patron = _unir([re.escape(t) for t in seguros] + [re.escape(t) + r"\w*" for t in prefijos])
    return {"paises": paises, "seguros": seguros, "prefijos": sorted(prefijos.items(), key=lambda x: -len(x[0])), "exactos": exactos,
            "dudosos": dudosos, "patron": patron, "patron_exacto": _unir([re.escape(t) for t in exactos]),
            "patron_dudoso": _unir([re.escape(t) for t in dudosos])}


def contar_paises(texto, dudosos=False):
    """Counter {iso: menciones}. `dudosos`: mirar solo los lugares que existen en varios países."""
    t = tabla()
    original = unicodedata.normalize("NFC", _RUIDO_EXACTO.sub(" ", re.sub(r"<[^>]+>", " ", str(texto or ""))))
    normal = _RUIDO.sub(" | ", normalizar(original))
    cuenta = Counter()
    if dudosos:
        cuenta.update(t["dudosos"][m.group()] for m in t["patron_dudoso"].finditer(normal))
        return cuenta
    for m in t["patron"].finditer(normal):
        hallado = m.group()
        iso = t["seguros"].get(hallado) or next(iso for prefijo, iso in t["prefijos"] if hallado.startswith(prefijo))
        cuenta[iso] += 1
    # Un título todo en mayúsculas no permite distinguir «PARÁ» de «PARA» ni «US» de otra sigla.
    if not original.isupper():
        for m in t["patron_exacto"].finditer(original):
            cuenta[t["exactos"][m.group()]] += 1
    return cuenta


def _del_texto(texto):
    cuerpo = str(texto or "")[SALTEAR_INICIO_TEXTO:]
    fin = max((m.start() for m in re.finditer(r"\n\s*(?:references|referencias|bibliograf\w+|bibliography)\b", _sin_acentos(cuerpo).lower())), default=0)
    cuenta = contar_paises(cuerpo[:fin] if fin > len(cuerpo) * 0.4 else cuerpo)
    if not cuenta:
        return []
    iso, menciones = cuenta.most_common(1)[0]
    return [iso] if menciones >= MIN_MENCIONES_TEXTO and menciones / sum(cuenta.values()) >= MIN_PROPORCION_TEXTO else []


def detectar(titulo, resumen="", claves="", texto=""):
    """Devuelve (lista de códigos ISO, de dónde sale)."""
    del_titulo, del_resumen = contar_paises(titulo), contar_paises(resumen)
    if del_titulo:
        # Un estudio comparado suele nombrar en el título solo una parte de sus casos.
        if _COMPARA.search(normalizar(titulo)):
            del_titulo += del_resumen
        return list(del_titulo), "título"
    if del_resumen:
        return list(del_resumen), "resumen"
    if claves and (cuenta := contar_paises(claves)):
        return list(cuenta), "palabras clave"
    for fuente, contenido in (("título", titulo), ("resumen", resumen)):
        if cuenta := contar_paises(contenido, dudosos=True):
            return [cuenta.most_common(1)[0][0]], fuente
    if texto and (paises := _del_texto(texto)):
        return paises, "texto completo"
    junto = normalizar(f"{titulo} {resumen}")
    regiones = [nombre for nombre, patron in _REGIONES if patron.search(junto)]
    return [], f"nombra una región ({', '.join(regiones)}), no países" if regiones else "no nombra ningún país"


def nombres(codigos):
    paises = tabla()["paises"]
    return sorted((paises[c]["nombre"] for c in codigos), key=_sin_acentos)


def codigo(nombre):
    """ISO a partir del código o del nombre en castellano."""
    buscado = normalizar(nombre).strip()
    for iso, pais in tabla()["paises"].items():
        if buscado in (iso.lower(), normalizar(pais["nombre"])):
            return iso
    raise ValueError(f"«{nombre}» no figura en {CONFIG}")


def iberoamericanos():
    return sorted((p["nombre"] for p in tabla()["paises"].values() if p["iberoamerica"]), key=_sin_acentos)
