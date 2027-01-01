"""BERTopic congelado con un corpus que sigue creciendo."""
import gzip
import hashlib
import json
import sys
import types
from pathlib import Path

import numpy as np
import pytest
import yaml

from scripts.align_topic_versions import align, remap_directory, summarize
from scripts.assign_new_documents import assign, calibrate, held_out_scores
from topic_modeling.corpus_builder import read_csv, write_csv
from topic_modeling.evaluation_metrics import recompute_evaluation
from topic_modeling.topic_comparison import compare_models

ROOT = Path(__file__).resolve().parents[1]
THEMES = [
    "school leadership principal vision instructional improvement",
    "inclusive education disability participation diversity support",
    "digital technology platform artificial intelligence learning",
]


class SubstituteEncoder:
    """Bolsa de palabras proyectada: reemplaza al modelo de Hugging Face."""
    salt = ""

    def __init__(self, *args, **kwargs):
        pass

    def encode(self, texts, **kwargs):
        def word(token):
            seed = int(hashlib.sha256((self.salt + token).encode()).hexdigest()[:8], 16)
            return np.random.default_rng(seed).normal(size=64)
        vectors = np.array([sum((word(token) for token in text.lower().split()), np.full(64, 1e-9)) for text in texts])
        return (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).astype(np.float32)


def _row(name, text, record=None):
    return {
        "document_id": name, "publication_document_id": name, "record_id": record or f"rec-{name}",
        "title": f"{text} {name}", "title_text": text, "abstract": text, "abstract_text": text, "keywords_text": "",
        "text_for_modeling": text, "text_for_vectorizer": text, "year": "2024", "language": "en",
        "source": "fixture", "relevance_status": "included", "relevance_score": "1",
    }


def _themed(name, topic, rng):
    words = THEMES[topic].split()
    return _row(name, " ".join(rng.permutation(words)[:5]) + f" case{rng.integers(6)}")


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "sentence_transformers",
                        types.SimpleNamespace(SentenceTransformer=SubstituteEncoder))
    config = yaml.safe_load((ROOT / "config/topic_modeling.yml").read_text(encoding="utf-8"))
    config["paths"].update(output_root=str(tmp_path / "out"), cache_root=str(tmp_path / "cache"))
    config["bertopic"].update(min_df=1, max_df=1.0)
    root = tmp_path / "out"
    model = root / "bertopic/metadata_multilingual/preferred_solution"
    rng = np.random.default_rng(1)
    rows = [_themed(f"d{topic}-{i}", topic, rng) for topic in range(3) for i in range(20)]
    labels = np.repeat([0, 1, 2], 20)
    corpus = root / "corpus/modeling_corpus_metadata.csv"
    write_csv(corpus, rows)

    from topic_modeling.embeddings import load_or_create_metadata_embeddings
    vectors = np.asarray(load_or_create_metadata_embeddings(rows, config)[0])
    centroids = np.vstack([vectors[labels == topic].mean(axis=0) for topic in range(3)])
    centroids /= np.linalg.norm(centroids, axis=1, keepdims=True)
    similarity = vectors @ centroids.T
    order = np.argsort(-similarity, axis=1)
    write_csv(model / "document_topics.csv", [{
        "document_id": row["document_id"], "publication_document_id": row["document_id"], "model": "BERTopic",
        "corpus": "metadata", "topic_id": int(label), "language": "en", "title": row["title"],
        "topic_probability": 1, "hdbscan_membership_strength": 1, "silhouette": 0.5, "distance_to_centroid": 0.1,
        "is_ambiguous": False, "is_outlier": False,
        "nearest_topic": order[i, 0], "nearest_centroid_similarity": similarity[i, order[i, 0]],
        "second_nearest_topic": order[i, 1], "second_nearest_centroid_similarity": similarity[i, order[i, 1]],
        "semantic_distance_to_centroid": 1 - similarity[i, label],
    } for i, (row, label) in enumerate(zip(rows, labels))])
    write_csv(model / "topics.csv", [{
        "model": "BERTopic", "corpus": "metadata", "language": "multilingual", "topic_id": topic,
        "top_words": " | ".join(THEMES[topic].split()), "document_count": 20, "prevalence": 33.3,
    } for topic in range(3)])
    write_csv(model / "topic_words.csv", [
        {"topic_id": topic, "rank": rank, "term": term, "weight": 1 / rank}
        for topic in range(3) for rank, term in enumerate(THEMES[topic].split(), 1)])
    (model / "effective_configuration.json").write_text(
        json.dumps({"corpus_hash": hashlib.sha256(corpus.read_bytes()).hexdigest()}), encoding="utf-8")
    return types.SimpleNamespace(config=config, root=root, model=model, rows=rows, corpus=corpus, rng=rng,
                                 vectors=vectors, labels=labels)


