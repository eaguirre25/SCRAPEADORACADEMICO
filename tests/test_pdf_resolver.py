"""Descarga de PDF contra un servidor HTTP local: ninguna prueba sale a internet."""
import json
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import fuentes_pdf
import main
from pdf_resolver import PdfResolver, RetryQueue, ojs_download_url, parse_page, parse_retry_after

def sample_pdf():
    data = bytearray(b"%PDF-1.4\n%" + b"x" * 1100 + b"\n")
    offsets = []
    for i, obj in enumerate([b"/Type /Catalog /Pages 2 0 R", b"/Type /Pages /Count 1 /Kids [3 0 R]",
                             b"/Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources <<>>"], 1):
        offsets.append(len(data))
        data.extend(b"%d 0 obj\n<< %s >>\nendobj\n" % (i, obj))
    start = len(data)
    data.extend(b"xref\n0 4\n0000000000 65535 f \n")
    for offset in offsets:
        data.extend(b"%010d 00000 n \n" % offset)
    data.extend(b"trailer\n<< /Root 1 0 R /Size 4 >>\nstartxref\n%d\n%%%%EOF\n" % start)
    return bytes(data)


PDF = sample_pdf()


@pytest.fixture
def web():
    """routes[ruta] = (estado, cabeceras, cuerpo) o lista de respuestas sucesivas."""
    routes, hits, agents = {}, Counter(), set()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?")[0]
            hits[path] += 1
            agents.add(self.headers["User-Agent"])
            answer = routes.get(path, (404, {}, b""))
            if isinstance(answer, list):
                answer = answer.pop(0) if len(answer) > 1 else answer[0]
            status, headers, body = answer
            self.send_response(status)
            for name, value in {"Content-Length": str(len(body)), **headers}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.routes, server.hits, server.agents = routes, hits, agents
    server.base = f"http://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def make(web):
    def build(**options):
        settings = dict(host_delay=0, backoff=0, timeout=(2, 2), openalex_api=web.base + "/openalex/",
                        unpaywall_api=web.base + "/unpaywall/", semantic_api=web.base + "/semantic/",
                        core_api=web.base + "/core", crossref_api=web.base + "/crossref/", eric_api=web.base + "/eric",
                        eric_files=web.base + "/eric-files/")
        return PdfResolver({"User-Agent": "academic-scraper/3.0"}, **{**settings, **options})
    return build


def html(body):
    return 200, {"Content-Type": "text/html; charset=utf-8"}, body.encode()


def as_json(data):
    return 200, {"Content-Type": "application/json"}, json.dumps(data).encode()


def test_direct_pdf_uses_declared_user_agent_and_no_apis(web, make, tmp_path):
    web.routes["/a.pdf"] = (200, {}, PDF)
    result = make().resolve({"pdf_url": web.base + "/a.pdf", "doi": "10.1234/x"}, tmp_path / "a.pdf")
    assert result.path.read_bytes() == PDF
    assert web.agents == {"academic-scraper/3.0"}
    assert not any("openalex" in path for path in web.hits)


def test_landing_page_reaches_citation_pdf_through_redirect(web, make, tmp_path):
    web.routes["/doi"] = (302, {"Location": "/landing"}, b"")
    web.routes["/landing"] = html('<meta name="citation_pdf_url" content="/files/a.pdf">')
    web.routes["/files/a.pdf"] = (200, {}, PDF)
    result = make().resolve({"pdf_url": web.base + "/doi"}, tmp_path / "a.pdf")
    assert result.path and result.url.endswith("/files/a.pdf")


def test_ojs_galley_is_converted_and_article_without_galley_is_not():
    base = "https://r.org/index.php/x/article/"
    assert ojs_download_url(base + "view/12/34") == base + "download/12/34"
    assert ojs_download_url(base + "view/12") == ""


def test_page_only_offers_pdfs_of_the_same_article():
    page = """<a class="obj_galley_link pdf" href="/article/view/12/34">PDF</a>
    <a class="obj_galley_link pdf" href="/article/view/99/1">otro</a><a href="/normas.pdf">Normas</a>"""
    assert parse_page(page, "https://r.org/article/view/12")[1] == ["https://r.org/article/download/12/34"]
    page = '<a href="/bitstream/handle/1/2/t.pdf?sequence=1">x</a><a href="/bitstream/handle/1/3/o.pdf">y</a>'
    assert parse_page(page, "https://d.org/handle/1/2")[1] == ["https://d.org/bitstream/handle/1/2/t.pdf?sequence=1"]


