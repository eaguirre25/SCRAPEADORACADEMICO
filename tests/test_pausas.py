"""Cuotas de API y pausas de sitios: ningún artículo falla sin haber sido consultado."""
import csv
import threading
import time
from collections import Counter
from datetime import date, timedelta
from types import SimpleNamespace

import main
from pdf_resolver import API_PAUSED, BUDGET, HOST_PAUSED, PdfResult, RetryQueue
from scripts import recover_dec29_pdfs as recover
from test_pdf_resolver import PDF, Drive, as_json, make, run, web  # noqa: F401  (fixtures)

LONG = (429, {"Retry-After": "40000"}, b"")
OPENALEX = "/openalex/https://doi.org/10.1234/"


def closed(n):
    return {"record_id": f"r{n}", "doi": f"10.1234/{n}", "is_oa": "False"}


def other_host(web):  # el mismo servidor con otro nombre, para que su pausa sea independiente
    return web.base.replace("127.0.0.1", "localhost")


def with_quota(web, make, **options):
    return make(unpaywall_email="a@example.org", openalex_api=other_host(web) + "/openalex/", **options)


def test_openalex_without_quota_and_unpaywall_without_copy_is_a_real_answer(web, make, tmp_path):
    web.routes[OPENALEX + "1"] = LONG
    resolver = with_quota(web, make)
    results = [resolver.resolve(closed(n), tmp_path / f"{n}.pdf") for n in (1, 2, 3)]
    assert [r.reason for r in results] == ["sin_url"] * 3 and not any(r.retry_at for r in results)
    assert sum(hits for path, hits in web.hits.items() if "openalex" in path) == 1  # a la API agotada no se le insiste
    assert web.hits["/unpaywall/10.1234/3"] == 1


def test_both_apis_down_defer_the_article(web, make, tmp_path):
    web.routes[OPENALEX + "1"] = web.routes["/unpaywall/10.1234/1"] = LONG
    resolver = with_quota(web, make, unpaywall_api=other_host(web) + "/unpaywall/")
    result = resolver.resolve(closed(1), tmp_path / "1.pdf")
    assert result.reason == API_PAUSED and not result.retry_at and result.wait > 39000
    queue = RetryQueue(tmp_path / "q.csv")
    assert recover.accept(closed(1), result, None, queue) == ("deferred", "", API_PAUSED)
    assert queue.rows["r1"]["attempts"] == 0 and queue.rows["r1"]["next_retry"] > date.today().isoformat()


def test_without_doi_only_openalex_can_answer(web, make, tmp_path):
    web.routes["/openalex/W1"] = LONG
    record = {"record_id": "r", "openalex_id": "https://openalex.org/W1"}
    assert with_quota(web, make).resolve(record, tmp_path / "a.pdf").reason == API_PAUSED


def test_answer_about_the_identifier_is_not_an_outage(web, make, tmp_path):
    web.routes[OPENALEX + "1"] = (400, {}, b"")
    assert make().resolve(closed(1), tmp_path / "a.pdf").reason == "http_400"


def test_paused_site_recovers_in_the_same_batch_without_repeating_queries(web, make, tmp_path):
    for n in range(3):
        web.routes[f"/{n}.pdf"] = (200, {}, PDF)
    resolver = make(run_deadline=time.monotonic() + 30)
    # Las API están en otro nombre de host: la pausa es solo del sitio.
    for name in ("openalex_api", "crossref_api", "semantic_api", "eric_api"):
        setattr(resolver, name, getattr(resolver, name).replace("127.0.0.1", "localhost"))
    host = web.base.split("//")[1]
    resolver._paused_until[host] = time.monotonic() + 0.6
    jobs = [{"record_id": f"r{n}", "openalex_id": f"W{n}", "pdf_url": f"{web.base}/{n}.pdf"} for n in range(3)]
    done = list(main.in_parallel(jobs, lambda r: resolver.resolve(r, tmp_path / f"{r['record_id']}.pdf"),
                                 main.pdf_site, 3, lambda: False))
    assert len(done) == 3 and all(result.path for _, result in done)
    assert [web.hits[f"/{n}.pdf"] for n in range(3)] == [1, 1, 1]
    assert web.hits["/openalex/W0"] == 1  # al repetir no vuelve a consultar lo ya contestado
    assert not resolver._unfinished


