#!/usr/bin/env python3
"""Guarda el corpus de textos en partes: GitHub rechaza archivos de más de 100 MB.

  partir    data/corpus.csv.gz → data/corpus.csv.gz + data/corpus-parte-2.csv.gz, …
  reunir    junta las partes en data/corpus.csv.gz para que lo lean los demás scripts
  reunir --vincular   además completa DOI, título, autores y año con el catálogo,
            reconociendo cada PDF por su nombre

La primera parte conserva el nombre de siempre. El resultado es determinista: si no hay textos
nuevos, los archivos no cambian.
"""
from __future__ import annotations

import csv
import gzip
import io
import re
import sys
from pathlib import Path

LIMIT = 60_000_000
FIELDS = {"doi": "doi", "titulo": "title", "anio": "publication_year", "autores": "authors", "revista": "origin"}
csv.field_size_limit(250_000_000)


def parts(data: Path) -> list[Path]:
    extra = sorted(data.glob("corpus-parte-*.csv.gz"), key=lambda p: int(re.search(r"\d+", p.name[13:]).group()))
    return [p for p in [data / "corpus.csv.gz", *extra] if p.exists()]


def read(files: list[Path]) -> tuple[list[str], list[dict[str, str]]]:
    fields: list[str] = []
    rows: dict[str, dict[str, str]] = {}
    excluded = set()
    if files:
        ledger = files[0].parent / "drive_quarantine.csv"
        if ledger.exists():
            with ledger.open(encoding="utf-8-sig", newline="") as stream:
                excluded = {item["filename"] for item in csv.DictReader(stream)
                            if item["reason"] in {"informe_incorrecto", "otro_documento"}}
    for file in files:
        with gzip.open(file, "rt", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            fields = fields or list(reader.fieldnames or [])
            for row in reader:
                if row["filename"] in excluded:
                    continue
                previous = rows.get(row["filename"])
                if previous is None or (previous.get("status") != "ok" and row.get("status") == "ok"):
                    rows[row["filename"]] = row
    return fields, list(rows.values())


def write(path: Path, fields: list[str], rows: list[dict[str, str]], limit: float = float("inf")) -> int:
    """Escribe filas hasta el límite comprimido y devuelve cuántas entraron."""
    temporary = path.with_name(path.name + ".tmp")
    done = 0
    with temporary.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as packed, \
                io.TextIOWrapper(packed, encoding="utf-8", newline="") as text:
            writer = csv.DictWriter(text, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
                done += 1
                if done % 20 == 0:
                    text.flush()
                    if raw.tell() >= limit:
                        break
    temporary.replace(path)
    return done


def partir(data: Path, limit: float = LIMIT) -> int:
    main = data / "corpus.csv.gz"
    if not main.exists() or main.read_bytes()[:2] != b"\x1f\x8b":
        return 0
    old = parts(data)
    if len(old) == 1 and main.stat().st_size <= limit:
        return 1
    fields, rows = read(old)
    number = 0
    while rows:
        number += 1
        target = main if number == 1 else data / f"corpus-parte-{number}.csv.gz"
        rows = rows[write(target, fields, rows, limit):]
    for path in old[1:]:
        if int(re.search(r"\d+", path.name[13:]).group()) > number:
            path.unlink()
    return number


def reunir(data: Path, link: bool = False) -> tuple[int, int]:
    files = parts(data)
    if not files:
        return 0, 0
    fields, rows = read(files)
    linked = vincular(rows, data) if link else 0
    write(data / "corpus.csv.gz", fields, rows)
    return len(rows), linked


def vincular(rows: list[dict[str, str]], data: Path) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from vinculos_pdf import clave, doi_limpio, nombres_posibles
    by_key: dict[str, dict[str, str]] = {}
    with (data / "master_records.csv").open(encoding="utf-8-sig", newline="") as handle:
        for record in csv.DictReader(handle):
            for key in nombres_posibles(record):
                by_key.setdefault(key, record)
    count = 0
    for row in rows:
        record = by_key.get(clave(row["filename"])) or by_key.get(clave(doi_limpio(row.get("doi"))))
        if record:
            count += 1
            row.update({target: record.get(source) or "" for target, source in FIELDS.items()})
            # Sin DOI se usa el identificador del registro: es la clave con que lo buscan los demás scripts.
            row["doi"] = record.get("doi") or record["record_id"]
    return count


if __name__ == "__main__":
    folder = Path("data")
    if sys.argv[1:2] == ["partir"]:
        print(f"Corpus de textos en {partir(folder)} parte(s)")
    elif sys.argv[1:2] == ["reunir"]:
        total, linked = reunir(folder, "--vincular" in sys.argv)
        print(f"Corpus de textos: {total} documentos" + (f", {linked} vinculados al catálogo" if "--vincular" in sys.argv else ""))
    else:
        raise SystemExit(__doc__)