def test_falls_back_to_openalex_then_unpaywall(web, make, tmp_path):
    web.routes["/bad.pdf"] = html("<title>Error</title>")
    web.routes["/openalex/https://doi.org/10.1234/x"] = as_json({"locations": [
        {"is_oa": False, "pdf_url": web.base + "/closed.pdf"}, {"is_oa": True, "pdf_url": web.base + "/gone.pdf"}]})
    web.routes["/unpaywall/10.1234/x"] = as_json({"best_oa_location": {"url_for_pdf": web.base + "/ok.pdf"}})
    web.routes["/ok.pdf"] = (200, {}, PDF)
    record = {"pdf_url": web.base + "/bad.pdf", "doi": "10.1234/x"}
    result = make(unpaywall_email="persona@example.org").resolve(record, tmp_path / "a.pdf")
    assert result.url.endswith("/ok.pdf")
    assert web.hits["/closed.pdf"] == 0 and web.hits["/gone.pdf"] == 1
    assert "persona@" not in json.dumps(result.tried)


def test_unpaywall_is_not_called_without_email_and_closed_page_is_not_visited(web, make, tmp_path):
    web.routes["/openalex/https://doi.org/10.1234/x"] = as_json({"open_access": {"is_oa": False}})
    record = {"doi": "10.1234/x", "url": web.base + "/article", "is_oa": "False"}
    assert make().resolve(record, tmp_path / "a.pdf").reason == "sin_url"
    assert "/article" not in web.hits and not any("unpaywall" in path or path == "/core" for path in web.hits)


@pytest.mark.parametrize("answer, reason", [
    ((403, {}, b""), "http_403"),
    ((404, {}, b""), "http_404"),
    ((200, {"Content-Type": "application/pdf"}, b"<html>Acceso denegado</html>"), "no_es_pdf"),
    ((200, {}, b"%PDF-1.4"), "pdf_demasiado_chico"),
    ((200, {}, b""), "respuesta_vacia"),
    ((403, {"cf-mitigated": "challenge"}, b""), "bloqueo_antibot"),
    (html("<title>Just a moment...</title>"), "bloqueo_antibot"),
])
def test_failure_reasons_leave_no_files(web, make, tmp_path, answer, reason):
    web.routes["/a.pdf"] = answer
    result = make().resolve({"pdf_url": web.base + "/a.pdf"}, tmp_path / "a.pdf")
    assert result.path is None and result.reason == reason
    assert not list(tmp_path.iterdir())
    assert web.hits["/a.pdf"] == 1


def test_retry_after_is_respected(web, make, tmp_path):
    waits = []
    web.routes["/a.pdf"] = [(429, {"Retry-After": "7"}, b""), (200, {}, PDF)]
    assert make(sleep=waits.append).resolve({"pdf_url": web.base + "/a.pdf"}, tmp_path / "a.pdf").path
    assert waits == [7]
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0


def test_long_retry_after_pauses_the_host(web, make, tmp_path):
    web.routes["/a.pdf"] = (429, {"Retry-After": "3600"}, b"")
    resolver = make()
    assert resolver.resolve({"pdf_url": web.base + "/a.pdf"}, tmp_path / "a.pdf").reason == "http_429"
    assert resolver.resolve({"pdf_url": web.base + "/b.pdf"}, tmp_path / "b.pdf").reason == "dominio_pausado"
    assert web.hits["/a.pdf"] == 1 and web.hits["/b.pdf"] == 0


def test_robots_and_crawl_delay(web, make, tmp_path):
    waits = []
    web.routes["/robots.txt"] = (200, {}, b"User-agent: *\nCrawl-delay: 9\nDisallow: /private/")
    web.routes["/private/a.pdf"] = web.routes["/a.pdf"] = web.routes["/b.pdf"] = (200, {}, PDF)
    resolver = make(sleep=waits.append)
    assert resolver.resolve({"pdf_url": web.base + "/private/a.pdf"}, tmp_path / "p.pdf").reason == "robots_no_permite"
    assert web.hits["/private/a.pdf"] == 0
    assert resolver.resolve({"pdf_url": web.base + "/a.pdf"}, tmp_path / "a.pdf").path
    assert resolver.resolve({"pdf_url": web.base + "/b.pdf"}, tmp_path / "b.pdf").path
    assert waits and max(waits) > 8


