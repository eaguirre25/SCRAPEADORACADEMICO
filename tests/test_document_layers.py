import csv
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pytest

import citation_network as cn
import document_similarity as ds
from keyword_network import build_network, normalize_label, read_rules
from topic_modeling.identifiers import stable_document_id

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_document_layers as layers  # noqa: E402

STEM = "Robotics workshops and coding clubs strengthened computational thinking among girls."
STEM2 = "Coding clubs and robotics workshops widened computational thinking opportunities for girls."
MEALS = "Nutrition vouchers and canteen menus reduced anaemia in coastal villages."


def record(key, title, abstract="", **extra):
    return {"record_id": key, "title": title, "abstract": abstract, "keywords": "", **extra}


CORPUS = [
    record("z", "School leadership and robotics clubs", STEM),
    record("a", "Principals supporting robotics clubs", STEM2),
    record("m", "School canteen menus", MEALS),
    record("k", "School leadership"),
    record("b", "Educational leadership and school management"),
]


def test_links_specific_content_and_leaves_field_vocabulary_isolated():
    ids, records = ds.ordered_records(CORPUS)
    edges, audit = ds.build_content_layer(records)
    assert ids == ["a", "b", "k", "m", "z"]
    assert [(e[0], e[1]) for e in edges] == [(0, 4)]
    i, j, weight, detail = edges[0]
    assert i < j and 0.2 <= weight <= 1 and 1 <= len(detail) <= 5
    assert any("robotics" in term or "coding" in term for term in detail)
    assert audit["isolated"] == 3 and audit["connected"] == 2


def test_order_matches_keyword_network():
    assert ds.ordered_records(CORPUS)[0] == build_network(CORPUS, read_rules())[0]
    with pytest.raises(ValueError):
        ds.ordered_records([record("a", "x"), record("a", "y")])


def test_sentence_repeated_across_chapters_does_not_link_them():
    blurb = "Quimeras luminosas atraviesan archipiélagos imaginarios sin brújula."
    chapters = [record(str(i), t, blurb) for i, t in enumerate(("Alfa ventana", "Beta martillo", "Gamma tortuga"))]
    edges, audit = ds.build_content_layer(chapters)
    assert edges == [] and audit["records_with_repeated_sentences"] == 3


def test_same_title_is_flagged_as_possible_duplicate():
    pair = [record("a", "Robotics clubs for girls", STEM), record("b", "Robotics Clubs for Girls", STEM)]
    assert ds.build_content_layer(pair)[0][0][3][0] == ds.DUPLICATE_LABEL


def test_mutual_neighbours_respect_k_and_threshold():
    neighbours = [[(1, .9), (2, .8)], [(0, .9), (2, .3)], [(0, .8), (1, .3)]]
    assert ds.mutual_pairs(neighbours, 1, .2) == [(0, 1, .9)]
    assert ds.mutual_pairs(neighbours, 2, .5) == [(0, 1, .9), (0, 2, .8)]


def test_nearest_ignores_self_and_zero_similarity():
    x = np.array([[1, 0], [1, 0], [0, 1], [0, 0]], dtype=np.float32)
    assert ds.nearest(x, 3) == [[(1, 1.0)], [(0, 1.0)], [], []]


def test_non_latin_function_words_are_ignored():
    pair = [record("a", "على إلى التي هذه إدارة"), record("b", "على إلى التي هذه إدارة مدارس")]
    assert ds.build_content_layer(pair)[0] == []


def write_cache(root, records, vectors):
    folder = root / "embeddings"
    folder.mkdir(parents=True)
    np.save(folder / "x.npy", np.array(vectors, dtype=np.float32))
    (folder / "x.json").write_text(json.dumps({
        "document_ids": [stable_document_id(r) for r in records], "embedding_model": "prueba"}), encoding="utf-8")


def test_cached_embeddings_are_aligned_and_link_across_languages(tmp_path):
    source = [record("b", "Gestão da merenda"), record("a", "School meals"), record("c", "Otra cosa")]
    write_cache(tmp_path, source, [[2, 0], [2, .1], [0, 1]])
    _, records = ds.ordered_records(source)
    vectors, note = ds.find_cached_embeddings(records, tmp_path)
    assert "prueba" in note
    edges, audit = ds.build_content_layer(records, embeddings=vectors)
    assert [(e[0], e[1]) for e in edges] == [(0, 1)]
    assert edges[0][3] == [ds.EMBEDDING_LABEL] and audit["method"] == "embeddings"


def test_embeddings_missing_or_with_low_coverage_are_rejected(tmp_path):
    assert ds.find_cached_embeddings(CORPUS, tmp_path)[0] is None
    write_cache(tmp_path, CORPUS[:1], [[1, 0]])
    assert ds.find_cached_embeddings(CORPUS, tmp_path)[0] is None


def write_references(path, rows):
    with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["record_id", "openalex_id", "referenced_works"])
        w.writerows(rows)


def refs(*numbers):
    return ";".join(f"https://openalex.org/W{n}" for n in numbers)


