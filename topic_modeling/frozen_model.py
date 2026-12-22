"""Vínculo entre el BERTopic congelado y el corpus con el que se ajustó.

El corpus sigue creciendo mientras el modelo no se reajusta. El corpus de ajuste
se identifica por su SHA-256 (``corpus_hash`` en ``effective_configuration.json``)
y se conserva comprimido junto a la solución preferida.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .corpus_builder import read_csv

PREFERRED_RELATIVE = Path("bertopic/metadata_multilingual/preferred_solution")
FIT_CORPUS_NAME = "fit_corpus.csv.gz"
CURRENT_CORPUS = "corpus/modeling_corpus_metadata.csv"


def preferred_dir(config: dict[str, Any]) -> Path:
    return Path(config["paths"]["output_root"]) / PREFERRED_RELATIVE


def warn(message: str) -> None:
    """Visible en consola y como anotación en GitHub Actions."""
    print(f"::warning::{message}", file=sys.stderr)


def _content(path: Path) -> bytes:
    return gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()


def fitted_corpus_hash(model_dir: Path) -> str:
    path = model_dir / "effective_configuration.json"
    return json.loads(path.read_text(encoding="utf-8")).get("corpus_hash", "") if path.exists() else ""


def preserve_fit_corpus(model_dir: Path, corpus_path: Path) -> Path:
    """Guarda junto al modelo el corpus de ajuste (compresión determinista)."""
    target = model_dir / FIT_CORPUS_NAME
    raw = corpus_path.read_bytes()
    target.write_bytes(raw if corpus_path.suffix == ".gz" else gzip.compress(raw, mtime=0))
    return target


def load_current_corpus(config: dict[str, Any]) -> list[dict[str, str]]:
    path = Path(config["paths"]["output_root"]) / CURRENT_CORPUS
    rows = read_csv(path) or read_csv(path.with_name(path.name + ".gz"))
    if not rows:
        raise FileNotFoundError(f"No hay corpus vigente en {path} ni en {path.name}.gz")
    _unique_ids(rows, "corpus vigente")
    return rows


def _unique_ids(rows: list[dict[str, str]], name: str) -> set[str]:
    ids = {row["document_id"] for row in rows}
    if len(ids) != len(rows):
        raise ValueError(f"document_id repetidos en {name}: {len(rows) - len(ids)}")
    return ids


def corpus_drift(docs: list[dict[str, str]], current: list[dict[str, str]],
                 fit: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Diferencias entre las publicaciones modeladas y el corpus vigente.

    Un registro que obtuvo DOI cambia de ``document_id`` pero conserva
    ``record_id``: es la misma publicación, no un alta más un retiro.
    """
    modeled = {row["document_id"]: row for row in docs}
    current_by_id = {row["document_id"]: row for row in current}
    record_of = {row["document_id"]: row.get("record_id", "") for row in fit}
    retired = {doc_id: record_of.get(doc_id, "") for doc_id in modeled if doc_id not in current_by_id}
    by_record = {record: doc_id for doc_id, record in retired.items() if record}
    rows: list[dict[str, Any]] = []
    renamed: set[str] = set()
    for doc_id, row in current_by_id.items():
        if doc_id in modeled:
            continue
        previous = by_record.get(row.get("record_id", ""), "")
        renamed.add(previous)
        rows.append({
            "estado": "identificador_actualizado" if previous else "nuevo_sin_modelar",
            "document_id": doc_id, "record_id": row.get("record_id", ""), "document_id_modelado": previous,
            "topic_id_modelado": modeled[previous]["topic_id"] if previous else "",
            "year": row.get("year", ""), "language": row.get("language", ""), "title": row.get("title", ""),
        })
    for doc_id, record in retired.items():
        if doc_id in renamed:
            continue
        row = modeled[doc_id]
        rows.append({
            "estado": "retirado_del_corpus", "document_id": doc_id, "record_id": record,
            "document_id_modelado": doc_id, "topic_id_modelado": row["topic_id"],
            "year": row.get("year", ""), "language": row.get("language", ""), "title": row.get("title", ""),
        })
    return sorted(rows, key=lambda row: (row["estado"], row["document_id"]))