def test_link_found_in_a_page_is_kept_while_its_site_is_paused(web, make, tmp_path):
    web.routes["/page"] = (200, {"Content-Type": "text/html"},
                           f'<meta name="citation_pdf_url" content="{other_host(web)}/a.pdf">'.encode())
    web.routes["/a.pdf"] = (200, {}, PDF)
    resolver = make()
    host = other_host(web).split("//")[1]
    resolver._paused_until[host] = time.monotonic() + 60
    record = {"pdf_url": web.base + "/page"}
    first = resolver.resolve(record, tmp_path / "a.pdf")
    assert first.path is None and first.retry_at
    resolver._paused_until.clear()
    assert resolver.resolve(record, tmp_path / "a.pdf").path and web.hits["/page"] == 1


def test_pause_beyond_the_deadline_is_deferred_at_once(web, make, tmp_path):
    host = web.base.split("//")[1]
    record = {"record_id": "r1", "pdf_url": web.base + "/a.pdf"}
    for deadline, pause in ((time.monotonic() + 5, 60), (None, 3600)):  # tampoco se espera una hora
        resolver = make(run_deadline=deadline)
        resolver._paused_until[host] = time.monotonic() + pause
        [(_, result)] = main.in_parallel([record], lambda r: resolver.resolve(r, tmp_path / "a.pdf"), main.pdf_site, 1, lambda: False)
        assert result.reason == HOST_PAUSED and not result.retry_at and result.wait > 5
    assert not web.hits


def test_site_that_refuses_access_is_not_waited_for(web, make, tmp_path):
    web.routes["/a.pdf"] = (403, {}, b"")
    resolver = make()
    for _ in range(3):
        assert resolver.resolve({"pdf_url": web.base + "/a.pdf"}, tmp_path / "a.pdf").reason == "http_403"
    result = resolver.resolve({"pdf_url": web.base + "/b.pdf"}, tmp_path / "b.pdf")
    assert result.reason == HOST_PAUSED and result.wait and not result.retry_at


def test_end_of_the_batch_is_not_a_failure(web, make, tmp_path):
    resolver = make(run_deadline=time.monotonic() + 0.2, sleep=lambda s: None)
    resolver._next_request[web.base.split("//")[1]] = time.monotonic() + 60
    assert resolver.resolve({"pdf_url": web.base + "/a.pdf"}, tmp_path / "a.pdf").reason == BUDGET


def test_other_sites_go_on_and_no_site_gets_two_requests_at_once():
    active, most, order, tries, lock = Counter(), Counter(), [], Counter(), threading.Lock()

    def work(job):
        with lock:
            tries[job] += 1
            order.append(job)
            active[job[0]] += 1
            most[job[0]] = max(most[job[0]], active[job[0]])
        time.sleep(0.01)
        with lock:
            active[job[0]] -= 1
        paused = job == ("a", 0) and tries[job] == 1
        return PdfResult(reason=HOST_PAUSED, retry_at=time.monotonic() + 0.4, site_paused=True) if paused else PdfResult(reason="http_404")

    jobs = [(site, n) for n in range(4) for site in "abc"]
    done = list(main.in_parallel(jobs, work, lambda job: job[0], 3, lambda: False))
    assert sorted(job for job, _ in done) == sorted(jobs) and all(r.reason == "http_404" for _, r in done)
    assert set(most.values()) == {1} and tries[("a", 0)] == 2
    second_a = [i for i, job in enumerate(order) if job[0] == "a"][1]
    assert all(order.index(job) < second_a for job in jobs if job[0] != "a")  # nadie esperó al sitio en pausa


