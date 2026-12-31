import csv
import json
import pytest
from scripts.reconcile_drive import reconcile


def write(path, data):
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["drive_file_id", "filename", "doi"])
        writer.writerows(data)


def test_reconcile_many_inventories(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    write(tmp_path/"live.csv", [("a", "new.pdf", ""), ("b", "manual.pdf", "")])
    write(tmp_path/"drive_adicional_01.csv", [("a", "old.pdf", "10.x/1"), ("c", "c.pdf", "")])
    write(tmp_path/"drive_adicional_02.csv", [("c", "corrected.pdf", ""), ("d", "d.pdf", "")])
    (tmp_path/"drive_deduplication_report.json").write_text(json.dumps({"moves":[{"id":"d"}]}))
    (tmp_path/"extraction_log.csv").write_text("status\nok\npendiente: Forbidden (HTTP 403).\n")
    stats = reconcile(tmp_path, tmp_path/"live.csv", "drive.file")
    assert stats["visible"] == 2 and stats["manifest"] == 3 and stats["supplement_only"] == 1
    assert stats["http_403"] == stats["pending_downloads"] == stats["extracted_ok"] == 1
    assert stats["status"] == "revisar"
    assert "drive.file" in (tmp_path/"summary").read_text()
    rows = list(csv.DictReader((tmp_path/"drive_manifest.csv").open()))
    assert rows[0]["filename"] == "new.pdf" and rows[0]["doi"] == "10.x/1"
    assert rows[2]["filename"] == "corrected.pdf"


def test_empty_or_ambiguous_listing_preserves_inventory(tmp_path):
    write(tmp_path/"drive_manifest.csv", [("a", "previous.pdf", "")])
    for rows in [[], [("a", "new.pdf", ""), ("a", "wrong.pdf", "")], [("", "unknown.pdf", "")]]:
        write(tmp_path/"live.csv", rows)
        with pytest.raises(ValueError):
            reconcile(tmp_path, tmp_path/"live.csv", "sin_dato")
        assert "previous.pdf" in (tmp_path/"drive_manifest.csv").read_text()


def test_scope_never_exposes_token_and_restoration_deduplicates(tmp_path):
    write(tmp_path/"live.csv", [("a","new.pdf","")])
    write(tmp_path/"drive_adicional_01.csv", [("a","new.pdf","")])
    stats = reconcile(tmp_path,tmp_path/"live.csv","not-safe")
    assert stats["status"] == "ok" and stats["manifest"] == stats["visible"] == 1
    assert "not-safe" not in (tmp_path/"drive_visibility.json").read_text()


def test_quarantine_separates_physical_inventory_from_bibliographic_manifest(tmp_path):
    (tmp_path/"live.csv").write_text("drive_file_id,filename,open_url\na,item.pdf,https://example.org/blocked\n")
    (tmp_path/"drive_quarantine.csv").write_text("drive_file_id,reason\na,cannotDownloadAbusiveFile\n")
    stats = reconcile(tmp_path,tmp_path/"live.csv","lectura")
    assert stats["quarantined"] == 1 and stats["status"] == "revisar"
    assert stats["inventory_total"] == 1 and stats["provider_blocked"] == 1 and stats["manifest"] == 0
    assert not list(csv.DictReader((tmp_path/"drive_manifest.csv").open()))
