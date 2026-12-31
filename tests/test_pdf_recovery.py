"""Recuperación de PDF nunca intentados y corpus de textos en partes."""
import csv
import gzip
import sys
from pathlib import Path

import main
from vinculos_pdf import PdfsEnDrive

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import corpus_partes  # noqa: E402


def record(n, **extra):
    return {"record_id": f"r{n}", "title": f"Gestión escolar número {n}", "authors": "Ana Pérez", "publication_year": "2024",
            "doi": f"10.1/{n}00000", "pdf_url": "", "is_oa": "False", "relevance_score": "1", **extra}


def test_recovery_takes_open_articles_first_and_alternates_sites():
    rows = [record(1), record(2, pdf_url="https://a.org/2"), record(3, pdf_url="https://a.org/3", relevance_score="9"),
            record(4, pdf_url="https://b.org/4"), record(5, pdf_url="https://b.org/5"), record(6, doi="")]
    known = PdfsEnDrive([{"filename": main.build_pdf_filename(rows[4]), "doi": ""}])
    assert [r["record_id"] for r in main.records_missing_pdf(rows, known, set())] == ["r3", "r4", "r2", "r1"]
    assert [r["record_id"] for r in main.records_missing_pdf(rows, known, {"r3", "r1"})] == ["r2", "r4"]


def test_pdf_is_recognized_by_name_or_doi():
    known = PdfsEnDrive([{"filename": "10.1_700000.pdf", "doi": ""}, {"filename": "x.pdf", "doi": "https://doi.org/10.1/800000"}])
    assert known.buscar(record(7)) and known.buscar(record(8)) and not known.buscar(record(9))


def test_corpus_is_split_joined_and_linked_without_losing_rows(tmp_path):
    import random
    rng = random.Random(1)
    fields = ["filename", "doi", "titulo", "anio", "autores", "revista", "texto", "paginas", "status", "fecha_extraccion"]
    rows = [dict.fromkeys(fields, "") | {"filename": main.build_pdf_filename(record(n)), "status": "ok",
                                       "texto": "".join(rng.choices("abcdefgh ñ\n,\"", k=3000))} for n in range(200)]
    corpus_partes.write(tmp_path / "corpus.csv.gz", fields, rows)
    count = corpus_partes.partir(tmp_path, limit=60_000)
    before = {p.name: p.read_bytes() for p in corpus_partes.parts(tmp_path)}
    assert count == len(before) > 2 and max(map(len, before.values())) < 100_000
    with (tmp_path / "master_records.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(record(0)) + ["origin"])
        writer.writeheader()
        writer.writerows(record(n, origin="Revista") for n in range(150))
    assert corpus_partes.reunir(tmp_path) == (200, 0)
    corpus_partes.partir(tmp_path, limit=60_000)
    assert {p.name: p.read_bytes() for p in corpus_partes.parts(tmp_path)} == before
    assert corpus_partes.reunir(tmp_path, link=True) == (200, 150)
    with gzip.open(tmp_path / "corpus.csv.gz", "rt", encoding="utf-8", newline="") as handle:
        joined = list(csv.DictReader(handle))
    assert [r["texto"] for r in joined] == [r["texto"] for r in rows]
    assert joined[3]["doi"] == "10.1/3" + "00000" and joined[3]["titulo"] == "Gestión escolar número 3" and joined[180]["doi"] == ""


def test_pauses_expire_and_resolvers_are_independent():
    import time
    from pdf_resolver import PdfResolver, ID_RESOLVERS
    resolver = PdfResolver({})
    for host in [*ID_RESOLVERS, "example.org", "api.openalex.org"]:
        for _ in range(10):
            resolver._note_failure(host)
    assert not ID_RESOLVERS.intersection(resolver._paused_until)
    for host, limit in [("example.org", 600), ("api.openalex.org", 180)]:
        assert 0 < resolver._paused_until[host] - time.monotonic() <= limit


def test_retry_dates_survive_restart(tmp_path):
    from datetime import date, timedelta
    from pdf_resolver import RetryQueue, HOST_PAUSED, ANTIBOT
    path = tmp_path / "queue.csv"
    path.write_text("record_id,attempts,last_attempt,last_reason,status\nr1,1,2026-01-01,http_404,pendiente\n")
    queue = RetryQueue(path)
    assert queue.rows["r1"]["next_retry"] == "2026-01-03"
    assert queue.add(record(2), HOST_PAUSED) == 0
    queue.add(record(3), ANTIBOT)
    queue.save()
    saved = RetryQueue(path)
    # Un aplazado no gasta intentos, pero vuelve recién en la corrida del día siguiente.
    assert saved.rows["r2"]["next_retry"] == (date.today() + timedelta(days=1)).isoformat()
    assert saved.rows["r3"]["next_retry"] == (date.today() + timedelta(days=14)).isoformat()


def test_truncated_pdf_is_rejected(tmp_path):
    from pdf_resolver import is_local_pdf
    f = tmp_path / "bad.pdf"
    f.write_bytes(b"%PDF-1.4" + b"x" * 2000)
    assert not is_local_pdf(f)


def test_local_locations(tmp_path, monkeypatch):
    from pdf_resolver import cached_locations
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    with gzip.open("data/openalex_oa_locations.csv.gz", "wt") as f:
        f.write("record_id,pdf_urls\nr1,https://example.org/a.pdf\n")
    cached_locations.cache_clear()
    assert cached_locations()["r1"] == ["https://example.org/a.pdf"]
    cached_locations.cache_clear()


def test_truncated_names_require_review():
    from vinculos_pdf import clave
    a, b = record(1, title="x" * 95 + "1"), record(2, title="x" * 95 + "2")
    assert main.ambiguous_pdf_names([a, b]) == {clave(main.build_pdf_filename(a))}
    assert not main.ambiguous_pdf_names([a, a])


def test_dc_pdf_link():
    from pdf_resolver import parse_page
    _, links = parse_page('<meta name="DC.Identifier" content="/paper.pdf">', "https://example.org/p")
    assert "https://example.org/paper.pdf" in links


def test_drive_binary_identity(tmp_path):
    import pytest
    pytest.importorskip("googleapiclient")
    from drive_uploader import DriveUploader
    uploader = DriveUploader.__new__(DriveUploader)
    uploader._by_digest = {"900150983cd24fb0d6963f7d28e17f72": "file123"}
    f = tmp_path / "renamed.pdf"
    f.write_bytes(b"abc")
    assert uploader.same_content(f) == "file123"
    f.write_bytes(b"def")
    assert uploader.same_content(f) is None