def test_reschedules_have_a_limit_and_the_last_result_counts():
    tries = Counter()

    def work(job):
        tries[job] += 1
        return PdfResult(reason=HOST_PAUSED, retry_at=time.monotonic() + 0.01, site_paused=True)

    jobs = [("a", n) for n in range(5)]
    done = list(main.in_parallel(jobs, work, lambda job: job[0], 2, lambda: False, max_pauses=3))
    assert sorted(job for job, _ in done) == jobs and all(r.reason == HOST_PAUSED for _, r in done)
    assert sum(tries.values()) == 5 + 3


def test_batch_that_ends_during_a_pause_reports_the_deferred_article():
    end = time.monotonic() + 0.2
    done = list(main.in_parallel(["x", "y"], lambda job: PdfResult(reason=HOST_PAUSED, retry_at=time.monotonic() + 5, site_paused=True),
                                 lambda job: "a", 1, lambda: time.monotonic() >= end))
    assert time.monotonic() - end < 2
    assert [(job, result and result.reason) for job, result in done] == [("x", HOST_PAUSED), ("y", None)]


def test_deferred_wait_grows_and_old_rows_stay_eligible(tmp_path):
    path = tmp_path / "q.csv"
    old = (date.today() - timedelta(days=400)).isoformat()
    path.write_text("record_id,title,doi,pdf_url,attempts,last_reason,first_failed,last_attempt,status,next_retry\n"
                    f"r1,A,,,0,dominio_pausado,{old},,pendiente,2026-12-31\nr2,B,,,0,dominio_pausado,{old},,pendiente,\n")
    queue = RetryQueue(path)
    records = [{"record_id": "r1", "title": "A"}, {"record_id": "r2", "title": "B"}]
    assert queue.due(records, set()) == records
    queue.add(records[0], HOST_PAUSED)
    assert queue.rows["r1"]["next_retry"] == (date.today() + timedelta(days=14)).isoformat()
    queue.add(records[1], API_PAUSED, wait=20 * 86400)
    assert queue.rows["r2"]["next_retry"] >= (date.today() + timedelta(days=20)).isoformat()
    assert [row["attempts"] for row in queue.rows.values()] == [0, 0]


def test_main_report_separates_deferred_from_failed(web, run, monkeypatch, tmp_path):
    web.routes["/1.pdf"] = (429, {"Retry-After": "7200"}, b"")
    monkeypatch.setenv("PDF_WORKERS", "1")
    report = run({"1", "2"}, Drive())
    assert (report["download_failed"], report["deferred"]) == (1, 1)
    assert report["failure_reasons"] == {"http_429": 1, HOST_PAUSED: 1}


def test_records_under_review_do_not_stop_the_run(web, run, monkeypatch, tmp_path):
    data = tmp_path / "datos"
    data.mkdir()
    with (data / "extraccion_2026_12_31.csv").open("w", newline="") as handle:
        csv.writer(handle).writerows([["filename", "status", "record_id"], ["x.pdf", "otro_documento", "1"]])
    monkeypatch.setattr(main, "DATA_DIR", data)
    web.routes["/2.pdf"] = (200, {}, PDF)
    report = run({"1", "2"}, Drive())
    assert (report["not_attempted"], report["uploaded_to_drive"]) == (1, 1) and web.hits["/1.pdf"] == 0


def test_long_names_in_other_alphabets_can_be_saved(web, make, tmp_path):
    record = {"record_id": "1", "title": "การบริหาร" * 20, "authors": "สมชาย", "publication_year": "2026", "pdf_url": web.base + "/a.pdf"}
    web.routes["/a.pdf"] = (200, {}, PDF)
    name = main.build_pdf_filename(record)
    assert len(name.encode()) <= 230 and name.endswith(".pdf")
    assert make().resolve(record, tmp_path / name).path


