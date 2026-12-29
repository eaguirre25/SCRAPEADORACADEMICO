"""Búsqueda y extracción sin red: reintentos, paginación, fallos parciales y estado."""
import csv
import json
from argparse import Namespace
from datetime import date, timedelta

import pytest
import requests

import apa_citation
import main
import relevance_filter as rf
from scripts import backfill_openalex as backfill
from scripts import enrich_metadata


class Response:
    def __init__(self, status=200, data=None, content=b"", headers=None):
        self.status_code, self._data, self.content, self.headers = status, data, content, headers or {}

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


def work(n, **extra):
    return {"id": f"https://openalex.org/W{n}", "ids": {"doi": f"https://doi.org/10.1/{n}"},
            "title": f"Título {n} " + chr(97 + n % 26) * 30, "publication_year": 2026, "type": "article",
            "authorships": [{"author": {"display_name": f"Autora{n} Apellido{n}"}}],
            "keywords": [{"display_name": "Leadership"}],
            "biblio": {"volume": "12", "issue": "3", "first_page": "45", "last_page": "67"},
            "referenced_works": ["https://openalex.org/W900", "https://openalex.org/W901"], **extra}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name, file in (("MASTER_CSV", "master_records.csv"), ("SEEN_IDS_JSON", "seen_ids.json"),
                       ("RUN_REPORT_JSON", "scraper_run_report.json"),
                       ("OPENALEX_REFERENCES", "openalex_references.csv.gz"), ("PDFS_DIR", "pdfs")):
        monkeypatch.setattr(main, name, tmp_path / file)
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "CSV_FIELDS", list(main.CSV_FIELDS))
    monkeypatch.setattr(main, "SEARCH_TERMS", ["gestión escolar"])
    monkeypatch.setattr(main, "CONICET_SEARCH_TERMS", ["gestión escolar"])
    monkeypatch.setattr(main, "OAI_SEARCH_TERMS", ["gestión escolar"])
    monkeypatch.setattr(main.time, "sleep", lambda s: None)
    monkeypatch.setattr(backfill, "LOCATIONS", tmp_path / "loc.csv.gz")
    monkeypatch.delenv("OPENALEX_DESDE", raising=False)
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    return tmp_path


def page(works, cursor=None, count=None):
    return Response(data={"meta": {"count": len(works) if count is None else count, "next_cursor": cursor},
                          "results": works})


ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:os="http://a9.com/-/spec/opensearch/1.1/">
<os:totalResults>1</os:totalResults><entry><title>Gestion escolar en Lujan</title>
<link href="http://%s/handle/11336/1"/><published>2024-01-01</published></entry></feed>"""
OAI_EMPTY = b'<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><error code="noRecordsMatch">x</error></OAI-PMH>'


def oai_page(n, token=""):
    return f"""<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><ListRecords><record>
