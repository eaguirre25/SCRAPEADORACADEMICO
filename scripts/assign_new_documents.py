#!/usr/bin/env python3
"""Ubica publicaciones nuevas en los temas del BERTopic congelado, sin reajustarlo.

Cada alta se compara con los centroides semánticos de los temas. Se asigna si la
similitud y la ventaja sobre el segundo tema superan umbrales calibrados con las
publicaciones ya modeladas; si no, queda en -1. Es una asignación provisoria y
nunca modifica los archivos del modelo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from topic_modeling.config import load_config
from topic_modeling.corpus_builder import read_csv, write_csv
from topic_modeling.embeddings import load_or_create_metadata_embeddings
from topic_modeling.frozen_model import corpus_drift, load_current_corpus, load_fit_corpus, preferred_dir, warn

STATUS = "asignación provisoria"
FIELDS = ["document_id", "record_id", "topic_id", "similitud", "metodo", "margen", "tema_mas_cercano",
          "segundo_tema", "estado", "year", "language", "title", "model_corpus_hash"]


def held_out_scores(docs: list[dict[str, str]]) -> dict[str, np.ndarray]:
    """Similitudes de cada documento con los centroides, excluyéndolo del propio.

    Se deduce de lo que publica el ajuste. Con embeddings normalizados, la suma
    S de un tema cumple |S| = Σ s_i (s_i, similitud con su centroide); al quitar
    el documento i, la similitud es (|S|·s_i − 1) / √(|S|² − 2|S|·s_i + 1).
    """
    label = np.array([int(row["topic_id"]) for row in docs])
    nearest = np.array([int(row["nearest_topic"]) for row in docs])
    second = np.array([int(row["second_nearest_topic"]) for row in docs])
    best = np.array([float(row["nearest_centroid_similarity"]) for row in docs])
    runner = np.array([float(row["second_nearest_centroid_similarity"]) for row in docs])
    clustered = label >= 0
    own = np.array([1 - float(row["semantic_distance_to_centroid"] or 1) for row in docs])
    norm = np.zeros(len(docs))
    for topic in np.unique(label[clustered]):
        norm[label == topic] = own[label == topic].sum()
    held = (norm * own - 1) / np.sqrt(np.maximum(norm**2 - 2 * norm * own + 1, 1e-12))
    rival = np.where(nearest == label, runner, best)
    rival_topic = np.where(nearest == label, second, nearest)
    wins = held > rival
    return {
        "label": label,
        "predicted": np.where(clustered, np.where(wins, label, rival_topic), nearest),
        "similarity": np.where(clustered, np.maximum(held, rival), best),
        "margin": np.where(clustered, np.abs(held - rival), best - runner),
    }


def _choose(scores: dict[str, np.ndarray], precision: float, quantile: float) -> tuple[float, float]:
    clustered = scores["label"] >= 0
    correct = scores["predicted"] == scores["label"]
    floor = float(np.quantile(scores["similarity"][clustered & correct], quantile))
    eligible = np.where(scores["similarity"] >= floor)[0]
    order = eligible[np.argsort(-scores["margin"][eligible], kind="stable")]
    margins = scores["margin"][order]
    last_of_tie = np.append(margins[1:] != margins[:-1], True)  # un umbral no puede separar márgenes iguales
    reached = np.where((np.cumsum(correct[order]) / np.arange(1, len(order) + 1) >= precision) & last_of_tie)[0]
    return floor, float(margins[reached[-1]]) if len(reached) else float("inf")


def _measure(scores: dict[str, np.ndarray], floor: float, margin: float) -> dict[str, float]:
    clustered = scores["label"] >= 0
    correct = scores["predicted"] == scores["label"]
    assigned = (scores["similarity"] >= floor) & (scores["margin"] >= margin)
    return {
        "precision": round(float(correct[assigned].mean()), 4) if assigned.any() else 0.0,
        "documentos_ubicados": round(float(assigned.mean()), 4),
        "documentos_con_tema_recuperados": round(float((correct & assigned)[clustered].mean()), 4),
        "outliers_ubicados_por_error": round(float(assigned[~clustered].mean()), 4) if (~clustered).any() else 0.0,
    }


def calibrate(docs: list[dict[str, str]], config: dict[str, Any], folds: int = 5) -> dict[str, Any]:
    cfg = config["bertopic"].get("new_documents", {})
    target = float(cfg.get("minimum_precision", 0.80))
    quantile = float(cfg.get("similarity_floor_quantile", 0.05))
    scores = held_out_scores(docs)
    floor, margin = _choose(scores, target, quantile)
    # El umbral se elige en cuatro quintos y se mide en el quinto restante.
    fold = np.random.default_rng(int(config["project"]["seed"])).permutation(len(docs)) % folds
    measured = []
    for part in range(folds):
        train = {key: value[fold != part] for key, value in scores.items()}
        test = {key: value[fold == part] for key, value in scores.items()}
        measured.append(_measure(test, *_choose(train, target, quantile)))
    clustered = scores["label"] >= 0
    return {
        "criterio": "menor margen con la precisión mínima; ubicar un outlier cuenta como error",
        "precision_minima_declarada": target,
        "similitud_minima": round(floor, 6),
        "margen_minimo": round(margin, 6) if np.isfinite(margin) else None,
        "validacion_cruzada": {key: round(float(np.mean([row[key] for row in measured])), 4) for key in measured[0]},
        "acierto_sin_umbral_en_documentos_con_tema": round(
            float((scores["predicted"] == scores["label"])[clustered].mean()), 4),
        "documentos": len(docs), "temas": int(len(np.unique(scores["label"][clustered]))),
    }


def _model_key(config: dict[str, Any]) -> str:
    digest = hashlib.sha256((preferred_dir(config) / "document_topics.csv").read_bytes())
    digest.update(json.dumps([config["bertopic"]["embedding_model"], config.get("metadata_embeddings", {})],
                             sort_keys=True).encode())
    return digest.hexdigest()


def topic_centroids(config: dict[str, Any], docs: list[dict[str, str]],
                    fit_rows: list[dict[str, str]]) -> tuple[np.ndarray, np.ndarray]:
    """Centroides del ajuste. Se calculan una vez por modelo y se guardan con él."""
    path = preferred_dir(config) / "centroides.npz"
    key = _model_key(config)
    if path.exists():
        with np.load(path, allow_pickle=False) as stored:
            if str(stored["clave"]) == key:
                return stored["temas"], stored["centroides"]
    vectors = np.asarray(load_or_create_metadata_embeddings(fit_rows, config)[0])
    by_id = {row["document_id"]: row for row in docs}
    labels = np.array([int(by_id[row["document_id"]]["topic_id"]) for row in fit_rows])
    topics = np.unique(labels[labels >= 0])
    centroids = np.vstack([vectors[labels == topic].mean(axis=0) for topic in topics])
    centroids /= np.linalg.norm(centroids, axis=1, keepdims=True)
    # Otro modelo de embeddings daría centroides en un espacio distinto al del ajuste.
    published = np.array([float(by_id[row["document_id"]]["nearest_centroid_similarity"]) for row in fit_rows])
    difference = float(np.median(np.abs((vectors @ centroids.T).max(axis=1) - published)))
    if difference > 0.01:
        raise ValueError(f"Los embeddings no reproducen los del ajuste (diferencia mediana {difference:.3f}); "
                         "no se asignan altas con un modelo de embeddings distinto.")
    np.savez(path, clave=key, temas=topics, centroides=centroids.astype(np.float32))
    return topics, centroids


def assign(config: dict[str, Any], *, build_centroids: bool = False) -> dict[str, Any]:
    model_dir = preferred_dir(config)
    docs = read_csv(model_dir / "document_topics.csv")
    current = load_current_corpus(config)
    fit_rows, fit_info = load_fit_corpus(config, docs, current)
    drift = corpus_drift(docs, current, fit_rows)
    current_by_id = {row["document_id"]: row for row in current}
    pending = [current_by_id[row["document_id"]] for row in drift if row["estado"] == "nuevo_sin_modelar"]
    calibration = {"model_corpus_hash": fit_info["fit_corpus_hash"], **calibrate(docs, config)}
    base = {"estado": STATUS, "model_corpus_hash": fit_info["fit_corpus_hash"]}
    rows: list[dict[str, Any]] = [
        {**row, **base, "topic_id": row["topic_id_modelado"], "metodo": "mismo_registro_identificador_actualizado"}
        for row in drift if row["estado"] == "identificador_actualizado"
    ]
    if pending or build_centroids:
        topics, centroids = topic_centroids(config, docs, fit_rows)
    if pending:
        similarity = np.asarray(load_or_create_metadata_embeddings(pending, config)[0]) @ centroids.T
        margin_minimum = calibration["margen_minimo"]
        if margin_minimum is None:
            warn("Ningún margen alcanza la precisión mínima declarada: las altas quedan sin tema.")
        for row, values in zip(pending, similarity, strict=True):
            order = np.argsort(-values, kind="stable")
            best = float(values[order[0]])
            margin = best - float(values[order[1]]) if len(order) > 1 else best
            accepted = (margin_minimum is not None and margin >= margin_minimum
                        and best >= calibration["similitud_minima"])
            rows.append({
                **{field: row.get(field, "") for field in ("document_id", "record_id", "year", "language", "title")},
                **base, "topic_id": int(topics[order[0]]) if accepted else -1, "similitud": round(best, 6),
                "metodo": "centroide_mas_cercano" if accepted else "bajo_umbral_sin_asignar",
                "margen": round(margin, 6), "tema_mas_cercano": int(topics[order[0]]),
                "segundo_tema": int(topics[order[1]]) if len(order) > 1 else "",
            })
    rows.sort(key=lambda row: row["document_id"])
    write_csv(model_dir.parent / "nuevas_asignaciones.csv", rows, FIELDS)
    (model_dir.parent / "nuevas_asignaciones_calibracion.json").write_text(
        json.dumps(calibration, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"altas": len(pending), "ubicadas": sum(row["metodo"] == "centroide_mas_cercano" for row in rows),
            "identificador_actualizado": len(rows) - len(pending), **calibration}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/topic_modeling.yml")
    parser.add_argument("--check", action="store_true",
                        help="Solo informa si hará falta el modelo de embeddings (salida «embeddings» en Actions).")
    parser.add_argument("--build-centroids", action="store_true", help="Calcula los centroides aunque no haya altas.")
    args = parser.parse_args()
    config = load_config(args.config)
    if args.check:
        docs = read_csv(preferred_dir(config) / "document_topics.csv")
        current = load_current_corpus(config)
        fit_rows, _ = load_fit_corpus(config, docs, current)
        pending = sum(row["estado"] == "nuevo_sin_modelar" for row in corpus_drift(docs, current, fit_rows))
        print(f"Altas sin modelar: {pending}")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
                handle.write(f"embeddings={'true' if pending else 'false'}\n")
        return
    print(json.dumps(assign(config, build_centroids=args.build_centroids), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