def _keep_fit_corpus(frozen):
    (frozen.model / "fit_corpus.csv.gz").write_bytes(gzip.compress(frozen.corpus.read_bytes()))


def test_evaluation_accepts_a_corpus_newer_than_the_frozen_model(frozen):
    _keep_fit_corpus(frozen)
    renamed = {**frozen.rows[0], "document_id": "doi:10.1/x"}
    write_csv(frozen.corpus, [renamed, *frozen.rows[2:], _themed("alta", 1, frozen.rng)])
    status = recompute_evaluation(frozen.config)["frozen_model"]
    assert status["fit_corpus_status"] == "exact"
    assert (status["nuevo_sin_modelar"], status["retirado_del_corpus"], status["identificador_actualizado"]) == (1, 1, 1)
    drift = {row["estado"]: row for row in read_csv(frozen.root / "evaluation/frozen_corpus_drift.csv")}
    assert drift["nuevo_sin_modelar"]["document_id"] == "alta"
    assert drift["identificador_actualizado"]["document_id_modelado"] == "d0-0"
    run = read_csv(frozen.root / "evaluation/model_runs.csv")[0]
    assert run["corpus_hash"] == json.loads((frozen.model / "effective_configuration.json").read_text())["corpus_hash"]


def test_first_evaluation_preserves_the_fit_corpus_before_it_is_replaced(frozen):
    recompute_evaluation(frozen.config)
    assert gzip.decompress((frozen.model / "fit_corpus.csv.gz").read_bytes()) == frozen.corpus.read_bytes()


def test_without_the_fit_corpus_small_losses_warn_and_large_ones_fail(frozen, capsys):
    write_csv(frozen.corpus, [*frozen.rows[1:], _themed("alta", 1, frozen.rng)])
    assert recompute_evaluation(frozen.config)["frozen_model"]["fit_corpus_status"] == "intersection"
    assert "::warning::" in capsys.readouterr().err
    write_csv(frozen.corpus, frozen.rows[20:])
    with pytest.raises(ValueError, match="40 de los 60 documentos"):
        recompute_evaluation(frozen.config)


def test_fit_corpus_with_other_documents_is_still_an_error(frozen):
    docs = read_csv(frozen.model / "document_topics.csv")
    write_csv(frozen.model / "document_topics.csv", docs[1:])
    with pytest.raises(ValueError, match="one-to-one"):
        recompute_evaluation(frozen.config)


def test_comparison_reports_stm_documents_missing_from_frozen_model(frozen):
    stm = frozen.root / "stm/metadata_en_corrected"
    write_csv(stm / "document_topics.csv", [
        {"document_id": name, "topic_id": 1, "topic_probability": 0.9} for name in ("d0-0", "d0-1", "alta")])
    write_csv(stm / "topics.csv", [{"topic_id": 1, "model": "STM", "top_words": "school"}])
    result = compare_models(frozen.config)
    assert (result["shared_documents"], result["stm_documents_not_in_bertopic"]) == (2, 1)


