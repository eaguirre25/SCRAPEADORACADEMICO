#!/usr/bin/env python3
"""Empareja los temas de un reajuste de BERTopic con los de la versión anterior.

El emparejamiento maximiza el Jaccard de documentos compartidos (asignación
óptima). Un tema conserva su identificador si el Jaccard alcanza el umbral de
``bertopic.version_alignment``; los demás reciben identificadores no usados.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from topic_modeling.config import load_config
from topic_modeling.corpus_builder import read_csv, write_csv
from topic_modeling.frozen_model import preferred_dir

ID_COLUMNS = {
    "topic_id", "bertopic_second_topic_id", "topic_original", "topic_after_outlier_reduction", "original_topic",
    "suggested_topic", "nearest_topic", "second_nearest_topic", "topic_a", "topic_b", "macro_topic_id",
    "parent_topic_id",
}
OTHER_TOPIC_COLUMNS = {
    "topic_probability", "bertopic_topic_distribution_max", "bertopic_second_distribution", "topic_label", "topic_language_distribution",
    "topic_vs_language_residual", "topic_diversity", "macro_topic_size", "subtopic_size",
    "nearest_topic_similarity",
}
FIELDS = ["version", "topic_id", "topic_id_final", "estado", "topic_id_correspondiente", "jaccard", "documentos",
          "documentos_en_ambas_versiones", "origen_o_destino", "terminos", "ids_aplicados"]


def load_version(source: str, config: dict[str, Any]) -> tuple[dict[str, int], dict[int, str]]:
    """Lee una versión desde una carpeta o desde un commit de git."""
    if Path(source).is_dir():
        docs, topics = (read_csv(Path(source) / name) for name in ("document_topics.csv", "topics.csv"))
    else:
        def show(name: str) -> list[dict[str, str]]:
            path = (preferred_dir(config) / name).as_posix()
            text = subprocess.run(["git", "show", f"{source}:{path}"], check=True, capture_output=True).stdout
            return list(csv.DictReader(io.StringIO(text.decode("utf-8-sig"), newline="")))
        docs, topics = show("document_topics.csv"), show("topics.csv")
    if not docs:
        raise SystemExit(f"No se encontró document_topics.csv en {source}")
    return ({row["document_id"]: int(row["topic_id"]) for row in docs},
            {int(row["topic_id"]): row.get("top_words", "") for row in topics})


def align(previous: dict[str, int], current: dict[str, int], *, keep: float = 0.5, share: float = 0.5,
          highest_used: int = -1) -> tuple[list[dict[str, Any]], dict[int, int]]:
    """Devuelve una fila por tema de cada versión y el mapa de identificadores."""
    shared = previous.keys() & current.keys()
    old_ids = sorted({topic for topic in previous.values() if topic >= 0})
    new_ids = sorted({topic for topic in current.values() if topic >= 0})
    pairs = Counter((previous[doc], current[doc]) for doc in shared)
    old_size = Counter(previous[doc] for doc in shared)
    new_size = Counter(current[doc] for doc in shared)

    def jaccard(old: int, new: int) -> float:
        both = pairs[old, new]
        return both / (old_size[old] + new_size[new] - both) if both else 0.0

    matrix = np.array([[jaccard(old, new) for new in new_ids] for old in old_ids]).reshape(len(old_ids), len(new_ids))
    matched = {new_ids[j]: old_ids[i] for i, j in zip(*linear_sum_assignment(-matrix)) if matrix[i, j] > 0}
    kept = {new: old for new, old in matched.items() if jaccard(old, new) >= keep}
    kept_old = {old: new for new, old in kept.items()}
    # Temas anteriores cuya mayoría pasó a un tema nuevo, y temas nuevos formados en su mayoría por uno anterior.
    absorbed: dict[int, list[int]] = defaultdict(list)
    pieces: dict[int, list[int]] = defaultdict(list)
    for (old, new), both in sorted(pairs.items()):
        if old < 0 or new < 0:
            continue
        if both / old_size[old] >= share:
            absorbed[new].append(old)
        if both / new_size[new] >= share:
            pieces[old].append(new)

    mapping: dict[int, int] = dict(kept)
    following = max([highest_used, *old_ids], default=-1) + 1
    for new in new_ids:
        if new not in mapping:
            mapping[new] = following
            following += 1

    total_old, total_new = Counter(previous.values()), Counter(current.values())
    rows: list[dict[str, Any]] = []
    for new in new_ids:
        origin = [old for old in old_ids if new in pieces[old]]
        if new in kept:
            state = "mantenido"
        elif len(absorbed[new]) >= 2:
            state = "fusionado"
        elif origin:
            state = "dividido"
        else:
            state = "nuevo"
        counterpart = kept.get(new, matched.get(new, ""))
        sources = sorted(((both, old) for (old, target), both in pairs.items() if target == new), reverse=True)[:5]
        rows.append({
            "version": "nueva", "topic_id": new, "topic_id_final": mapping[new], "estado": state,
            "topic_id_correspondiente": counterpart,
            "jaccard": round(jaccard(counterpart, new), 4) if counterpart != "" else 0.0,
            "documentos": total_new[new], "documentos_en_ambas_versiones": new_size[new],
            "origen_o_destino": " | ".join(f"{'sin tema' if old < 0 else f'T{old}'}: {both}" for both, old in sources),
        })
    for old in old_ids:
        destination = [new for new in new_ids if old in absorbed[new]]
        if old in kept_old:
            state, counterpart = "mantenido", kept_old[old]
        elif destination:
            state, counterpart = "fusionado", destination[0]
        elif pieces[old]:
            state, counterpart = "dividido", max(pieces[old], key=lambda new: pairs[old, new])
        else:
            state, counterpart = "disuelto", ""
        targets = sorted(((both, new) for (source, new), both in pairs.items() if source == old), reverse=True)[:5]
        rows.append({
            "version": "anterior", "topic_id": old, "topic_id_final": old if old in kept_old else "", "estado": state,
            "topic_id_correspondiente": counterpart,
            "jaccard": round(jaccard(old, counterpart), 4) if counterpart != "" else 0.0,
            "documentos": total_old[old], "documentos_en_ambas_versiones": old_size[old],
            "origen_o_destino": " | ".join(
                f"{'sin tema' if new < 0 else f'T{new}'}: {both}" for both, new in targets),
        })
    return rows, mapping


def summarize(rows: list[dict[str, Any]], previous: dict[str, int], current: dict[str, int]) -> dict[str, Any]:
    new = Counter(row["estado"] for row in rows if row["version"] == "nueva")
    old = Counter(row["estado"] for row in rows if row["version"] == "anterior")
    shared = previous.keys() & current.keys()
    kept = {(row["topic_id_correspondiente"], row["topic_id"]) for row in rows
            if row["version"] == "nueva" and row["estado"] == "mantenido"}
    clustered = [doc for doc in shared if previous[doc] >= 0]
    return {
        "documentos_compartidos": len(shared), "documentos_agregados": len(current.keys() - shared),
        "documentos_retirados": len(previous.keys() - shared),
        "temas_anteriores": sum(old.values()), "temas_nuevos": sum(new.values()),
        "nueva": {state: new[state] for state in ("mantenido", "dividido", "fusionado", "nuevo")},
        "anterior": {state: old[state] for state in ("mantenido", "dividido", "fusionado", "disuelto")},
        "documentos_con_tema_que_conservan_tema": round(
            sum((previous[doc], current[doc]) in kept for doc in clustered) / max(len(clustered), 1), 4),
    }


def remap_directory(directory: Path, mapping: dict[int, int]) -> int:
    """Aplica los identificadores finales a todos los CSV de la solución."""
    ids = {str(old): str(new) for old, new in mapping.items()}
    # En la jerarquía aglomerativa los nodos internos se numeran a continuación de los temas.
    offset = max(mapping.values()) - max(mapping)

    def topic(value: str) -> str:
        if not re.fullmatch(r"-?\d+(\.0)?", value):
            return value
        number = str(int(float(value)))
        return number if number == "-1" else ids[number]

    def node(value: str) -> str:
        return ids.get(value) or str(int(value) + offset)

    pending: list[tuple[Path, list[dict[str, str]], list[str]]] = []
    for path in sorted(directory.glob("*.csv")):
        rows = read_csv(path)
        if not rows or path.name == "stability.csv":  # describe configuraciones, no temas
            continue
        columns = list(rows[0])
        if path.name == "agglomerative_hierarchy.csv":
            for row in rows:
                for column in ("Parent_ID", "Child_Left_ID", "Child_Right_ID"):
                    row[column] = node(row[column])
                row["Topics"] = str([int(ids[str(item)]) for item in json.loads(row["Topics"])])
        else:
            unknown = {name for name in columns if "topic" in name} - ID_COLUMNS - OTHER_TOPIC_COLUMNS - {"subtopic_id"}
            if unknown:
                raise ValueError(f"{path.name}: columnas de tema sin regla de renumeración: {sorted(unknown)}")
            for row in rows:
                for column in ID_COLUMNS.intersection(columns):
                    row[column] = topic(row[column])
                if row.get("subtopic_id"):
                    parent, _, local = row["subtopic_id"].partition(".")
                    row["subtopic_id"] = f"{ids[parent]}.{local}"
        pending.append((path, rows, columns))
    for path, rows, columns in pending:
        write_csv(path, rows, columns)
    return len(pending)


def write_report(path: Path, rows: list[dict[str, Any]], summary: dict[str, Any], keep: float, share: float,
                 previous: str, applied: bool) -> None:
    lines = [
        "# Correspondencia entre versiones de BERTopic", "",
        f"Versión anterior: `{previous}`. Un tema se mantiene con Jaccard ≥ {keep:g} sobre las publicaciones presentes "
        f"en ambas versiones. Hay fusión o división cuando pasa al menos el {share:.0%} de los documentos.", "",
        f"Identificadores {'aplicados' if applied else 'propuestos, no aplicados'} a la solución preferida.", "",
        "| Medida | Valor |", "|---|---|",
        *(f"| {key.replace('_', ' ')} | {', '.join(f'{k}: {v}' for k, v in value.items()) if isinstance(value, dict) else value} |"
          for key, value in summary.items()), "",
    ]
    for version, title in (("nueva", "Temas de la versión nueva"), ("anterior", "Temas de la versión anterior")):
        lines += [f"## {title}", "", "| Tema | Id final | Estado | Corresponde a | Jaccard | Documentos | "
                  f"{'Origen' if version == 'nueva' else 'Destino'} | Términos |", "|---|---|---|---|---|---|---|---|"]
        lines += [
            f"| {row['topic_id']} | {row['topic_id_final']} | {row['estado']} | {row['topic_id_correspondiente']} | "
            f"{row['jaccard']} | {row['documentos']} | {row['origen_o_destino'].replace(' | ', '; ')} | "
            f"{row['terminos'].replace(' | ', ', ')} |" for row in rows if row["version"] == version]
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


LABELS = Path("config/topic_labels.csv")
LABEL_MODEL = "BERTopic-METADATA-MULTILINGUAL"


def inherit_labels(labels: list[dict[str, str]], topics: list[dict[str, str]], kept: set[int],
                   old_hash: str, new_hash: str) -> list[dict[str, str]]:
    """Títulos que los temas mantenidos conservan en el reajuste, con su estado de validación.

    ``kept`` son los identificadores mantenidos, ya definitivos. Los temas nuevos no
    heredan título: el sitio les arma uno provisorio con sus términos.
    """
    if old_hash == new_hash:
        return []
    done = {row["topic_id"] for row in labels if row["model"] == LABEL_MODEL and row["model_corpus_hash"] == new_hash}
    current = {str(int(row["topic_id"])): row for row in topics}
    return [{**row, "model_corpus_hash": new_hash,
             "descriptor_automatic": current[row["topic_id"]].get("automatic_label", ""),
             "document_count": current[row["topic_id"]].get("document_count", "")}
            for row in labels
            if row["model"] == LABEL_MODEL and row["model_corpus_hash"] == old_hash and row["human_label"]
            and row["topic_id"] in current and int(row["topic_id"]) in kept and row["topic_id"] not in done]


def unstable(previous: dict[str, int], current: dict[str, int], agreement: float, largest: float) -> str:
    """Motivo para no publicar el reajuste, o cadena vacía.

    Unos pocos artículos nuevos no pueden rehacer todos los grupos: si eso pasa, el
    cambio viene del algoritmo y no de la literatura.
    """
    both = [doc for doc in previous.keys() & current.keys() if previous[doc] >= 0 and current[doc] >= 0]
    pairs = Counter((previous[doc], current[doc]) for doc in both)
    choose = lambda values: sum(n * (n - 1) / 2 for n in values)
    index, old, new = choose(pairs.values()), choose(Counter(previous[d] for d in both).values()), choose(Counter(current[d] for d in both).values())
    total = choose([len(both)])
    expected = old * new / total if total else 0
    ari = (index - expected) / ((old + new) / 2 - expected) if (old + new) / 2 != expected else 1.0
    sizes = Counter(topic for topic in current.values() if topic >= 0)
    share = max(sizes.values(), default=0) / max(1, len(current))
    if not sizes:
        return "el reajuste no formó temas"
    if share > largest:
        return f"un solo tema reúne el {share:.0%} de los artículos"
    if ari < agreement:
        return f"los temas coinciden poco con los anteriores (ARI {ari:.2f}, mínimo {agreement:g})"
    return ""


def fitted_hash(source: str, config: dict[str, Any]) -> str:
    path = preferred_dir(config) / "effective_configuration.json"
    text = path.read_text(encoding="utf-8") if source == "" else subprocess.run(
        ["git", "show", f"{source}:{path.as_posix()}"], check=True, capture_output=True).stdout.decode("utf-8")
    return json.loads(text).get("corpus_hash", "")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/topic_modeling.yml")
    parser.add_argument("--previous", default="HEAD", help="Commit o carpeta de la versión anterior.")
    parser.add_argument("--current", help="Commit o carpeta de la versión nueva (por defecto, la solución preferida).")
    parser.add_argument("--output-dir", help="Por defecto, la carpeta que contiene la solución preferida.")
    parser.add_argument("--guard", action="store_true",
                        help="Si el reajuste cambia los temas más de lo admisible, restaura la versión anterior.")
    parser.add_argument("--apply", action="store_true", help="Renumera los CSV de la solución preferida.")
    args = parser.parse_args()
    if args.apply and args.current:
        parser.error("--apply solo actúa sobre la solución preferida; no se combina con --current")
    config = load_config(args.config)
    cfg = config["bertopic"].get("version_alignment", {})
    keep, share = float(cfg.get("keep_id_jaccard", 0.5)), float(cfg.get("split_merge_share", 0.5))
    model_dir = preferred_dir(config)
    output = Path(args.output_dir) if args.output_dir else model_dir.parent
    previous, old_terms = load_version(args.previous, config)
    current, new_terms = load_version(args.current or str(model_dir), config)
    if args.guard:
        reason = unstable(previous, current, float(cfg.get("minimum_agreement", 0.6)), float(cfg.get("largest_topic_share", 0.25)))
        if reason:
            print(f"::warning title=Temas sin cambios::Se conserva la versión anterior: {reason}")
            subprocess.run(["git", "checkout", args.previous, "--", str(model_dir.parent)], check=True)
            return
    table = output / "correspondencia_temas.csv"
    # Los identificadores de reajustes anteriores no se reutilizan, aunque su tema ya no exista.
    used = [int(row["topic_id_final"]) for row in read_csv(table)
            if row["topic_id_final"] and row["ids_aplicados"] == "True"]
    rows, mapping = align(previous, current, keep=keep, share=share, highest_used=max(used, default=-1))
    for row in rows:
        terms = new_terms if row["version"] == "nueva" else old_terms
        row["terminos"] = " | ".join(terms.get(row["topic_id"], "").split(" | ")[:6])
        row["ids_aplicados"] = args.apply
    summary = summarize(rows, previous, current)
    if args.apply:
        remap_directory(model_dir, mapping)
        if LABELS.exists() and not Path(args.previous).is_dir():
            labels = read_csv(LABELS)
            kept = {int(row["topic_id_final"]) for row in rows if row["version"] == "nueva" and row["estado"] == "mantenido"}
            inherited = inherit_labels(labels, read_csv(model_dir / "topics.csv"), kept,
                                       fitted_hash(args.previous, config), fitted_hash("", config))
            write_csv(LABELS, labels + inherited, list(labels[0]))
            summary["titulos_heredados"] = len(inherited)
        history = output / "evolucion_temas.csv"
        stamp = date.today().isoformat()
        names = {row["topic_id"]: row["human_label"] for row in (read_csv(LABELS) if LABELS.exists() else [])
                 if row["model_corpus_hash"] == fitted_hash("", config)}
        write_csv(history, read_csv(history) + [
            {"fecha": stamp, "topic_id": row["topic_id_final"] if row["version"] == "nueva" else row["topic_id"],
             "titulo": names.get(str(row["topic_id_final"]), ""), "estado": row["estado"],
             "documentos": row["documentos"] if row["version"] == "nueva" else 0, "terminos": row["terminos"]}
            for row in rows if row["version"] == "nueva" or row["estado"] != "mantenido"],
            ["fecha", "topic_id", "titulo", "estado", "documentos", "terminos"])
    write_csv(table, rows, FIELDS)
    write_report(output / "correspondencia_temas.md", rows, summary, keep, share, args.previous, args.apply)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
