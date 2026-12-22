"""Genera las capas adicionales de la red de documentos (docs/data/edges-*.json).

Los enlaces son posiciones en la lista de registros ordenada por record_id: hay que
volver a ejecutar este script cada vez que cambia data/master_records.csv, después de
generate_dashboard.py. Con --check se verifica que lo publicado corresponda al corpus.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import citation_network as citations  # noqa: E402
import document_similarity as similarity  # noqa: E402

MAX_BYTES = 5_000_000


def order_hash(ids):
    return hashlib.sha256("\n".join(ids).encode("utf-8")).hexdigest()


def edges_json(edges):
    return json.dumps(edges, ensure_ascii=False, separators=(",", ":"))


def edges_size(edges):
    return len(edges_json(edges).encode("utf-8"))


def write_edges(path, edges):
    payload, size = edges_json(edges), edges_size(edges)
    if size > MAX_BYTES:
        raise SystemExit(f"{path.name} pesaría {size / 1e6:.1f} MB (máximo 5): subir el umbral o bajar k")
    path.write_text(payload, encoding="utf-8")
    return size


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--records", type=Path, default=ROOT / "data/master_records.csv")
    p.add_argument("--references", type=Path, default=ROOT / citations.REFERENCES_PATH)
    p.add_argument("--out", type=Path, default=ROOT / "docs/data")
    p.add_argument("--audit", type=Path, default=ROOT / "output/document_layers_audit.json")
    p.add_argument("--k", type=int, default=similarity.K)
    p.add_argument("--threshold", type=float)
    p.add_argument("--embeddings", choices=("no", "auto"), default="no",
                   help="auto: usa los embeddings en caché de topic_modeling si cubren el corpus; si no, TF-IDF")
    p.add_argument("--embeddings-cache", type=Path, default=ROOT / "cache/topic_models")
    p.add_argument("--check", action="store_true", help="solo comprueba que lo publicado corresponda al corpus")
    args = p.parse_args(argv)

    csv.field_size_limit(10_000_000)
    with open(args.records, encoding="utf-8-sig", newline="") as f:
        ids, records = similarity.ordered_records(list(csv.DictReader(f)))
    if args.check:
        published = json.loads(args.audit.read_text(encoding="utf-8")) if args.audit.exists() else {}
        ok = published.get("record_order_sha256") == order_hash(ids)
        print("Capas al día" if ok else "Capas desactualizadas: ejecutar scripts/build_document_layers.py")
        return 0 if ok else 1

    embeddings, note = None, "no solicitados"
    if args.embeddings == "auto":
        embeddings, note = similarity.find_cached_embeddings(records, args.embeddings_cache)
    print("Embeddings:", note)
    edges, content = similarity.build_content_layer(records, k=args.k, threshold=args.threshold, embeddings=embeddings)
    args.out.mkdir(parents=True, exist_ok=True)
    size = write_edges(args.out / "edges-content.json", edges)
    keys = ("edges", "connected", "isolated")
    method = (f"TF-IDF de título y resumen (palabras y pares de palabras, sin vocabulario general del campo), "
              f"coseno, vecinos recíprocos k={args.k}, mínimo {similarity.MIN_SHARED_WORDS} palabras compartidas. "
              "Casi no une textos en idiomas distintos. Exploratorio, sin validación humana."
              if embeddings is None else
              f"Embeddings multilingües ({note}), coseno, vecinos recíprocos k={args.k}. Exploratorio, sin validación humana.")
    layers = [{"id": "content", "label": "Semejanza de contenido", "file": "edges-content.json",
               **{k: content[k] for k in keys}, "method": method, "threshold": content["threshold"]}]
    audit = {"record_order_sha256": order_hash(ids), "embeddings": note, "content": {**content, "bytes": size}}

    references = citations.read_references(args.references)
    citation_file = args.out / "edges-citation.json"
    citation = None
    if references is not None:
        # La primera corrida trae las referencias de todo el corpus de una vez: si la capa
        # no entra en el máximo se recortan acoplamientos, no se frena la publicación.
        for cap in (citations.MAX_COUPLING_PER_DOCUMENT, 5, 2, 0):
            edges, citation = citations.build_citation_layer(ids, references, max_per_document=cap)
            if edges_size(edges) <= MAX_BYTES:
                break
        else:
            print("::warning::La capa de citas supera el tamaño máximo; no se publica")
            citation = None
    if citation and citation["edges"]:
        citation["bytes"] = write_edges(citation_file, edges)
        layers.append({"id": "citation", "label": "Citas y referencias compartidas", "file": "edges-citation.json",
                       **{k: citation[k] for k in keys}, "method":
                       f"Citas directas (peso 1) y acoplamiento bibliográfico (coseno de Salton, mínimo "
                       f"{citation['min_shared_references']} referencias compartidas y {citation['min_references']} por documento, "
                       f"hasta {citation['max_coupling_per_document']} por documento) con referencias de OpenAlex; "
                       f"{citation['records_with_references']} registros con referencias.",
                       "threshold": citation["threshold"]})
    else:
        citation_file.unlink(missing_ok=True)  # no dejar publicada una capa de otro corpus
        print("Sin capa de citas:", "no existe " + args.references.name if references is None else "sin enlaces")
    audit["citation"] = citation
    (args.out / "layers-manifest.json").write_text(
        json.dumps({"layers": layers}, ensure_ascii=False, indent=2), encoding="utf-8")
    args.audit.parent.mkdir(parents=True, exist_ok=True)
    args.audit.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    for layer in layers:
        print(f"{layer['id']}: {layer['edges']} enlaces, {layer['connected']} conectados, {layer['isolated']} aislados")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