def test_held_out_similarity_matches_recomputed_centroids(frozen):
    scores = held_out_scores(read_csv(frozen.model / "document_topics.csv"))
    for index in (0, 25, 59):
        keep = np.arange(60) != index
        centroids = np.vstack([frozen.vectors[keep & (frozen.labels == topic)].mean(axis=0) for topic in range(3)])
        centroids /= np.linalg.norm(centroids, axis=1, keepdims=True)
        values = np.sort(centroids @ frozen.vectors[index])
        assert scores["similarity"][index] == pytest.approx(values[-1], abs=1e-4)
        assert scores["margin"][index] == pytest.approx(values[-1] - values[-2], abs=1e-4)


def test_new_documents_are_assigned_without_touching_the_model(frozen):
    _keep_fit_corpus(frozen)
    before = {path.name: path.read_bytes() for path in frozen.model.iterdir()}
    added = [_themed(f"alta-{topic}", topic, frozen.rng) for topic in range(3)]
    foreign = _row("ajena", "volcano basalt eruption magma lava")
    renamed = {**frozen.rows[0], "document_id": "doi:10.1/x"}
    write_csv(frozen.corpus, [renamed, *frozen.rows[1:], *added, foreign])
    result = assign(frozen.config)
    rows = {row["document_id"]: row for row in
            read_csv(frozen.model.parent / "nuevas_asignaciones.csv")}
    assert [rows[f"alta-{topic}"]["topic_id"] for topic in range(3)] == ["0", "1", "2"]
    assert rows["ajena"]["topic_id"] == "-1"
    assert rows["doi:10.1/x"]["topic_id"] == "0" and "identificador" in rows["doi:10.1/x"]["metodo"]
    assert {row["estado"] for row in rows.values()} == {"asignación provisoria"}
    assert rows["alta-0"]["record_id"] == "rec-alta-0"
    assert (result["altas"], result["ubicadas"]) == (4, 3)
    assert before == {path.name: path.read_bytes() for path in frozen.model.iterdir() if path.name in before}


def test_embeddings_from_another_model_are_rejected(frozen, monkeypatch):
    _keep_fit_corpus(frozen)
    write_csv(frozen.corpus, [*frozen.rows, _themed("alta", 1, frozen.rng)])
    monkeypatch.setattr(SubstituteEncoder, "salt", "otro")
    monkeypatch.setitem(frozen.config["paths"], "cache_root", str(frozen.root / "otra-cache"))
    docs = read_csv(frozen.model / "document_topics.csv")
    for row in docs:
        row["nearest_centroid_similarity"] = float(row["nearest_centroid_similarity"]) - 0.1
    write_csv(frozen.model / "document_topics.csv", docs)
    with pytest.raises(ValueError, match="no reproducen los del ajuste"):
        assign(frozen.config)


def test_threshold_counts_misplaced_outliers_as_errors():
    def doc(topic, best, second):
        return {"topic_id": topic, "nearest_topic": 0, "nearest_centroid_similarity": best, "second_nearest_topic": 1,
                "second_nearest_centroid_similarity": second,
                "semantic_distance_to_centroid": 1 - best if topic == 0 else ""}
    docs = [doc(0, 0.9, 0.7) for _ in range(100)] + [doc(-1, 0.9, 0.85) for _ in range(100)]
    result = calibrate(docs, {"project": {"seed": 1}, "bertopic": {"new_documents": {"minimum_precision": 0.9}}})
    assert result["margen_minimo"] > 0.05
    assert result["validacion_cruzada"]["outliers_ubicados_por_error"] == 0


def test_alignment_keeps_ids_and_classifies_changes():
    previous, current = {}, {}

    def block(prefix, size, old, new):
        for index in range(size):
            previous[f"{prefix}{index}"], current[f"{prefix}{index}"] = old, new
    block("same", 10, 0, 3)
    block("split-a", 5, 1, 0)
    block("split-b", 5, 1, 1)
    block("merge-a", 4, 2, 2)
    block("merge-b", 4, 3, 2)
    block("merge-c", 4, 4, 2)
    block("fresh", 6, -1, 4)
    rows, mapping = align(previous, current, keep=0.6, highest_used=9)
    state = {(row["version"], row["topic_id"]): row["estado"] for row in rows}
    assert mapping[3] == 0
    assert sorted(mapping[new] for new in (0, 1, 2, 4)) == [10, 11, 12, 13]
    assert [state["nueva", topic] for topic in range(5)] == ["dividido", "dividido", "fusionado", "mantenido", "nuevo"]
    assert state["anterior", 1] in {"dividido", "fusionado"}
    assert {state["anterior", topic] for topic in (2, 3, 4)} == {"fusionado"}
    assert summarize(rows, previous, current)["nueva"] == {"mantenido": 1, "dividido": 2, "fusionado": 1, "nuevo": 1}