def test_timeout_and_connection_error_are_told_apart(make, tmp_path):
    import socket
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        url = f"http://127.0.0.1:{silent.getsockname()[1]}/a.pdf"
        assert make(timeout=(0.3, 0.3)).resolve({"pdf_url": url}, tmp_path / "a.pdf").reason == "timeout"
    assert make().resolve({"pdf_url": url}, tmp_path / "a.pdf").reason == "error_conexion"


def test_malformed_url_does_not_stop_the_run(make, tmp_path):
    assert make().resolve({"pdf_url": "http://[mal/a.pdf"}, tmp_path / "a.pdf").reason == "error_inesperado"


def test_queue_attempt_limit_and_cleanup(tmp_path):
    path = tmp_path / "cola.csv"
    queue = RetryQueue(path, max_attempts=2)
    one, two = {"record_id": "1", "title": "Á"}, {"record_id": "2", "title": "B"}
    queue.add(one, "http_403")
    queue.add(two, "sin_presupuesto")
    assert [r["record_id"] for r in queue.due([one, two], set())] == ["2"]  # el 403 espera dos semanas
    queue.rows["1"]["next_retry"] = queue.rows["1"]["last_attempt"] = "2026-01-01"
    queue.save()
    queue = RetryQueue(path, max_attempts=2)
    assert [r["record_id"] for r in queue.due([one, two], set())] == ["2", "1"]
    assert queue.due([one, two], {"1", "2"}) == []
    queue.add(one, "http_403")
    assert queue.due([one], set()) == [] and list(queue.rows) == ["1"]
    assert queue.count("agotado") == 1


class Drive:
    def __init__(self, existing=()):
        self.names = set(existing)

    def exists(self, name):
        return name in self.names

    def upload(self, path):
        self.names.add(path.name)
        return "id"