def load_fit_corpus(config: dict[str, Any], docs: list[dict[str, str]],
                    current: list[dict[str, str]]) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Devuelve el corpus de ajuste y cómo se obtuvo.

    Se usa el corpus exacto si algún archivo coincide con el hash del modelo. Si
    no, la intersección con el corpus vigente, y se rechaza cuando cubre menos
    documentos modelados que ``evaluation.frozen_model.minimum_fit_coverage``.
    """
    model_dir = preferred_dir(config)
    root = Path(config["paths"]["output_root"])
    expected = fitted_corpus_hash(model_dir)
    modeled = _unique_ids(docs, "document_topics.csv")
    preserved = model_dir / FIT_CORPUS_NAME
    for path in (preserved, root / (CURRENT_CORPUS + ".gz"), root / CURRENT_CORPUS):
        if not expected or not path.exists() or hashlib.sha256(_content(path)).hexdigest() != expected:
            continue
        rows = read_csv(path)
        if _unique_ids(rows, str(path)) != modeled:
            raise ValueError(
                "Preferred BERTopic documents do not join one-to-one with the metadata corpus: "
                f"{path} tiene el hash del ajuste pero no los mismos documentos."
            )
        if path != preserved:  # antes de que otra corrida reemplace el corpus vigente
            preserve_fit_corpus(model_dir, path)
        return rows, {"fit_corpus_status": "exact", "fit_corpus_hash": expected, "fit_coverage": 1.0}

    rows = [row for row in current if row["document_id"] in modeled]
    coverage = len(rows) / len(modeled) if modeled else 0.0
    minimum = float(config.get("evaluation", {}).get("frozen_model", {}).get("minimum_fit_coverage", 0.95))
    detail = (f"el corpus vigente contiene {len(rows)} de los {len(modeled)} documentos del BERTopic congelado "
              f"({coverage:.1%}); corpus de ajuste {expected[:12] or 'sin hash'}")
    if coverage < minimum:
        raise ValueError(
            f"No se puede evaluar: {detail}, por debajo del mínimo de {minimum:.0%}. Recupere el corpus de ajuste "
            f"en {preserved} (docs/TOPIC_MODELING.md, «Modelo congelado») o reajuste BERTopic."
        )
    warn(f"Evaluación sobre la intersección: {detail}. Las métricas no usan el corpus de ajuste completo.")
    return rows, {"fit_corpus_status": "intersection", "fit_corpus_hash": expected, "fit_coverage": round(coverage, 6)}


def drift_summary(config: dict[str, Any], drift: list[dict[str, Any]], modeled: int, current: int) -> dict[str, Any]:
    count = {state: sum(row["estado"] == state for row in drift)
             for state in ("nuevo_sin_modelar", "retirado_del_corpus", "identificador_actualizado")}
    limit = float(config.get("evaluation", {}).get("frozen_model", {}).get("maximum_drift_share", 0.10))
    new_share = count["nuevo_sin_modelar"] / max(current, 1)
    retired_share = count["retirado_del_corpus"] / max(modeled, 1)
    if max(new_share, retired_share) > limit:
        warn(f"El BERTopic congelado se aleja del corpus: {new_share:.1%} de las publicaciones vigentes no está "
             f"modelado y {retired_share:.1%} de las modeladas fue retirado (límite {limit:.0%}). Conviene decidir un reajuste.")
    return {"documents_modeled": modeled, "documents_current_corpus": current, **count,
            "unmodeled_share": round(new_share, 6), "retired_share": round(retired_share, 6),
            "drift_limit_exceeded": max(new_share, retired_share) > limit}