<header><identifier>oai:x:{n}</identifier></header><metadata>
<oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:title>Gestión escolar {n}</dc:title><dc:subject>escuela</dc:subject>
<dc:date>2025-02-02T10:00:00Z</dc:date><dc:date>2021-05</dc:date></oai_dc:dc></metadata></record>
<resumptionToken>{token}</resumptionToken></ListRecords></OAI-PMH>""".encode()


def serve(monkeypatch, openalex, others=None):
    calls = []

    def get(url, params=None, **kwargs):
        calls.append((url, dict(params or {})))
        if "openalex" in url:
            return openalex(params)
        if others:
            return others(url, params)
        return Response(content=OAI_EMPTY if "oai" in url else ATOM % url.split("/")[2].encode())
    monkeypatch.setattr(main.requests, "get", get)
    return calls


def report(repo):
    return json.loads((repo / "scraper_run_report.json").read_text(encoding="utf-8"))


def test_retries_transient_errors_and_honours_retry_after(monkeypatch):
    waits = []
    answers = iter([requests.ConnectionError("https://x?api_key=secreta"), Response(503),
                    Response(429, headers={"Retry-After": "30"}), Response(200)])

    def get(*a, **k):
        value = next(answers)
        if isinstance(value, Exception):
            raise value
        return value
    monkeypatch.setattr(main.requests, "get", get)
    monkeypatch.setattr(main.time, "sleep", waits.append)
    assert main.http_get("https://x").status_code == 200
    assert waits == [2, 4, 30]


def test_does_not_retry_client_errors_or_exhausted_quota(monkeypatch):
    calls = []
    monkeypatch.setattr(main.time, "sleep", lambda s: pytest.fail("no debe esperar"))
    for response, quota in ((Response(404), False), (Response(429, headers={"Retry-After": "40000"}), True)):
        monkeypatch.setattr(main.requests, "get", lambda *a, **k: calls.append(1) or response)
        with pytest.raises(main.SourceError) as error:
            main.http_get("https://x", {"api_key": "secreta"})
        assert error.value.quota is quota
        assert "secreta" not in str(error.value)
    assert len(calls) == 2


def test_recent_pass_follows_the_cursor_to_the_end(repo, monkeypatch):
    pages = {"*": page([work(1)], "b", 5), "b": page([work(2), work(3)], "c", 5), "c": page([work(4), work(5)], None, 5)}
    calls = serve(monkeypatch, lambda p: pages[p["cursor"]])
    monkeypatch.setattr(main, "MAX_PAGES_PER_TERM", 1)
    run = main.SourceRun()
    assert len(main.query_openalex("gestión escolar", "2026-01-01", run, recent=True)) == 5
    assert "title_and_abstract.search" in calls[0][1]["filter"] and "referenced_works" in calls[0][1]["select"]
    assert run.completa and run.terminos["gestión escolar"]["novedades"] == {"disponibles": 5, "descargados": 5}
    # La pasada por relevancia sigue acotada, y eso queda a la vista.
    assert len(main.query_openalex("gestión escolar", "2020-01-01", run)) == 1
    assert run.terminos["gestión escolar"]["relevancia"] == {"disponibles": 5, "descargados": 1}


def test_rejected_select_falls_back_to_full_records(repo, monkeypatch):
    serve(monkeypatch, lambda p: Response(403) if "select" in p else page([work(1)]))
    assert len(main.query_openalex("x", "2026-01-01")) == 1


def test_one_failing_source_keeps_the_rest_and_its_own_date(repo, monkeypatch):
    before = {"fuentes": {"OpenAlex": {"ultima_corrida_exitosa": "2026-10-22T13:00:00Z"}}}
    (repo / "scraper_run_report.json").write_text(json.dumps(before), encoding="utf-8")
    calls = serve(monkeypatch, lambda p: Response(500))
    new, total = main.collect_new_records()
    assert total == len(new) >= 1
    fuentes = report(repo)["fuentes"]
    assert report(repo)["completa"] is False
    assert fuentes["OpenAlex"]["ultima_corrida_exitosa"] == "2026-10-22T13:00:00Z"
    assert "HTTP 500" in fuentes["OpenAlex"]["errores"][0]
    assert fuentes["CONICET Digital"]["completa"] and fuentes["CONICET Digital"]["nuevos"] == 1
    assert fuentes["CONICET Digital"]["ultima_corrida_exitosa"].startswith(str(date.today().year))
    # Tras el corte la ventana arranca antes de la última corrida completa.
    assert "from_publication_date:2026-06-24" in calls[0][1]["filter"]
    assert "@" not in (repo / "scraper_run_report.json").read_text(encoding="utf-8")


def test_partial_pages_are_kept_when_pagination_breaks(repo, monkeypatch):
    serve(monkeypatch, lambda p: page([work(1)], "b", 9) if p["cursor"] == "*" else Response(500))
    new, _ = main.collect_new_records()
    assert "10.1/1" in {r["record_id"] for r in new}
    assert report(repo)["fuentes"]["OpenAlex"]["ultima_corrida_exitosa"] == ""


def test_first_run_without_state_looks_back_over_the_overlap(repo, monkeypatch):
    serve(monkeypatch, lambda p: page([work(1)]))
    main.collect_new_records()
    expected = (date.today() - timedelta(days=main.OPENALEX_OVERLAP_DAYS)).isoformat()
    assert report(repo)["fuentes"]["OpenAlex"]["desde"] == expected


def test_new_columns_and_references_are_stored_and_completed(repo, monkeypatch):
    old = {"record_id": "10.1/1", "title": work(1)["title"], "publication_year": "2026", "doi": "10.1/1",
           "openalex_id": "https://openalex.org/W1", "keywords": "Leadership", "relevance_status": "alta"}
    with (repo / "master_records.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(old))
        writer.writeheader()
        writer.writerow(old)
    serve(monkeypatch, lambda p: page([work(1), work(2, referenced_works=[]), {"title": 5}]))
    main.collect_new_records()
    rows = {r["record_id"]: r for r in main.read_all_records()}
    for rid in ("10.1/1", "10.1/2"):
        assert (rows[rid]["volume"], rows[rid]["issue"], rows[rid]["pages"]) == ("12", "3", "45-67")
        assert rows[rid]["keyword_provenance"] == main.PROV_OPENALEX_KEYWORDS
    assert rows["10.1/1"]["relevance_status"] == "alta"
    refs = main.load_references()
    assert refs["10.1/1"] == {"record_id": "10.1/1", "openalex_id": "W1", "referenced_works": "W900;W901"}
    assert refs["10.1/2"]["referenced_works"] == ""
    assert report(repo)["fuentes"]["OpenAlex"]["omitidos"] == 2
    first = main.OPENALEX_REFERENCES.read_bytes()
    main.save_references(main.load_references())
    assert main.OPENALEX_REFERENCES.read_bytes() == first


def test_unreadable_master_aborts_instead_of_duplicating(repo):
    (repo / "seen_ids.json").write_text('{"a": true}', encoding="utf-8")
    with pytest.raises(RuntimeError):
        main.collect_new_records()


def test_oai_harvest_resumes_where_it_was_cut(repo, monkeypatch):
    monkeypatch.setattr(main, "OAI_SOURCES", [{"name": "SEDICI-UNLP", "url": "https://s/oai/request", "max_pages": 1}])
    seen = []

    def others(url, params):
        if "conicet" in url:
            return Response(content=ATOM % b"ri.conicet.gov.ar")
        seen.append(params)
        return Response(content=oai_page(2) if params.get("resumptionToken") else oai_page(1, "sigue"))
    serve(monkeypatch, lambda p: page([work(1)]), others)
    main.collect_new_records()
    first = report(repo)["fuentes"]["SEDICI-UNLP (OAI-PMH)"]
    assert first["truncada"] and first["pendiente"]["token"] == "sigue" and not first["ultima_corrida_exitosa"]
    main.collect_new_records()
    second = report(repo)["fuentes"]["SEDICI-UNLP (OAI-PMH)"]
    assert seen[-1]["resumptionToken"] == "sigue"
    assert second["completa"] and "pendiente" not in second
    assert second["ultima_corrida_exitosa"] == first["pendiente"]["iniciada"]
    assert {r["publication_year"] for r in main.read_all_records() if r["source"] == "SEDICI-UNLP"} == {"2021"}


def test_expired_oai_token_restarts_and_no_records_is_success(repo, monkeypatch):
    expired = OAI_EMPTY.replace(b"noRecordsMatch", b"badResumptionToken")
    monkeypatch.setattr(main.requests, "get", lambda url, params=None, **k: Response(
        content=expired if "resumptionToken" in params else oai_page(1)))
    run = main.SourceRun()
    assert len(main.query_oai_pmh("https://s", "2020-01-01", ["gestión escolar"], "S", run=run, token="viejo")) == 1
    assert run.completa and run.avisos
    monkeypatch.setattr(main.requests, "get", lambda *a, **k: Response(content=OAI_EMPTY))
    run = main.SourceRun()
    assert main.query_oai_pmh("https://s", "2020-01-01", ["x"], "S", run=run) == [] and run.completa


def test_backfill_is_resumable_and_does_not_invent(repo, monkeypatch):
    main.ensure_storage()
    base = {"publication_year": "2026", "keywords": "Leadership"}
    main.append_master_records([
        {**base, "record_id": f"r{n}", "openalex_id": f"https://openalex.org/W{n}", "title": f"T{n}"} for n in range(1, 61)
    ] + [{**base, "record_id": "sin", "title": "Sin OpenAlex"}])
    asked = []

    def openalex(params):
        ids = params["filter"].split(":")[1].split("|")
        asked.append(ids)
        if len(asked) == 2:
            return Response(429, headers={"Retry-After": "9999"})
        return page([work(int(i[1:]), locations=[{"is_oa": True, "pdf_url": "https://a/b.pdf"}])
                     for i in ids if i != "W7"])
    serve(monkeypatch, openalex)
    args = Namespace(apply=True, minutos=0, limite=0, pausa=0, reintentar=False)
    assert backfill.run(args)["consultados"] == 50
    assert backfill.run(args)["consultados"] == 10
    assert [len(ids) for ids in asked] == [50, 10, 10]
    assert backfill.run(args)["consultados"] == 0
    rows = {r["record_id"]: r for r in main.read_all_records()}
    assert rows["r60"]["volume"] == "12" and rows["r7"]["volume"] == "" and rows["sin"]["pages"] == ""
    assert "r7" not in main.load_references() and len(main.load_references()) == 59
    assert backfill.load_locations()["r1"]["pdf_urls"] == "https://a/b.pdf"
    assert backfill.load_locations()["r7"]["estado"] == "no_encontrado"


def test_provenance_is_only_assigned_when_the_keywords_match():
    assert main.keywords_come_from("Leadership", "leadership; Politics")
    assert not main.keywords_come_from("Leadership; dirección escolar", "Leadership")
    assert not main.keywords_come_from("", "Leadership")
    assert main.keyword_provenance({"topics": [{"display_name": "School"}]}) == main.PROV_OPENALEX_TOPICS


def test_filter_and_enrichment_preserve_the_new_columns(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    row = {f: "" for f in main.CSV_FIELDS}
    row.update(record_id="a", title="Liderazgo y gestión escolar del equipo directivo", authors="Ana Pérez",
               publication_year="2024", keywords="Leadership", keyword_provenance="X", volume="1", issue="2", pages="3-4")
    rf.write_csv(rf.MASTER_CSV, main.CSV_FIELDS, [row])
    rf.main()
    rf.deduplicate_master()
    kept = rf.read_csv_if_exists(rf.MASTER_CSV)[1][0]
    assert [kept[f] for f in ("keyword_provenance", "volume", "issue", "pages")] == ["X", "1", "2", "3-4"]
    target = {"record_id": "b", "keywords": "", "publication_year": "2024"}
    enrich_metadata.apply_to_row(target, {"keywords": "k", "match_source": "Crossref", "volume": "9", "pages": "1-2"})
    assert (target["volume"], target["pages"]) == ("9", "1-2") and "Crossref" in target["keyword_provenance"]


def test_merged_keywords_keep_both_origins():
    keep = {"keywords": "a", "keyword_provenance": "P1", "source": "OpenAlex"}
    rf.merge_keywords(keep, {"keywords": "b", "source": "CONICET Digital"})
    assert keep["keywords"] == "a; b"
    assert keep["keyword_provenance"] == "P1 | sin registrar (CONICET Digital)"


def republished():
    text = "Este estudio analiza la gestión escolar participativa en escuelas rurales de la región. " * 6
    base = dict(title="La gestión escolar participativa en escuelas rurales", abstract=text, document_type="article",
                authors="Ana María Pérez; Juan González", publication_year="2022")
    return [dict(base, record_id="z", doi="10.5281/zenodo.1", pdf_url="https://z/x.pdf", first_seen_date="2026-01-01"),
            dict(base, record_id="r", doi="10.1234/rev.1", publication_year="2023", volume="4", first_seen_date="2026-05-01")]


def test_same_text_with_two_dois_merges_into_the_journal_version():
    kept, removed = rf.deduplicate(republished())
    assert [r["record_id"] for r in kept] == ["r"] and removed[0]["duplicate_of"] == "r"
    assert kept[0]["pdf_url"] == "https://z/x.pdf" and kept[0]["first_seen_date"] == "2026-01-01"


@pytest.mark.parametrize("change", [
    {"title": "La gestión escolar participativa en escuelas urbanas"}, {"abstract": "Otro resumen. " * 40},
    {"abstract": ""}, {"authors": "Otra Persona; Alguien Distinto"}, {"publication_year": "2026"}, {"document_type": "book"}])
def test_two_dois_stay_apart_unless_everything_matches(change):
    rows = republished()
    rows[1].update(change)
    assert len(rf.deduplicate(rows)[0]) == 2


def test_citation_uses_recorded_biblio_and_keeps_issue_without_volume():
    record = {"authors": "Ana Pérez", "title": "Un título", "publication_year": "2020", "origin": "Revista Educación",
              "document_type": "article", "volume": "12", "issue": "3", "pages": "45-67"}
    citation = apa_citation.build_citation(record)
    assert "12(3), 45–67" in apa_citation.plain_text(citation) and not citation.missing
    citation = apa_citation.build_citation({**record, "volume": ""})
    assert "[vol](3), 45–67" in apa_citation.plain_text(citation) and citation.missing == ["volumen"]


def test_control_characters_do_not_stop_the_excel_files(repo, tmp_path, monkeypatch):
    """OpenAlex trae resúmenes con caracteres de control y openpyxl los rechaza."""
    monkeypatch.setattr(main, "EXCEL_FILE", tmp_path / "main.xlsx")
    monkeypatch.setattr(rf, "EXCEL_FILE", tmp_path / "filtro.xlsx")
    row = {**dict.fromkeys(main.CSV_FIELDS, ""), "record_id": "a", "title": "Gestión\x02 escolar"}
    main.write_all_records([row])
    main.update_excel(set())
    rf.write_excel([row], [], [], main.CSV_FIELDS)
    for file, cell in (("main.xlsx", "A2"), ("filtro.xlsx", "H2")):
        assert main.openpyxl.load_workbook(tmp_path / file).active[cell].value == "Gestión escolar"


def test_novelties_survive_a_run_that_crosses_midnight(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    row = {**dict.fromkeys(main.CSV_FIELDS, ""), "record_id": "a", "first_seen_date": yesterday,
           "title": "Liderazgo y gestión escolar del equipo directivo", "authors": "Ana Pérez", "publication_year": "2024"}
    rf.write_csv(rf.MASTER_CSV, main.CSV_FIELDS, [row])
    rf.main()
    assert rf.read_csv_if_exists(rf.LATEST_RELEVANT_CSV)[1] == []
    (tmp_path / "data/scraper_run_report.json").write_text(json.dumps({"generado": f"{yesterday}T23:50:00Z"}))
    rf.main()
    assert [r["record_id"] for r in rf.read_csv_if_exists(rf.LATEST_RELEVANT_CSV)[1]] == ["a"]


def test_license_comes_from_openalex_and_reaches_new_and_old_records(repo, monkeypatch):
    assert main.extract_license({"best_oa_location": {"license": "CC-BY"}, "primary_location": {"license": "cc0"}}) == "cc-by"
    assert main.extract_license({"best_oa_location": {"license": None}, "primary_location": {"license": "cc-by-nc"}}) == "cc-by-nc"
    assert main.extract_license({"best_oa_location": None}) == ""
    assert "best_oa_location" in main.OPENALEX_SELECT and "license" in rf.CSV_FIELDS
    old = {"record_id": "10.1/1", "title": work(1)["title"], "publication_year": "2026", "doi": "10.1/1",
           "openalex_id": "https://openalex.org/W1"}
    with (repo / "master_records.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(old))
        writer.writeheader()
        writer.writerow(old)
    serve(monkeypatch, lambda p: page([work(n, best_oa_location={"license": "cc-by-nc-nd"}) for n in (1, 2)]))
    main.collect_new_records()
    rows = {r["record_id"]: r for r in main.read_all_records()}
    assert rows["10.1/1"]["license"] == rows["10.1/2"]["license"] == "cc-by-nc-nd"


def test_backfill_asks_again_only_for_rows_saved_before_the_license_column(repo, monkeypatch):
    main.ensure_storage()
    main.append_master_records([{"record_id": f"r{n}", "openalex_id": f"W{n}", "title": f"T{n}",
                                 "publication_year": "2026"} for n in (1, 2)])
    old_fields = [f for f in backfill.LOCATION_FIELDS if f != "license"]
    main.save_gzip_csv(backfill.LOCATIONS, old_fields, [
        {"record_id": f"r{n}", "openalex_id": f"W{n}", "estado": "ok"} for n in (1, 2)])
    main.save_references({f"r{n}": main.reference_row(f"r{n}", f"W{n}", []) for n in (1, 2)})
    serve(monkeypatch, lambda p: page([work(1, primary_location={"license": "cc-by"}), work(2)]))
    args = Namespace(apply=True, minutos=0, limite=0, pausa=0, reintentar=False)
    assert backfill.run(args)["consultados"] == 2
    assert backfill.run(args)["consultados"] == 0
    assert {r["record_id"]: r["license"] for r in main.read_all_records()} == {"r1": "cc-by", "r2": ""}
    assert backfill.load_locations()["r2"]["license"] == "sin_dato"


def test_license_is_inherited_only_from_the_same_publication():
    # Dos DOI del mismo texto: la licencia de la copia de Zenodo no se atribuye a la revista.
    rows = republished()
    rows[0]["license"] = "cc-by"
    assert not rf.deduplicate(rows)[0][0].get("license")
    same = [dict(republished()[1], license=""), dict(republished()[1], record_id="r2", volume="", license="cc-by")]
    assert [r["license"] for r in rf.deduplicate(same)[0]] == ["cc-by"]


def test_enrichment_stores_the_license():
    target = {"record_id": "b", "publication_year": "2024", "license": ""}
    enrich_metadata.apply_to_row(target, {"license": "cc-by"})
    assert target["license"] == "cc-by"
    assert "license" in enrich_metadata.ENRICHMENT_FIELDS and "license" in enrich_metadata.CANDIDATE_FIELDS


def test_recovery_resume_and_no_duplicate(repo, monkeypatch):
    monkeypatch.setenv("RECUPERAR_2026", "true")
    def respond(params):
        if "to_publication_date:" in params.get("filter", ""):
            return page([work(1), work(2)])
        return page([work(1)])
    serve(monkeypatch, respond)
    main.collect_new_records()
    main.collect_new_records()
    data = json.loads((repo / "recuperacion_2026.json").read_text())
    a, b = data["terminos"]["gestión escolar"]["lotes"]
    assert date.fromisoformat(b["hasta"]) + timedelta(days=1) == date.fromisoformat(a["desde"])
    assert a["nuevos_antes_del_filtro"] == 1 and b["nuevos_antes_del_filtro"] == 0
    assert len([r for r in main.read_all_records() if r["openalex_id"]]) == 2


def test_recovery_partial_cannot_advance(repo, monkeypatch):
    monkeypatch.setenv("RECUPERAR_2026", "true")
    serve(monkeypatch, lambda p: page([work(1), work(1)], count=2))
    main.collect_new_records()
    data = json.loads((repo / "recuperacion_2026.json").read_text())
    term = data["terminos"]["gestión escolar"]
    assert term["hasta_pendiente"] == data["hasta"]
    assert not term["lotes"] and term["incompleto"]["unicos"] == 1
