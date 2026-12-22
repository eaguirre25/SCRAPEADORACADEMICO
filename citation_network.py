"""Capa de citas: citas directas y acoplamiento bibliográfico con referencias de OpenAlex.

Lee data/openalex_references.csv.gz (record_id, openalex_id, referenced_works con IDs
separados por ';'). Si el archivo no existe no hay capa: nunca se infieren citas.
Que OpenAlex no liste referencias significa «sin dato», no «no cita a nadie».
"""
from __future__ import annotations

import csv
import gzip
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy import sparse

REFERENCES_PATH = Path("data/openalex_references.csv.gz")
COUPLING_THRESHOLD = 0.10
MIN_SHARED_REFERENCES = 2
MIN_REFERENCES = 5
MAX_COUPLING_PER_DOCUMENT = 10
DIRECT_LABEL = "cita directa"
_WORK = re.compile(r"W\d+", re.I)


def work_ids(value):
    return [w.upper() for w in _WORK.findall(str(value or ""))]


def read_references(path=REFERENCES_PATH):
    """{record_id: (openalex_id, {referencias})}, o None si el archivo no existe."""
    path = Path(path)
    if not path.exists():
        return None
    opener = gzip.open if path.suffix == ".gz" else open
    csv.field_size_limit(10_000_000)
    out = {}
    with opener(path, "rt", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = {"record_id", "openalex_id", "referenced_works"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Faltan columnas en {path}: {', '.join(sorted(missing))}")
        for row in reader:
            own = (work_ids(row["openalex_id"]) or [""])[0]
            previous = out.get(row["record_id"], ("", set()))
            out[row["record_id"]] = (own or previous[0], previous[1] | set(work_ids(row["referenced_works"])))
    return {k: (own, refs - {own}) for k, (own, refs) in out.items()}


def shared_label(n):
    return f"{n} referencia en común" if n == 1 else f"{n} referencias en común"


def build_citation_layer(ids, references, *, threshold=COUPLING_THRESHOLD, min_shared=MIN_SHARED_REFERENCES,
                         min_references=MIN_REFERENCES, max_per_document=MAX_COUPLING_PER_DOCUMENT):
    """ids en el orden de keyword_network. Devuelve (aristas [i, j, peso, detalle], auditoría).

    Cita directa: peso 1 (es un hecho registrado, no una semejanza). Acoplamiento:
    coseno de Salton, compartidas / raíz(|A|·|B|), entre documentos con lista suficiente.
    """
    n = len(ids)
    own = [references.get(key, ("", set()))[0] for key in ids]
    refs = [references.get(key, ("", set()))[1] for key in ids]
    holders = defaultdict(list)
    for i, work in enumerate(own):
        if work:
            holders[work].append(i)
    same_work = lambda i, j: bool(own[i]) and own[i] == own[j]
    direct = {(min(i, j), max(i, j)) for i, r in enumerate(refs) for w in r for j in holders.get(w, ())
              if i != j and not same_work(i, j)}

    index, rows, cols = {}, [], []
    for i, r in enumerate(refs):
        for w in sorted(r):
            rows.append(i)
            cols.append(index.setdefault(w, len(index)))
    m = sparse.csr_matrix((np.ones(len(rows), dtype=np.int32), (rows, cols)), shape=(n, max(len(index), 1)))
    shared = sparse.triu(m @ m.T, k=1).tocoo()
    sizes = [len(r) for r in refs]
    ranked = defaultdict(list)
    for i, j, count in zip(shared.row.tolist(), shared.col.tolist(), shared.data.tolist()):
        if count < min_shared or min(sizes[i], sizes[j]) < min_references or same_work(i, j):
            continue
        weight = count / (sizes[i] * sizes[j]) ** .5
        if weight + 1e-12 >= threshold:
            ranked[i].append((-weight, j, i, j))
            ranked[j].append((-weight, i, i, j))
    # Se conserva un acoplamiento si está entre los más fuertes de al menos uno de los dos.
    coupled = {(i, j): -w for row in ranked.values() for w, _, i, j in sorted(row)[:max_per_document]}

    edges = []
    for i, j in sorted(direct | set(coupled)):
        common = len(refs[i] & refs[j])
        detail = [DIRECT_LABEL] if (i, j) in direct else []
        if common:
            detail.append(shared_label(common))
        edges.append([i, j, 1.0 if (i, j) in direct else round(coupled[i, j], 3), detail])
    connected = {i for e in edges for i in e[:2]}
    return edges, {"nodes": n, "edges": len(edges), "connected": len(connected), "isolated": n - len(connected),
                   "direct_citations": len(direct), "couplings": len(coupled),
                   "records_with_references": sum(map(bool, refs)), "threshold": threshold,
                   "min_shared_references": min_shared, "min_references": min_references,
                   "max_coupling_per_document": max_per_document}