def test_batch_state_counts_deferred_apart(tmp_path, monkeypatch):
    import json
    import sys
    rows = [{"record_id": f"r{n}", "title": f"Gestión escolar número {n}", "authors": "Ana Paz", "publication_year": "2026",
             "doi": f"10.1234/{n}", "pdf_url": f"https://s{n}.org/a.pdf", "estado": "pendiente"} for n in range(1949)]
    for name in ("conciliacion_2026_12_31.csv", "master_records.csv", "drive_manifest.csv"):
        with (tmp_path / name).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=[*rows[0], "filename"])
            writer.writeheader()
            writer.writerows([] if "manifest" in name else rows)
    for name, target in (("DATA", tmp_path), ("LOG", tmp_path / "lote.csv"), ("STATE", tmp_path / "estado.json"), ("QUEUE", tmp_path / "q.csv")):
        monkeypatch.setattr(recover, name, target)
    queue = RetryQueue(recover.QUEUE)
    for row in rows[:2]:
        queue.add(row, BUDGET)
    queue.save()
    monkeypatch.setenv("DRIVE_FOLDER_ID", "x")
    monkeypatch.setitem(sys.modules, "drive_uploader", SimpleNamespace(DriveUploader=lambda folder: SimpleNamespace(existing_names=set)))
    reasons = {"r0": HOST_PAUSED, "r1": "http_404"}
    monkeypatch.setattr(recover, "build_pdf_resolver", lambda deadline: SimpleNamespace(
        resolve=lambda record, path: PdfResult(reason=reasons[record["record_id"]])))
    recover.run(SimpleNamespace(limit=10, minutes=1, publish=False))
    state = json.loads(recover.STATE.read_text())
    assert (state["processed"], state["failed"], state["deferred"], state["phase"]) == (2, 1, 1, "complete")
    assert {r["record_id"]: r["result"] for r in recover.read(recover.LOG)} == {"r0": "deferred", "r1": "failed"}


def test_healthy_site_is_not_held_by_a_copy_in_a_paused_host(web, make, tmp_path):
    """40 PDF de un sitio sano; tres dependen además de una copia en otro host, en pausa."""
    copies = other_host(web)
    for n in range(40):
        web.routes[f"/{n}.pdf"] = (200, {}, PDF) if n > 2 else (404, {}, b"")
        web.routes[f"/openalex/W{n}"] = as_json({"best_oa_location": {"is_oa": True, "pdf_url": f"{copies}/c{n}.pdf"}})
        web.routes[f"/c{n}.pdf"] = (200, {}, PDF)
    end = time.monotonic() + 20
    resolver = make(run_deadline=end)
    back = resolver._paused_until[copies.split("//")[1]] = time.monotonic() + 3
    jobs = [{"record_id": f"r{n}", "openalex_id": f"W{n}", "title": "T", "pdf_url": f"{web.base}/{n}.pdf"} for n in range(40)]
    before, after = [], []
    for job, result in main.in_parallel(jobs, lambda r: resolver.resolve(r, tmp_path / f"{r['record_id']}.pdf"),
                                        main.pdf_site, 5, lambda: time.monotonic() >= end):
        (before if time.monotonic() < back else after).append(job["record_id"])
        assert result.path
    assert len(before) == 37 and sorted(after) == ["r0", "r1", "r2"]
    assert [web.hits[f"/{n}.pdf"] for n in range(3)] == [1, 1, 1]  # el enlace propio no se repite


def test_held_jobs_have_a_limit_and_come_out_once():
    tries, active, overlaps, lock = Counter(), Counter(), [], threading.Lock()

    def work(job):
        with lock:
            tries[job] += 1
            active[job[0]] += 1
            overlaps.append(active[job[0]] > 1)
        time.sleep(0.003)
        with lock:
            active[job[0]] -= 1
        # Los pares esperan siempre a otro servidor; uno de cada seis, a su propio sitio.
        return PdfResult(reason=HOST_PAUSED, retry_at=time.monotonic() + 0.02 if job[1] % 2 == 0 else 0, site_paused=job[1] % 6 == 0)

    jobs = [(site, n) for n in range(12) for site in range(4)]
    done = list(main.in_parallel(jobs, work, lambda job: job[0], 3, lambda: False, max_pauses=3))
    assert sorted(job for job, _ in done) == sorted(jobs) and all(result for _, result in done) and not any(overlaps)
    assert max(tries.values()) == 4 and all(tries[job] == 1 for job in jobs if job[1] % 2)