def test_direct_citations_and_coupling(tmp_path):
    path = tmp_path / "refs.csv.gz"
    write_references(path, [
        ["a", "https://openalex.org/W1", refs(10, 11, 12, 13, 14)],
        ["b", "W2", "W10;W11;W12;W20;W21"],
        ["c", "W3", "W1;W3"],            # cita a «a»; la autocita se descarta
        ["d", "W1", refs(10, 11, 12, 13, 14)],  # mismo trabajo que «a»
        ["e", "", ""],
    ])
    data = cn.read_references(path)
    assert data["c"][1] == {"W1"}
    edges, audit = cn.build_citation_layer(["a", "b", "c", "d", "e"], data)
    assert edges == [
        [0, 1, .6, ["3 referencias en común"]], [0, 2, 1.0, ["cita directa"]],
        [1, 3, .6, ["3 referencias en común"]], [2, 3, 1.0, ["cita directa"]]]
    assert audit["direct_citations"] == 2 and audit["isolated"] == 1


def test_short_reference_lists_do_not_couple():
    data = {"a": ("W1", {"W8", "W9"}), "b": ("W2", {"W8", "W9"})}
    assert cn.build_citation_layer(["a", "b"], data)[0] == []


def test_coupling_cap_keeps_strongest():
    common = {f"W{i}" for i in range(100, 110)}
    data = {f"r{i}": (f"W{i}", common | {f"W{200 + i * 10 + e}" for e in range(i)}) for i in range(6)}
    edges, _ = cn.build_citation_layer(sorted(data), data, max_per_document=1)
    assert [0, 1] in [e[:2] for e in edges] and len(edges) < 15


def test_references_file_missing_or_malformed(tmp_path):
    assert cn.read_references(tmp_path / "no.csv.gz") is None
    bad = tmp_path / "bad.csv"
    bad.write_text("record_id,x\na,b\n", encoding="utf-8")
    with pytest.raises(ValueError):
        cn.read_references(bad)


def test_script_writes_contract_and_detects_stale_order(tmp_path):
    def save(rows):
        with open(tmp_path / "m.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(CORPUS[0]))
            w.writeheader()
            w.writerows(rows)
    save(CORPUS)
    base = ["--records", str(tmp_path / "m.csv"), "--references", str(tmp_path / "r.csv.gz"),
            "--out", str(tmp_path / "out"), "--audit", str(tmp_path / "audit.json")]
    assert layers.main(base) == 0
    out = tmp_path / "out"
    manifest = json.loads((out / "layers-manifest.json").read_text(encoding="utf-8"))
    assert [x["id"] for x in manifest["layers"]] == ["content"] and not (out / "edges-citation.json").exists()
    write_references(tmp_path / "r.csv.gz", [["a", "W1", "W2"], ["z", "W2", ""]])
    assert layers.main(base) == 0
    manifest = json.loads((out / "layers-manifest.json").read_text(encoding="utf-8"))
    assert [x["id"] for x in manifest["layers"]] == ["content", "citation"]
    assert all(set(x) == {"id", "label", "file", "edges", "connected", "isolated", "method", "threshold"}
               for x in manifest["layers"])
    assert json.loads((out / "edges-citation.json").read_text(encoding="utf-8")) == [[0, 4, 1.0, ["cita directa"]]]
    assert layers.main([*base, "--check"]) == 0
    save(CORPUS[1:])
    assert layers.main([*base, "--check"]) == 1


def test_oversized_citation_layer_is_trimmed_instead_of_blocking_the_site(tmp_path, monkeypatch):
    rows = [record(f"r{i:02}", f"Title {i}") for i in range(30)]
    with open(tmp_path / "m.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    write_references(tmp_path / "r.csv.gz", [[r["record_id"], f"W{i + 1}", "W101;W102;W103;W104;W105" + ";W1" * bool(i)]
                                             for i, r in enumerate(rows)])
    monkeypatch.setattr(layers, "MAX_BYTES", 6000)
    assert layers.main(["--records", str(tmp_path / "m.csv"), "--references", str(tmp_path / "r.csv.gz"),
                        "--out", str(tmp_path / "out"), "--audit", str(tmp_path / "audit.json")]) == 0
    audit = json.loads((tmp_path / "audit.json").read_text(encoding="utf-8"))["citation"]
    assert audit["direct_citations"] == 29 and audit["max_coupling_per_document"] < cn.MAX_COUPLING_PER_DOCUMENT
    assert (tmp_path / "out/edges-citation.json").stat().st_size <= 6000


def test_published_content_layer_is_consistent():
    if not (Path(__file__).resolve().parents[1] / "docs/data/edges-content.json").exists():
        __import__("pytest").skip("la capa se genera al publicar")
    root = Path(__file__).resolve().parents[1] / "docs/data"
    edges = json.loads((root / "edges-content.json").read_text(encoding="utf-8"))
    layer = json.loads((root / "layers-manifest.json").read_text(encoding="utf-8"))["layers"][0]
    assert layer["edges"] == len(edges) and layer["connected"] == len({i for e in edges for i in e[:2]})
    assert all(i < j and 0 < w <= 1 and 1 <= len(d) <= 5 for i, j, w, d in edges)
    assert len({(e[0], e[1]) for e in edges}) == len(edges)


def test_thesaurus_proposals_are_valid_and_do_not_override_current_rules():
    path = Path("config/keyword_thesaurus_propuestas.csv")
    current, proposed = read_rules(), read_rules(path)
    assert not set(current) & set(proposed)
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            assert row["reason"] and int(row["documents_affected"]) > 0 and row["status"] == "proposed"
            # Una cadena alias → alias dejaría uniones a medias.
            assert row["action"] == "exclude" or normalize_label(row["canonical"]) not in set(proposed)