def test_renumbering_is_consistent_across_files(tmp_path):
    write_csv(tmp_path / "topics.csv", [{"topic_id": topic} for topic in (-1, 0, 1)])
    write_csv(tmp_path / "document_topics.csv", [{"document_id": "a", "topic_id": 1, "suggested_topic": ""},
                                                 {"document_id": "b", "topic_id": -1, "suggested_topic": 0}])
    write_csv(tmp_path / "subtopics.csv", [{"macro_topic_id": 1, "subtopic_id": "1.0"}])
    write_csv(tmp_path / "agglomerative_hierarchy.csv", [
        {"Parent_ID": 2, "Topics": "[0, 1]", "Child_Left_ID": 0, "Child_Right_ID": 1}])
    remap_directory(tmp_path, {0: 7, 1: 0})
    assert [row["topic_id"] for row in read_csv(tmp_path / "topics.csv")] == ["-1", "7", "0"]
    assert [tuple(row.values()) for row in read_csv(tmp_path / "document_topics.csv")] == [("a", "0", ""), ("b", "-1", "7")]
    assert read_csv(tmp_path / "subtopics.csv")[0]["subtopic_id"] == "0.0"
    hierarchy = read_csv(tmp_path / "agglomerative_hierarchy.csv")[0]
    assert hierarchy["Topics"] == "[7, 0]" and int(hierarchy["Parent_ID"]) == 8
    write_csv(tmp_path / "nueva" / "extra.csv", [{"otro_topic": 1}])
    with pytest.raises(ValueError, match="otro_topic"):
        remap_directory(tmp_path / "nueva", {0: 7, 1: 0})


def test_published_model_keeps_its_fit_corpus():
    model = ROOT / "output/topic_models/bertopic/metadata_multilingual/preferred_solution"
    expected = json.loads((model / "effective_configuration.json").read_text(encoding="utf-8"))["corpus_hash"]
    assert hashlib.sha256(gzip.decompress((model / "fit_corpus.csv.gz").read_bytes())).hexdigest() == expected


def test_al_rearmar_no_queda_la_serie_temporal_de_la_solucion_anterior(tmp_path, monkeypatch):
    """Con la numeración vieja, align_topic_versions no encuentra el tema y se pierden horas de cálculo."""
    import json
    import sys

    from scripts import run_bertopic

    solucion = tmp_path / "bertopic/metadata_multilingual/preferred_solution"
    solucion.mkdir(parents=True)
    (solucion / "topics_over_time.csv").write_text("topic_id,year\n76,2020\n", encoding="utf-8")
    elegido = {"n_neighbors": 5, "n_components": 5, "min_dist": 0, "min_cluster_size": 9, "min_samples": 3,
               "cluster_selection_method": "eom"}
    (solucion.parent / "selected_parameters.json").write_text(json.dumps({"selected": elegido}), encoding="utf-8")
    config = {"paths": {"output_root": str(tmp_path)}, "bertopic": {"umap": {}, "hdbscan": {}}}
    monkeypatch.setattr(run_bertopic, "load_config", lambda *_: config)
    monkeypatch.setattr(run_bertopic, "run_bertopic", lambda *_, **__: {})
    monkeypatch.setattr(sys, "argv", ["run_bertopic.py", "--use-selected-parameters",
                                      "--output-name", "metadata_multilingual/preferred_solution"])
    run_bertopic.main()
    assert not (solucion / "topics_over_time.csv").exists()
