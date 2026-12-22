"""Extracción de textos contra un Drive simulado (requiere R con httr, readr, dplyr y pdftools)."""
import csv
import gzip
import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "extract_corpus.R"
PACKAGES = "all(sapply(c('httr','readr','dplyr','pdftools'), requireNamespace, quietly=TRUE))"
pytestmark = pytest.mark.skipif(
    shutil.which("Rscript") is None or "TRUE" not in subprocess.run(["Rscript", "-e", PACKAGES], capture_output=True, text=True).stdout,
    reason="requiere R y sus paquetes")


def pdf(text):
    lines = " ".join(f"({text} linea {i}) Tj 0 -14 Td" for i in range(12))
    stream = f"BT /F1 12 Tf 50 700 Td {lines} ET".encode()
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
               b"<</Length %d>>stream\n" % len(stream) + stream + b"\nendstream", b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    body, offsets = b"%PDF-1.4\n", []
    for number, content in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj" % number + content + b"endobj\n"
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return body + b"xref\n0 6\n0000000000 65535 f \n" + table + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(body)


def test_token_is_renewed_and_failed_downloads_stay_pending(tmp_path):
    token = {"number": 0, "time": 0.0}
    broken = {"f2"}

    class Drive(BaseHTTPRequestHandler):
        def answer(self, status, body):
            self.send_response(status)
            self.send_header("Content-Type", "application/json" if body[:1] == b"{" else "application/pdf")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            token.update(number=token["number"] + 1, time=time.time())
            self.answer(200, json.dumps({"access_token": f"k{token['number']}"}).encode())

        def do_GET(self):
            if self.headers.get("Authorization") != f"Bearer k{token['number']}" or time.time() - token["time"] > 3:
                return self.answer(401, b"{}")
            name = self.path.split("?")[0].rsplit("/", 1)[-1]
            if name == "files":
                return self.answer(200, json.dumps({"files": [{"id": f"f{i}", "name": f"10.1_{i}.pdf"} for i in range(8)]}).encode())
            time.sleep(0.6)
            self.answer(*((404, b"{}") if name in broken else (200, b"%PDF-roto" if name == "f3" else pdf(name))))

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Drive)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    (tmp_path / "data").mkdir()
    (tmp_path / "data/master_records.csv").write_text("record_id,doi,title,publication_year,authors,origin\na,10.1/1,Uno,2024,Ana,Rev\n", encoding="utf-8")

    def run():
        subprocess.run(["Rscript", str(SCRIPT)], cwd=tmp_path, check=True, capture_output=True, env={
            **os.environ, "GOOGLE_TOKEN_URL": base + "/token", "GOOGLE_FILES_URL": base + "/files", "DRIVE_FOLDER_ID": "x",
            "TOKEN_MINUTOS": "0.03", "no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"})
        with gzip.open(tmp_path / "data/corpus.csv.gz", "rt", encoding="utf-8", newline="") as handle:
            return {row["filename"]: row for row in csv.DictReader(handle)}

    first = run()
    assert token["number"] > 1 and sorted(first) == [f"10.1_{i}.pdf" for i in (0, 1, 3, 4, 5, 6, 7)]
    assert first["10.1_3.pdf"]["status"].startswith("error") and "f7 linea 1" in first["10.1_7.pdf"]["texto"]
    broken.clear()
    second = run()
    assert len(second) == 8 and second["10.1_2.pdf"]["status"] == "ok"
    assert second["10.1_1.pdf"]["titulo"] == "Uno" and second["10.1_0.pdf"]["titulo"] == ""
    server.shutdown()
