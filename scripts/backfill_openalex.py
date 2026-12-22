#!/usr/bin/env python3
"""Completa registros ya cargados con datos que OpenAlex tiene y no se guardaban.

Pide hasta 50 obras por consulta (campo openalex_id del maestro) y guarda:
- data/openalex_references.csv.gz: referencias citadas (record_id, openalex_id,
  referenced_works con identificadores W… separados por «;»). Una fila sin
  referencias significa que se consultó y OpenAlex no registra ninguna.
- data/openalex_oa_locations.csv.gz: copias en acceso abierto y estado de la
  consulta. Es también la memoria que permite retomar: lo que figura allí no se
  vuelve a pedir.
- con --apply, data/master_records.csv: volumen, número y páginas (solo si
  faltan los tres), licencia (si falta) y procedencia de las palabras clave (solo si todas las del
  registro coinciden con las que hoy da OpenAlex).

Se puede cortar en cualquier momento. Los registros sin openalex_id no se tocan:
de esos se ocupa scripts/enrich_metadata.py.

Uso: python scripts/backfill_openalex.py --apply [--minutos 10] [--limite N]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import main as scraper  # noqa: E402

LOCATIONS = ROOT / "data" / "openalex_oa_locations.csv.gz"
LOCATION_FIELDS = ["record_id", "openalex_id", "estado", "consultado", "oa_status", "pdf_urls", "landing_urls", "license"]
SELECT = "id,biblio,referenced_works,keywords,topics,open_access,locations,best_oa_location,primary_location"
BATCH = 50  # máximo de valores por filtro que se usa aquí
SAVE_EVERY = 10


def load_locations() -> Dict[str, Dict[str, str]]:
    if not LOCATIONS.exists():
        return {}
    with gzip.open(LOCATIONS, "rt", encoding="utf-8", newline="") as fh:
        return {row["record_id"]: row for row in csv.DictReader(fh)}


def location_row(record_id: str, work_id: str, work: Optional[Dict[str, Any]]) -> Dict[str, str]:
    row = {"record_id": record_id, "openalex_id": work_id, "consultado": date.today().isoformat(),
           "estado": "ok" if work else "no_encontrado", "oa_status": "", "pdf_urls": "", "landing_urls": "", "license": ""}
    if work:
        # «sin_dato» distingue lo ya consultado de lo pedido antes de que existiera la columna.
        row["license"] = scraper.extract_license(work) or "sin_dato"
        open_copies = [loc for loc in work.get("locations") or [] if isinstance(loc, dict) and loc.get("is_oa")]
        row["oa_status"] = str(scraper.as_dict(work.get("open_access")).get("oa_status") or "")
        for field, key in (("pdf_urls", "pdf_url"), ("landing_urls", "landing_page_url")):
            urls = (str(loc.get(key) or "").strip().replace(" ", "%20") for loc in open_copies)
            row[field] = " ".join(dict.fromkeys(u for u in urls if u))
    return row


def complete_row(row: Dict[str, Any], work: Dict[str, Any]) -> bool:
    changed = scraper.fill_biblio(row, scraper.extract_biblio(work))
    changed = scraper.fill_license(row, {"license": scraper.extract_license(work)}) or changed
    if not str(row.get("keyword_provenance") or "").strip() and scraper.keywords_come_from(
            row.get("keywords"), scraper.extract_keywords(work)):
        row["keyword_provenance"] = scraper.keyword_provenance(work)
        changed = True
    return changed


def run(args: argparse.Namespace) -> Dict[str, int]:
    deadline = time.monotonic() + args.minutos * 60 if args.minutos else None
    if args.apply:
        scraper.migrate_master_csv_schema()
    master = scraper.read_all_records()
    references = scraper.load_references()
    locations = load_locations()

    def is_pending(row: Dict[str, Any]) -> bool:
        rid, work_id = row.get("record_id"), scraper.openalex_short_id(row.get("openalex_id"))
        known = locations.get(rid)
        if not rid or not work_id:
            return False
        if not known or known["openalex_id"] != work_id:
            return True
        return args.reintentar if known["estado"] == "no_encontrado" else rid not in references or not known.get("license")

    pending = [row for row in master if is_pending(row)]
    total_pending = len(pending)
    if args.limite:
        pending = pending[: args.limite]
    print(f"Pendientes: {total_pending}")
    stats = {"consultados": 0, "no_encontrados": 0, "con_referencias": 0, "maestro_completados": 0}
    dirty = False

    def save() -> None:
        nonlocal dirty
        scraper.save_references(references)
        scraper.save_gzip_csv(LOCATIONS, LOCATION_FIELDS, list(locations.values()))
        if args.apply and dirty:
            scraper.write_all_records(master)
            dirty = False

    try:
        for number, start in enumerate(range(0, len(pending), BATCH), 1):
            if deadline and time.monotonic() >= deadline:
                print("Presupuesto de tiempo agotado; sigue en la próxima corrida.")
                break
            batch = pending[start:start + BATCH]
            ids = list(dict.fromkeys(scraper.openalex_short_id(r["openalex_id"]) for r in batch))
            try:
                data = scraper.openalex_get({"filter": "openalex:" + "|".join(ids), "per-page": BATCH}, SELECT)
            except scraper.SourceError as exc:
                print(f"OpenAlex no respondió ({exc}); lo hecho queda guardado y se retoma después.")
                break
            works = {scraper.openalex_short_id(w.get("id")): w for w in data["results"] if isinstance(w, dict)}
            if not works:
                # Un lote entero sin resultados indica un problema de la consulta, no 50 obras borradas.
                print("Lote sin ningún resultado; se detiene sin marcarlo.")
                break
            for row in batch:
                rid, work_id = row["record_id"], scraper.openalex_short_id(row["openalex_id"])
                work = works.get(work_id)
                locations[rid] = location_row(rid, work_id, work)
                stats["consultados"] += 1
                if work is None:
                    stats["no_encontrados"] += 1
                    continue
                cited = scraper.extract_references(work)
                references[rid] = scraper.reference_row(rid, work_id, cited)
                stats["con_referencias"] += bool(cited)
                if args.apply and complete_row(row, work):
                    stats["maestro_completados"] += 1
                    dirty = True
            if number % SAVE_EVERY == 0:
                save()
                print(f"  {stats['consultados']}/{total_pending}")
            time.sleep(args.pausa)
    finally:
        if stats["consultados"]:
            save()
    print(stats)
    return stats


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="completar también el maestro")
    parser.add_argument("--minutos", type=float, default=0, help="presupuesto de tiempo (0 = sin límite)")
    parser.add_argument("--limite", type=int, default=0, help="máximo de registros en esta corrida")
    parser.add_argument("--pausa", type=float, default=0.5, help="segundos entre consultas")
    parser.add_argument("--reintentar", action="store_true", help="volver a pedir los no encontrados")
    run(parser.parse_args(argv))


if __name__ == "__main__":
    main()
