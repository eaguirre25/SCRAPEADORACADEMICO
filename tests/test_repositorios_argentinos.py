"""Pruebas locales de cosecha de metadatos argentinos."""
from types import SimpleNamespace
import main


def test_unsam_html_uses_alternate_and_matches_unaccented_text(monkeypatch):
    calls = []
    def get(url, *args, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return SimpleNamespace(content=b'<html/>')
        return SimpleNamespace(content=b"""<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
        <ListRecords><record><header><identifier>oai:x:1</identifier></header><metadata>
        <dc:dc xmlns:dc="http://www.openarchives.org/OAI/2.0/oai_dc/"
            xmlns:d="http://purl.org/dc/elements/1.1/">
        <d:title>Una escuela</d:title><d:description>Resumen</d:description>
        <d:description>Gestion escolar</d:description>
        </dc:dc></metadata></record></ListRecords></OAI-PMH>""")
    monkeypatch.setattr(main, "http_get", get)
    src = next(s for s in main.OAI_SOURCES if s["name"] == "RIAA-UNSAM")
    run = main.SourceRun()
    rows = main.query_oai_pmh(src["url"], "2020-01-01", ["gestión escolar"], src["name"],
                              run=run, alternate_url=src["alternate_url"])
    assert run.completa and len(rows) == 1
    assert calls == [src["url"], src["alternate_url"]]


def test_html_is_not_a_successful_oai_harvest(monkeypatch):
    monkeypatch.setattr(main, "http_get", lambda *a, **kw: SimpleNamespace(content=b'<html/>'))
    run = main.SourceRun()
    main.query_oai_pmh("url", "2020-01-01", ["gestión"], "SEDICI-UNLP", run=run, token="saved")
    assert not run.completa and run.token == "saved"


def test_conicet_discovery_pages(monkeypatch):
    def get(url, params, **kwargs):
        n = params["page"]
        item = {"handle": f"11336/{n}", "metadata": {
            "dc.title": [{"value": f"Dirección escolar {n}"}],
            "dc.contributor.author": [{"value": "Apellido, Nombre"}]}}
        result = {"page": {"number": n, "totalPages": 2, "totalElements": 2},
                  "_embedded": {"objects": [{"_embedded": {"indexableObject": item}}]}}
        return SimpleNamespace(json=lambda: {"_embedded": {"searchResult": result}})
    monkeypatch.setattr(main, "http_get", get)
    monkeypatch.setattr(main, "CONICET_SEARCH_TERMS", ["dirección escolar"])
    monkeypatch.setattr(main.time, "sleep", lambda _: None)
    run = main.SourceRun()
    rows = main.query_conicet_rest(run=run)
    assert run.completa and run.consultados == 2
    assert [row["record_id"] for row in rows] == ["conicet:11336/0", "conicet:11336/1"]
    assert rows[0]["authors"] == "Apellido, Nombre"
