import main


def test_unauthorized_cursor_continues_with_numbered_pages(monkeypatch):
    calls = []
    def get(params):
        calls.append(params)
        if params.get("cursor") == "next":
            raise main.SourceError("HTTP 401", 401)
        page = params.get("page", 1)
        return {"results": [{"id": page}], "meta": {"count": 3, "next_cursor": "next"}}

    monkeypatch.setattr(main, "openalex_get", get)
    monkeypatch.setattr(main.time, "sleep", lambda _: None)
    run = main.SourceRun()
    works = main.query_openalex("school management", "2026-08-30", run, True)
    assert [w["id"] for w in works] == [1, 2, 3]
    assert [p.get("page") for p in calls] == [None, None, 2, 3]
    assert all("cursor" not in p for p in calls[2:])
    assert run.completa and run.consultados == 3 and run.avisos
