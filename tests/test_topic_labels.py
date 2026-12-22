from topic_modeling.topic_labels import automatic_label, resolve_label


def test_human_label_takes_precedence():
    human = {("stm", "2"): {"human_label": "Liderazgo distribuido", "label_status": "validated", "label_notes": "revisado"}}
    result = resolve_label("stm", 2, automatic_label(["school", "leadership"]), human)
    assert result["topic_label"] == "Liderazgo distribuido"
    assert result["label_status"] == "validated"


def test_proposed_labels_are_bound_to_one_model_version():
    import csv
    for path in ("config/topic_labels.csv",):
        with open(path, encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        keys = [(row["model_corpus_hash"], row["model"], row["topic_id"]) for row in rows]
        assert len(keys) == len(set(keys)) and all(all(key) for key in keys)
        for row in rows:
            if row["confidence"]:
                assert row["descriptor_automatic"] and int(row["document_count"]) > 0 and row["supporting_titles"]
                assert len(row["human_label"].split()) <= 6