@pytest.fixture
def run(web, make, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PDFS_DIR", tmp_path / "pdfs")
    monkeypatch.setattr(main, "PDF_UPLOAD_REPORT", tmp_path / "informe.json")
    monkeypatch.setattr(main, "PDF_RETRY_QUEUE", tmp_path / "cola.csv")
    monkeypatch.setattr(main, "LATEST_RELEVANT_CSV", tmp_path / "novedades.csv")
    monkeypatch.setattr(main, "build_pdf_resolver", lambda deadline=None: make(run_deadline=deadline))
    monkeypatch.setenv("UPLOAD_LATEST_RELEVANT_ONLY", "true")
    monkeypatch.delenv("PDF_UPLOAD_AFTER_DATE", raising=False)
    master = [{"record_id": str(n), "title": f"Texto {n}", "publication_year": "2026", "authors": "Ana Paz",
               "pdf_url": f"{web.base}/{n}.pdf"} for n in (1, 2)]
    monkeypatch.setattr(main, "read_all_records", lambda: master)

    def execute(new, drive):
        lines = ["record_id,title,publication_year,authors,pdf_url"]
        lines += [",".join(r[k] for k in lines[0].split(",")) for r in master if r["record_id"] in new]
        main.LATEST_RELEVANT_CSV.write_text("\n".join(lines), encoding="utf-8")
        main.bulk_download_and_upload(drive)
        return json.loads(main.PDF_UPLOAD_REPORT.read_text(encoding="utf-8"))
    return execute


def test_failed_download_is_recovered_in_a_later_run(web, run):
    web.routes["/1.pdf"] = [(500, {}, b"")] * 3 + [(200, {}, PDF)]
    web.routes["/2.pdf"] = (200, {}, PDF)
    first = run({"1", "2"}, Drive())
    assert (first["with_pdf_url"], first["download_failed"], first["uploaded_to_drive"]) == (2, 1, 1)
    assert first["failure_reasons"] == {"http_500": 1}
    assert first["failures"][0]["record_id"] == "1" and first["retry_queue"]["pending"] == 1
    second = run(set(), Drive())
    assert second["records_considered"] == 0 and second["retries"]["uploaded_to_drive"] == 1
    assert second["retry_queue"] == {"pending": 0, "exhausted": 0}


def test_no_time_left_queues_without_spending_attempts(web, run, monkeypatch):
    monkeypatch.setenv("PDF_TIME_BUDGET_MINUTES", "0")
    report = run({"1", "2"}, Drive())
    assert report["not_attempted"] == 2 and not web.hits
    assert [row["attempts"] for row in RetryQueue(main.PDF_RETRY_QUEUE).rows.values()] == [0, 0]


def test_pdf_already_in_drive_is_not_downloaded(web, run):
    names = {main.build_pdf_filename(record) for record in main.read_all_records()}
    report = run({"1", "2"}, Drive(names))
    assert report["already_in_drive"] == 2 and not web.hits


def test_exhausted_articles_get_another_chance_months_later(tmp_path):
    queue = RetryQueue(tmp_path / "cola.csv", max_attempts=1)
    one = {"record_id": "1", "title": "A"}
    queue.add(one, "http_404")
    assert queue.count("agotado") == 1 and queue.due([one], set()) == []
    queue.rows["1"]["next_retry"] = queue.rows["1"]["last_attempt"] = "2025-01-01"
    assert queue.due([one], set()) == [one]


@pytest.mark.parametrize("url, expected", [
    ("https://zenodo.org/record/67", "https://zenodo.org/api/records/67/files"),
    ("https://doi.org/10.5281/zenodo.67", "https://zenodo.org/api/records/67/files"),
    ("https://figshare.com/articles/thesis/Un_titulo/20644182", "https://api.figshare.com/v2/articles/20644182"),
    ("https://osf.io/9536p", "https://osf.io/9536p/download"),
    ("https://www.ncbi.nlm.nih.gov/pmc/articles/PMC89", "https://europepmc.org/articles/PMC89?pdf=render"),
    ("https://dialnet.unirioja.es/servlet/articulo?codigo=81", "https://dialnet.unirioja.es/descarga/articulo/81.pdf"),
    ("http://www.scielo.cl/scielo.php?script=sci_arttext&pid=S07", "http://www.scielo.cl/scielo.php?script=sci_pdf&pid=S07"),
])
def test_each_platform_has_its_own_way_to_the_pdf(url, expected):
    assert fuentes_pdf.direcciones_por_plataforma(url) == [expected]


def test_files_reported_by_repository_apis():
    zenodo = {"entries": [{"key": "Licencia.pdf", "links": {"content": "u1"}}, {"key": "datos.csv", "links": {"content": "u2"}}, {"key": "Tesis.pdf", "links": {"content": "u3"}}]}
    assert fuentes_pdf.archivos_de_api(zenodo) == ["u3", "u1"]
    files = [{"name": "tesis.pdf.txt", "_links": {"content": {"href": "t"}}}, {"name": "tesis.pdf", "_links": {"content": {"href": "p"}}}]
    dspace = {"_embedded": {"bundles": [{"name": "TEXT", "_embedded": {}}, {"name": "ORIGINAL", "_embedded": {"bitstreams": {"_embedded": {"bitstreams": files}}}}]}}
    assert fuentes_pdf.archivos_de_api(dspace) == ["p"]
    assert fuentes_pdf.archivos_de_api({"error": "x"}) == [] and fuentes_pdf.archivos_de_api([]) == []


def test_new_dspace_is_asked_through_its_api(web, make, tmp_path):
    web.routes["/handle/20.500/7"] = html('<html><head><meta name="Generator" content="DSpace 7.6"></head><ds-app></ds-app></html>')
    web.routes["/server/api/pid/find"] = (302, {"Location": "/server/api/core/items/u1"}, b"")
    web.routes["/server/api/core/items/u1"] = as_json({"type": "item", "_links": {"bundles": {"href": web.base + "/server/api/core/items/u1/bundles"}}})
    content = {"content": {"href": web.base + "/server/api/core/bitstreams/b1/content"}}
    web.routes["/server/api/core/items/u1/bundles"] = as_json({"_embedded": {"bundles": [{"name": "ORIGINAL", "_embedded": {
        "bitstreams": {"_embedded": {"bitstreams": [{"name": "tesis.pdf", "_links": content}]}}}}]}})
    web.routes["/server/api/core/bitstreams/b1/content"] = (200, {}, PDF)
    assert make().resolve({"pdf_url": web.base + "/handle/20.500/7"}, tmp_path / "a.pdf").path


def test_old_file_address_leads_to_the_current_one(web, make, tmp_path):
    web.routes["/article/view/9"] = html('<a class="obj_galley_link" href="/article/view/9/88">Descargar</a><a class="obj_galley_link" href="/article/view/9/77">HTML</a>')
    web.routes["/article/download/9/88"] = (200, {}, PDF)
    result = make().resolve({"pdf_url": web.base + "/article/download/9/5"}, tmp_path / "a.pdf")
    assert result.path and result.url.endswith("/article/download/9/88") and "/article/download/9/77" not in web.hits


@pytest.mark.parametrize("inside, found", [("Liderazgo directivo en escuelas secundarias rurales", True), ("Normas para autores de la revista", False)])
def test_loose_pdf_is_kept_only_if_it_is_the_article(web, make, tmp_path, monkeypatch, inside, found):
    monkeypatch.setattr(fuentes_pdf.shutil, "which", lambda name: "/usr/bin/pdftotext" if name == "pdftotext" else None)
    monkeypatch.setattr(fuentes_pdf.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": inside.encode()})())
    web.routes["/n/5"] = html('<a href="/files/x.pdf">Descargar PDF</a>')
    web.routes["/files/x.pdf"] = (200, {}, PDF)
    result = make().resolve({"pdf_url": web.base + "/n/5", "title": "Liderazgo directivo en escuelas secundarias rurales"}, tmp_path / "a.pdf")
    assert bool(result.path) is found and (tmp_path / "a.pdf").exists() is found


def test_eric_and_other_copies_need_same_title_and_author(web, make, tmp_path):
    record = {"title": "The role of principals in rural schools", "authors": "Ana Paz; Luis Gil", "publication_year": "2020", "is_oa": "False"}
    doc = {"id": "EJ1", "title": "The Role of Principals in Rural Schools", "author": ["Paz, Ana"], "publicationdateyear": 2020, "e_fulltextauth": 1}
    web.routes["/eric-files/EJ1.pdf"] = (200, {}, PDF)
    web.routes["/eric"] = as_json({"response": {"docs": [doc]}})
    result = make().resolve(record, tmp_path / "a.pdf")
    assert result.path and result.source == "eric"
    for change in ({"author": ["Otro, Juan"]}, {"title": "The role of teachers in urban schools"}, {"publicationdateyear": 2010}, {"e_fulltextauth": 0}):
        web.routes["/eric"] = as_json({"response": {"docs": [{**doc, **change}]}})
        assert make().resolve(record, tmp_path / "b.pdf").path is None


def test_exhausted_api_is_not_asked_for_every_article(web, make, tmp_path):
    web.routes["/semantic/DOI:10.1234/x"] = (429, {}, b"")
    resolver = make()
    resolver.semantic_api = web.base.replace("127.0.0.1", "localhost") + "/semantic/"
    for n in range(5):
        assert resolver.resolve({"doi": "10.1234/x"}, tmp_path / f"{n}.pdf").reason == "sin_url"
    assert web.hits["/semantic/DOI:10.1234/x"] == 9  # tres artículos, con dos reintentos cada uno


def test_sites_are_attended_in_parallel_but_one_request_at_a_time():
    active, most, order, lock = Counter(), Counter(), [], threading.Lock()

    def work(job):
        with lock:
            active[job[0]] += 1
            active["total"] += 1
            most[job[0]] = max(most[job[0]], active[job[0]])
            most["total"] = max(most["total"], active["total"])
        threading.Event().wait(0.02)
        with lock:
            active[job[0]] -= 1
            active["total"] -= 1
        return job

    jobs = [(site, n) for n in range(4) for site in "abcdef"]
    assert sorted(result for _, result in main.in_parallel(jobs, work, lambda job: job[0], 4, lambda: False)) == sorted(jobs)
    assert most["total"] == 4 and all(most[site] == 1 for site in "abcdef")
    left = list(main.in_parallel(jobs, work, lambda job: job[0], 4, lambda: True))
    assert [job for job, _ in left] == jobs and all(result is None for _, result in left)


def test_shared_site_keeps_its_pause_between_threads(web, make, tmp_path):
    import time
    for n in range(4):
        web.routes[f"/{n}.pdf"] = (200, {}, PDF)
    resolver, start = make(host_delay=0.1), time.monotonic()
    threads = [threading.Thread(target=resolver.resolve, args=({"pdf_url": f"{web.base}/{n}.pdf"}, tmp_path / f"{n}.pdf")) for n in range(4)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(list(tmp_path.glob("*.pdf"))) == 4 and time.monotonic() - start >= 0.35
