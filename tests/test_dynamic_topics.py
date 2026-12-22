"""Temas dinámicos: cambian por los artículos nuevos y conservan los títulos."""
import importlib.util
import json
import re
import unicodedata
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


align = load("align_topic_versions")
layout = load("build_network_layout")


def test_kept_topics_inherit_title_and_validation():
    row = {"model": align.LABEL_MODEL, "model_corpus_hash": "a", "label_status": "validated", "descriptor_automatic": "x", "document_count": "9"}
    labels = [{**row, "topic_id": "0", "human_label": "Uno"}, {**row, "topic_id": "1", "human_label": "Dos"}]
    topics = [{"topic_id": "0", "automatic_label": "x · y", "document_count": "12"}, {"topic_id": "7", "automatic_label": "z", "document_count": "5"}]
    new = align.inherit_labels(labels, topics, {0}, "a", "b")
    assert [(r["topic_id"], r["human_label"], r["label_status"], r["descriptor_automatic"], r["document_count"], r["model_corpus_hash"])
            for r in new] == [("0", "Uno", "validated", "x · y", "12", "b")]
    assert align.inherit_labels(labels + new, topics, {0}, "a", "b") == []


def test_guard_rejects_changes_that_new_articles_cannot_explain():
    before = {str(i): i % 10 for i in range(200)}
    assert align.unstable(before, {**before, "nuevo": 3}, 0.6, 0.25) == ""
    assert "coinciden poco" in align.unstable(before, {str(i): i // 20 for i in range(200)}, 0.6, 0.25)
    assert "un solo tema" in align.unstable(before, {str(i): 0 for i in range(200)}, 0.6, 0.25)


def test_similar_topics_are_drawn_closer():
    groups = [["a", "b"], ["a", "b", "c"], ["x", "y"], ["x", "y", "z"], ["p", "q"], ["p", "q", "r"]]
    topics = np.repeat(np.arange(6), 5)
    different = layout.topic_distances(topics, [groups[t] for t in topics], 6)
    at = layout.topic_map(np.full(6, 50.0), different)
    gap = np.hypot(*(at[:, None] - at[None]).transpose(2, 0, 1)) + np.eye(6) * 1e9
    assert [int(i) for i in gap.argmin(axis=1)] == [1, 0, 3, 2, 5, 4]
    assert np.sort(gap, axis=None)[0] >= 99


def test_every_topic_gets_a_provisional_title():
    source = (ROOT / "generate_dashboard.py").read_text(encoding="utf-8")
    block = source[source.index("COMMON_TERMS = {"):source.index("def topic_display_label(")]
    scope = {"re": re, "unicodedata": unicodedata}
    exec(block, scope)  # el generador es un script: no se puede importar sin ejecutarlo
    title = scope["provisional_title"]
    assert title("inclusiva · inclusive education · inclusión · rural") == "Inclusiva, rural"
    assert title("school · leadership") == "School, leadership"


def test_topic_refresh_uses_fixed_parameters():
    workflow = (ROOT / ".github/workflows/3-temas.yml").read_text(encoding="utf-8")
    assert "--guard" in workflow and "config/topic_labels.csv" in workflow
    folder = ROOT / "output/topic_models/bertopic/metadata_multilingual"
    assert json.loads((folder / "selected_parameters.json").read_text(encoding="utf-8"))["selected"]["min_cluster_size"]