def as_candidate(record, queue):
    from vinculos_pdf import PdfsEnDrive
    queue.rows[record["record_id"]]["next_retry"] = "2026-01-01"
    return recover.candidates([{"record_id": record["record_id"], "estado": "pendiente"}],
                              {record["record_id"]: record}, queue, {}, PdfsEnDrive())


def test_refused_link_with_an_unasked_copy_is_deferred(web, make, tmp_path):
    web.routes["/a.pdf"] = (403, {}, b"")
    web.routes["/openalex/W1"] = as_json({"best_oa_location": {"is_oa": True, "pdf_url": other_host(web) + "/ok.pdf"}})
    web.routes["/ok.pdf"] = (200, {}, PDF)
    record = {"record_id": "r", "title": "Título", "openalex_id": "W1", "pdf_url": web.base + "/a.pdf"}
    resolver, copies = make(), other_host(web).split("//")[1]
    resolver._paused_until[copies] = time.monotonic() + 60
    first = resolver.resolve(record, tmp_path / "a.pdf")
    assert (first.reason, first.asked, first.site_paused) == (HOST_PAUSED, "http_403", False) and first.retry_at
    queue = RetryQueue(tmp_path / "q.csv")
    assert recover.accept(record, first, None, queue)[0] == "deferred"
    row = queue.rows["r"]
    # Gasta un intento, porque el enlace propio sí se pidió, y no se lo vuelve a molestar por dos semanas.
    assert row["attempts"] == 1 and row["next_retry"] == (date.today() + timedelta(days=14)).isoformat()
    assert as_candidate(record, queue) == [record]
    for _ in range(3):
        queue.add(record, first.reason, 0, first.asked)
    assert row["status"] == "agotado" and row["next_retry"] == (date.today() + timedelta(days=120)).isoformat()
    # En la misma tanda, al vencer la pausa va directo a la copia.
    resolver._paused_until.clear()
    assert resolver.resolve(record, tmp_path / "a.pdf").path and web.hits["/a.pdf"] == 1


def test_refused_link_is_final_only_if_an_api_answered(web, make, tmp_path):
    web.routes["/a.pdf"] = (403, {}, b"")
    record = {"record_id": "r", "title": "Título", "openalex_id": "W1", "pdf_url": web.base + "/a.pdf"}
    resolver = make(openalex_api=other_host(web) + "/openalex/")
    resolver._paused_until[other_host(web).split("//")[1]] = time.monotonic() + 40000
    result = resolver.resolve(record, tmp_path / "a.pdf")
    assert (result.reason, result.asked) == (API_PAUSED, "http_403")
    queue = RetryQueue(tmp_path / "q.csv")
    recover.accept(record, result, None, queue)
    assert as_candidate(record, queue) == [record]
    genuine = make().resolve(record, tmp_path / "a.pdf")  # OpenAlex contesta que no hay copia
    assert recover.accept(record, genuine, None, queue) == ("failed", "", "http_403")
    assert as_candidate(record, queue) == []


def test_retry_after_is_honoured_in_the_queue_with_a_ceiling(web, make, tmp_path):
    queue, dates = RetryQueue(tmp_path / "q.csv"), {}
    for seconds in (7200, 31536000):
        web.routes["/a.pdf"] = (429, {"Retry-After": str(seconds)}, b"")
        record = {"record_id": str(seconds), "title": "T", "pdf_url": web.base + "/a.pdf"}
        result = make().resolve(record, tmp_path / "a.pdf")
        assert result.reason == "http_429"
        queue.add(record, result.reason, result.wait)
        dates[seconds] = queue.rows[str(seconds)]["next_retry"]
    assert date.today() + timedelta(days=1) <= date.fromisoformat(dates[7200]) <= date.today() + timedelta(days=2)
    assert dates[31536000] == (date.today() + timedelta(days=30)).isoformat()
