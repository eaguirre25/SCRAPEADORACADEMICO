"""Segunda capa de la red de documentos: semejanza de contenido (título + resumen).

Complementa a keyword_network.py, no la modifica. Cada documento se compara por
el vocabulario específico de su título y resumen (TF-IDF, coseno) y dos documentos
se enlazan solo si cada uno está entre los k más parecidos del otro, superan un
umbral y comparten un mínimo de palabras. Nadie recibe un enlace por no tener
ninguno: los aislados se informan.

Límite central: TF-IDF compara palabras, así que casi no une textos en idiomas
distintos. Para eso existe la vía opcional de embeddings multilingües
(find_cached_embeddings), que usa los que ya calcula topic_modeling/embeddings.py.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy import sparse

from apa_citation import detect_language
from topic_modeling.text_cleaning import clean_for_vectorizer, strip_repository_header

K = 5
THRESHOLD = 0.20
EMBEDDING_THRESHOLD = 0.70  # mismo valor que la red argentina (README)
MIN_SHARED_WORDS = 2
MAX_LANGUAGE_DF = 0.12
TITLE_WEIGHT = 2
REPEATED_SENTENCE_MIN = 3
DUPLICATE_COSINE = 0.90
DUPLICATE_LABEL = "posible versión repetida del mismo trabajo"
EMBEDDING_LABEL = "afinidad semántica (embeddings)"

_STOP = """
a about above across after against all also although am among an and any are as at be became because been before being
between both but by can could did do does doing down during each either especially etc even every few for from further
had has have having he her here hers him his how however i if in into is it its itself just may me might more moreover
most much must my nor not now of off often on once one only onto or other our ours out over own per rather same she
should since so some such than that the their them then there therefore these they this those through throughout thus
to too toward towards two three four five under until up upon us use used using very via was we were what when where
whether which while who whom whose why will with within without would yet you your first second third new many less
ao aos aquel aquela aquele aquello aqui as assim asi aun aunque ante antes bajo cada como con contra cual cuales cuando
cuanto da das de del desde deste desta desse dessa destes destas dentro do dos donde dois duas durante e ela elas ele
eles el ella ellas ello ellos em en entre era eram es esa esas ese eso esos essa essas esse esses esta estas estar estan
este esto estos estao foi foram fue fueron fueram ha han hacia hasta hay isso isto la las le les lo los mais mas mediante
mesma mesmo mesmos mi misma mismas mismo mismos muito muy na nas nao nem ni no nos nossa nuestra nuestro o os ou otra
otras otro otros outra outras outro outros para pela pelas pelo pelos pero pois por porque primer primera primeira
primeiro puede pueden pode podem poder qual quais quando que quem quien quienes se segun segunda segundo seja sem sea
sean ser sera seu seus si sido sin sino sob sobre son sua suas su sus tal tales tambem tambien tan tanto te tem tener
tiene tienen ter toda todas todo todos traves tras tres tu ultimo ultimos um uma umas una unas uno unos un vez y ya
dan yang untuk dengan pada dari dalam ini itu adalah oleh sebagai di ke tidak dapat akan bahwa atau secara yaitu
bir ve bu ile icin olarak gibi daha olan okul egitim ogretmen mudur milli
et des du est une dans pour sur par les aux
"""
# Vocabulario común a todo el campo: describe el corpus entero, no a un documento.
_FIELD = """
school schools schooling schoolwide education educational educative educator educators leader leaders leadership lead leading led
management manage managing manager managers managerial administration administrator administrators administrative
principal principals principalship head heads headteacher headteachers headmaster headmasters teacher teachers teaching
teach student students learning learn learner learners classroom institution institutions institutional
escuela escuelas escolar escolares educacion educativa educativas educativo educativos educar liderazgo liderazgos lider
lideres liderar gestion gestiones gestionar gestor gestores gestora gestoras direccion directivo directivos directiva
directivas director directora directores directoras administracion administrar administrativa administrativo
administrativas administrativos docente docentes docencia profesor profesores profesora profesoras maestro maestros
ensenanza aprendizaje aprendizajes aprender estudiante estudiantes estudiantil alumno alumnos alumnado institucion
instituciones institucional institucionales colegio colegios aula aulas unidad unidades
escola escolas educacao educacional educacionais educativos gestao direcao diretor diretores diretora diretoras
lideranca liderancas administracao professores professoras ensino aprendizagem aluno alunos alunas estudantes
instituicao instituicoes institucionais unidade
sekolah pendidikan kepala guru siswa pembelajaran manajemen kepemimpinan belajar
"""
# Fórmulas de resumen y vocabulario de método: aparecen en tesis de cualquier tema.
_ACADEMIC = """
ugel local locales publica publicas publico publicos privada privadas privado privados public private san santa santo
muestreo recoleccion recolectar informacion alfa fiabilidad altamente correlacionadas escala medicion juicio expertos
estableció establecer debido valor parte mejor existencia existente anterior aporta elementos identifican identificar
sistematica sistematico sistematicas systematic prisma booleanos operadores criterios exclusion scopus
reporting items preferred meta synthesis scoping narrative cross sectional phenomenological combined aspects sources
activities improving enhance enhancing highlights solutions thesis bachelor specific tesis relevancia relevante busca
pseudo cuadrado chi ricardo palma cesar vallejo universidad university revista revistas indexadas scielo dialnet
redalyc latindex google academico scholar base bases modern problems particular attention received
finalmente ademas embora forma formas anos ano year years presenta presentan propone proposta propuesta propuestas
national international global world local context contexts contextual respectively adopted null hypothesis hypotheses
secondary exploring exploratory guided determine perspective perspectives major current field recent recently focus
focused through journal reimagining rethinking nacional internacional internacionales mundial contexto contextos
actual actuales campo buscar desarrollar finalidad fundamentada autores documento documentos desafio desafios reto retos
challenge challenges desenvolver desarrollo development developing primaria secundaria fundamental basica regular
abstract resumen resumo introduction introduccion introducao keywords palabras palavras clave chave purpose aim aims
aimed objective objectives goal goals study studies paper article chapter book research researcher researchers
investigation investigate investigated examine examined examines explore explored explores analyze analyzed analyse
analysed analysis analyses method methods methodology methodological approach approaches design result results finding
findings conclusion conclusions conclude concluded discussion implication implications limitation originality value
data collected collection sample sampling participant participants interview interviews interviewed questionnaire
questionnaires survey surveys respondent respondents semi structured quantitative qualitative descriptive correlational
correlation statistical statistically significance significant significantly coefficient regression variable variables
relationship relation relationships effect effects impact influence influences factor factors level levels high low
based show shows showed shown reveal revealed reveals indicate indicated indicates suggest suggests suggested found
find provide provides provided present presents presented important importance role key different various well literature
review theory theoretical framework model models question questions evidence case qualitatively order need needs
conducted total number positive negative higher lower scale test reliability validity population instrument instruments
objetivo objetivos general generales especifico especificos estudio estudios articulo capitulo libro investigacion
investigaciones trabajo analisis analizar analizo analiza determinar determino conocer describir metodo metodos
metodologia metodologico metodologica enfoque enfoques diseno resultado resultados hallazgos conclusion conclusiones
concluye concluyo datos muestra muestral poblacion participantes entrevista entrevistas encuesta encuestas cuestionario
cuestionarios semiestructurada semiestructuradas cuantitativo cuantitativa cualitativo cualitativa descriptivo
descriptiva correlacional correlacion experimental transversal estadistico estadistica significativa significativo
significativamente coeficiente variable variables relacion relaciones influencia impacto efecto factor factores nivel
niveles alto bajo medio tipo realizo realizado realizada utilizo utilizando aplico aplicacion permite permitio
evidencia evidencian evidenciar muestran mostraron encontro existe teorico teorica marco modelo revision literatura
importancia importante diferentes diversos partir forma manera necesidad presente rol papel instrumento instrumentos
tecnica tecnicas spearman pearson cronbach rho sig spss likert confiabilidad validez hipotesis mejorar mejora mayor
menor siendo asimismo embargo traves base caso casos proceso procesos process processes
estudo estudos artigo livro pesquisa pesquisas analise analisar metodologico abordagem dados entrevistas questionario
questionarios resultados conclusao conclui qualitativa quantitativa bibliografica documental papel importancia processo
relacao relacoes necessidade presente objetivo revisao teorico teorica buscou trata acerca partir
penelitian hasil metode data analisis menunjukkan
analytical analytics analitico analitica findings survei wawancara
"""
# Nombran dónde se hizo el estudio, no de qué trata: por sí solos enlazarían por país.
_PLACES = """
argentina argentino argentinos argentinas bolivia brasil brazil brazilian brasileiro brasileira brasileiros brasileiras
chile chileno chilena chilenos chilenas chilean colombia colombiano colombiana colombianos colombianas colombian
costa rica cuba cubana cubano ecuador ecuatoriano ecuatoriana ecuatorianos ecuatorianas ecuadorian mexico mexicano
mexicana mexicanos mexicanas mexican panama paraguay peru peruano peruana peruanos peruanas peruvian lima uruguay
venezuela venezolano venezolana dominicana dominicano espana espanol espanola spain spanish portugal portuguese
nigeria nigerian ghana ghanaian kenya kenyan tanzania uganda ethiopia ethiopian zimbabwe namibia africa african
south north east west central indonesia indonesian malaysia malaysian philippines philippine philippin filipino thailand thai
vietnam vietnamese singapore china chinese hong kong taiwan japan japanese korea korean india indian pakistan
bangladesh nepal iran iranian iraq oman omani saudi arabia qatar emirates uae kuwait jordan lebanon israel israeli
turkey turkish turkiye greece greek cyprus italy italian france french germany german sweden swedish norway norwegian
finland finnish denmark danish england english ireland irish scotland australia australian zealand canada canadian
america american americano americana latinoamerica latina latin united states kingdom usa europe european europa
city slovak slovakia pakistani
state province region district districts provincia distrito ciudad municipio municipios departamento estado cidade
"""
# Solo alfabeto latino: sin listas de palabras vacías para árabe o persa, los enlaces
# saldrían de sus artículos y preposiciones.
_TOKEN = re.compile(r"[a-zà-öø-ÿāēīōūăğışșțžščřćńłęą]{3,}", re.I)
_HEADER = re.compile(
    r"^\W*(?:abstract|resumen|resumo|summary|purpose|objetivo|background|introduction|introducci[oó]n)\b[\s:.\-–—]*", re.I)
_TAG = re.compile(r"<[^>]{1,80}>")
# Fichas de congreso y avisos de repositorio que OpenAlex guarda como si fueran resumen.
_RECORD_NOTICE = re.compile(
    r"appears in:.{0,80}proceedings\s*publication year.*|in citing or referring to this thesis.*", re.I | re.S)
_SENTENCE = re.compile(r"(?<=[.!?;])\s*|\n+")


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def stem(word: str) -> str:
    """Pliega plurales es/en/pt y tildes; no es una lematización."""
    word = strip_accents(word.casefold())
    if len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    if len(word) > 4 and word.endswith("e"):
        word = word[:-1]
    return word


STOP = frozenset(stem(w) for w in _STOP.split()) | frozenset(_STOP.split())
FIELD = frozenset(stem(w) for w in (_FIELD + _ACADEMIC + _PLACES).split())


def _sentence_key(sentence):
    return re.sub(r"[\W\d_]+", " ", sentence.casefold()).strip()


def document_texts(records):
    """(título, resumen) limpios. Una oración idéntica en varios títulos distintos (la
    descripción del libro repetida en cada capítulo, avisos de repositorio) no dice nada
    de cada documento: se omite."""
    abstracts, titles_by_sentence = [], defaultdict(set)
    for r in records:
        title = str(r.get("title") or "")
        abstract = strip_repository_header(str(r.get("abstract") or "").strip(), title)
        sentences = [(s, _sentence_key(s)) for s in _SENTENCE.split(_RECORD_NOTICE.sub(" ", _TAG.sub(" ", abstract))) if s]
        for _, key in sentences:
            if key.count(" ") >= 2:
                titles_by_sentence[key].add(_title_key(r))
        abstracts.append((title, sentences))
    texts, affected = [], 0
    for title, sentences in abstracts:
        kept = [s for s, key in sentences if len(titles_by_sentence.get(key, ())) < REPEATED_SENTENCE_MIN]
        affected += len(kept) < len(sentences)
        texts.append((clean_for_vectorizer(_TAG.sub(" ", title))[0],
                      clean_for_vectorizer(_HEADER.sub("", " ".join(kept)))[0]))
    return texts, affected


def _title_key(record):
    return " ".join(_TOKEN.findall(strip_accents(str(record.get("title") or "").casefold())))


def _terms(text, surfaces):
    """Unigramas y bigramas de palabras contiguas que sobreviven a la limpieza."""
    out, previous = [], None
    for raw in _TOKEN.findall(text):
        key = stem(raw)
        if len(key) < 3 or key in STOP or key in FIELD:
            previous = None
            continue
        surfaces[key][raw] += 1
        out.append(key)
        if previous:
            bigram = f"{previous[0]} {key}"
            surfaces[bigram][f"{previous[1]} {raw}"] += 1
            out.append(bigram)
        previous = (key, raw)
    return out


def tfidf_matrix(records):
    """TF-IDF normalizado. El IDF se calcula dentro de cada idioma: con uno global, el
    vocabulario corriente del portugués parecería raro solo por ser el idioma minoritario."""
    texts, affected = document_texts(records)
    languages = [detect_language(r) for r in records]
    surfaces = defaultdict(Counter)
    counts = []
    for title, abstract in texts:
        c = Counter(_terms(abstract, surfaces))
        for t in _terms(title, surfaces):
            c[t] += TITLE_WEIGHT
        counts.append(c)
    df = Counter(t for c in counts for t in c)
    vocabulary = sorted(t for t, v in df.items() if v >= 2)
    index = {t: i for i, t in enumerate(vocabulary)}
    size = Counter(languages)
    language_df = {lang: Counter() for lang in size}
    for lang, c in zip(languages, counts):
        language_df[lang].update(c.keys())
    rows, cols, vals = [], [], []
    for i, (lang, c) in enumerate(zip(languages, counts)):
        n = size[lang]
        for t in sorted(c):
            if t not in index:
                continue
            d = language_df[lang][t]
            if n >= 50 and d / n > MAX_LANGUAGE_DF:
                continue
            rows.append(i)
            cols.append(index[t])
            vals.append((1 + np.log(c[t])) * (np.log((n + 1) / (d + 1)) + 1))
    x = sparse.csr_matrix((vals, (rows, cols)), shape=(len(records), len(vocabulary)), dtype=np.float32)
    norms = np.sqrt(np.asarray(x.multiply(x).sum(axis=1)).ravel())
    x = (sparse.diags(1 / np.where(norms > 0, norms, 1)) @ x).tocsr().astype(np.float32)
    x.sort_indices()
    display = {t: min(surfaces[t], key=lambda s: (-surfaces[t][s], s)) for t in vocabulary}
    return x, vocabulary, display, languages, {
        "without_usable_abstract": sum(not a for _, a in texts), "records_with_repeated_sentences": affected}


def nearest(x, k_max, batch=400):
    """Los k_max vecinos con coseno > 0 de cada fila: lista de [(j, coseno)] en orden."""
    result = []
    n = x.shape[0]
    transposed = x.T.tocsr() if sparse.issparse(x) else x.T
    for start in range(0, n, batch):
        block = x[start:start + batch] @ transposed
        block = np.array(block.toarray() if sparse.issparse(block) else block)
        for row in range(block.shape[0]):
            sims = block[row]
            sims[start + row] = -1
            take = min(k_max, n - 1)
            if take <= 0:
                result.append([])
                continue
            # Corte por valor para que los empates se resuelvan por índice y no por azar.
            cut = np.partition(sims, n - take)[n - take]
            candidates = np.flatnonzero(sims >= max(cut, 1e-9))
            order = candidates[np.lexsort((candidates, -sims[candidates]))][:take]
            result.append([(int(j), float(sims[j])) for j in order])
    return result


def mutual_pairs(neighbours, k, threshold):
    sets = [{j for j, _ in row[:k]} for row in neighbours]
    return [(i, j, w) for i, row in enumerate(neighbours) for j, w in row[:k]
            if i < j and w >= threshold and i in sets[j]]


def shared_terms(x, vocabulary, display, i, j, limit=5):
    """(cantidad de palabras compartidas, términos que más aportan al coseno)."""
    a, b = x.getrow(i), x.getrow(j)
    common, ia, ib = np.intersect1d(a.indices, b.indices, return_indices=True)
    contribution = a.data[ia] * b.data[ib]
    words = sum(" " not in vocabulary[c] for c in common)
    chosen = []
    for position in np.lexsort((common, -contribution)):
        term = vocabulary[common[position]]
        parts = set(term.split())
        if any(parts & set(c.split()) for c in chosen):
            continue
        chosen.append(term)
        if len(chosen) == limit:
            break
    return words, [display[t] for t in chosen]


def summarize(n, edges):
    connected = {i for e in edges for i in e[:2]}
    return {"edges": len(edges), "connected": len(connected), "isolated": n - len(connected)}


def build_content_layer(records, *, k=K, threshold=None, embeddings=None, min_shared=MIN_SHARED_WORDS,
                        grid=((3, 5, 10), (.15, .20, .25, .30))):
    """records debe venir ordenado por record_id (ver ordered_records).

    embeddings: matriz normalizada (una fila por registro, ceros si falta) o None.
    Devuelve (aristas [i, j, peso, detalle], auditoría).
    """
    n = len(records)
    x, vocabulary, display, languages, audit = tfidf_matrix(records)
    lexical = embeddings is None
    threshold = (THRESHOLD if lexical else EMBEDDING_THRESHOLD) if threshold is None else threshold
    ks, thresholds = grid
    if not lexical:
        thresholds = (.60, .70, .80)
    neighbours = nearest(x if lexical else np.asarray(embeddings, dtype=np.float32), max((k, *ks)))
    titles = [_title_key(r) for r in records]
    cache = {}

    def describe(i, j):
        if (i, j) not in cache:
            cache[i, j] = shared_terms(x, vocabulary, display, i, j)
        return cache[i, j]

    def select(k_, threshold_):
        pairs = mutual_pairs(neighbours, k_, threshold_)
        return [p for p in pairs if not lexical or describe(*p[:2])[0] >= min_shared]

    edges = []
    for i, j, w in sorted(select(k, threshold)):
        detail = list(describe(i, j)[1])
        if (titles[i] and titles[i] == titles[j]) or (lexical and w >= DUPLICATE_COSINE):
            detail = [DUPLICATE_LABEL, *detail]
        edges.append([i, j, round(min(w, 1.0), 3), detail[:5] or [EMBEDDING_LABEL]])
    audit.update({
        "nodes": n, "method": "tfidf" if lexical else "embeddings", "k": k, "threshold": threshold,
        "min_shared_words": min_shared if lexical else None, **summarize(n, edges),
        "without_vector": int((np.diff(x.indptr) == 0).sum()) if lexical else int((~np.any(embeddings, axis=1)).sum()),
        "possible_duplicate_edges": sum(e[3][0] == DUPLICATE_LABEL for e in edges),
        "cross_language_edges": sum(languages[e[0]] != languages[e[1]] for e in edges),
        "sensitivity": [{"k": kk, "threshold": t, **summarize(n, select(kk, t))} for kk in ks for t in thresholds],
    })
    return edges, audit


def ordered_records(records):
    """Mismo orden que keyword_network.build_network: índices compatibles con sus JSON."""
    ids = [str(r.get("record_id") or f"record-{i}") for i, r in enumerate(records)]
    if len(ids) != len(set(ids)):
        raise ValueError("Document identifiers must be unique")
    order = sorted(range(len(records)), key=lambda i: ids[i])
    return [ids[i] for i in order], [records[i] for i in order]


def align_embeddings(records, document_ids, array):
    """Reordena los embeddings de topic_modeling según los registros. Sin embedding = fila de ceros."""
    from topic_modeling.identifiers import stable_document_id

    position = {d: i for i, d in enumerate(document_ids)}
    array = np.asarray(array, dtype=np.float32)
    if len(document_ids) != array.shape[0]:
        raise ValueError("El manifiesto de embeddings no coincide con la matriz")
    out = np.zeros((len(records), array.shape[1]), dtype=np.float32)
    found = 0
    for i, r in enumerate(records):
        p = position.get(stable_document_id(r))
        if p is not None:
            out[i] = array[p]
            found += 1
    norms = np.linalg.norm(out, axis=1, keepdims=True)
    return out / np.where(norms > 0, norms, 1), found / len(records) if records else 0.0


def find_cached_embeddings(records, cache_root="cache/topic_models", min_coverage=0.8):
    """Busca en <cache_root>/embeddings los pares .json/.npy que escribe topic_modeling/embeddings.py.

    Prefiere los que combinan título, resumen y palabras clave («combination») y, entre
    ellos, el de mayor cobertura y más reciente. Devuelve (matriz, descripción) o (None, motivo).
    """
    best = None
    for path in sorted(Path(cache_root, "embeddings").glob("*.json")):
        array_path = path.with_suffix(".npy")
        if not array_path.exists():
            continue
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            array = np.load(array_path, mmap_mode="r")
            aligned, coverage = align_embeddings(records, manifest["document_ids"], array)
        except (ValueError, KeyError, TypeError, OSError):
            continue
        rank = (bool(manifest.get("combination")), round(coverage, 3), str(manifest.get("created_at_utc", "")))
        if coverage >= min_coverage and (best is None or rank > best[0]):
            best = (rank, aligned, f"{manifest.get('embedding_model', 'modelo sin declarar')}, cobertura {coverage:.1%}")
    return (best[1], best[2]) if best else (None, f"sin embeddings con cobertura ≥ {min_coverage:.0%} en {cache_root}/embeddings")
