"""Conciliar el listado de la aplicación con inventarios verificados por otra conexión."""
import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

FIELDS = ["drive_file_id", "filename", "size", "modified_time", "web_view_link", "doi",
          "preview_url", "open_url"]


def read_rows(path):
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def index(rows):
    result = {}
    for row in rows:
        key = row.get("drive_file_id")
        if not key or not row.get("filename"):
            raise ValueError("Inventario de Drive con ID o nombre vacío")
        if key in result and result[key] != row:
            raise ValueError("El listado de Drive tiene metadatos incompatibles para el mismo ID")
        result[key] = row
    return result


def reconcile(folder, source, scope):
    manifest = folder / "drive_manifest.csv"
    previous = index(read_rows(manifest)) if manifest.exists() else {}
    live = index(read_rows(source))
    if not live and previous:
        raise ValueError("Drive devolvió un listado vacío. Se conserva el manifiesto previo.")
    supplements = {}
    for path in sorted(folder.glob("drive_adicional_*.csv")):
        supplements.update(index(read_rows(path)))
    # Las bajas se documentan en el registro de curaduría previo a la publicación.
    ledger = folder / "drive_deduplication_report.json"
    if ledger.exists():
        ops = json.loads(ledger.read_text(encoding="utf-8"))
        for group in ("moves", "invalid_downloads"):
            for item in ops.get(group, []):
                supplements.pop(item.get("id"), None)
    combined = dict(live)
    for key, row in supplements.items():
        if key not in live:
            combined[key] = row
        elif not live[key].get("doi") and row.get("doi"):
            combined[key] = dict(live[key], doi=row["doi"])
    # Conservar DOI curados si el ID y el tamaño coinciden con el corte anterior.
    for key, row in combined.items():
        old = previous.get(key, {})
        if (not row.get("doi") and old.get("doi") and row.get("size")
                and old.get("size") == row["size"] and old.get("filename") == row["filename"]):
            row["doi"] = old["doi"]
    quarantine = folder / "drive_quarantine.csv"
    blocklist = {r["drive_file_id"]: r["reason"] for r in read_rows(quarantine)} if quarantine.exists() else {}
    inventory_total = len(combined)
    blocked = set(blocklist).intersection(combined)
    for key in blocked:
        del combined[key]
    excluded = set(previous) - set(combined) - blocked
    if excluded:
        print(f"::warning::{len(excluded)} ID del manifiesto previo ya no figuran en los listados. Verificar bajas.")
    log = folder / "extraction_log.csv"
    statuses = [r.get("status", "") for r in read_rows(log)] if log.exists() else []
    health = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "run_id": os.getenv("GITHUB_RUN_ID", ""),
        "scope_class": scope if scope in {"drive.file", "lectura", "metadatos", "sin_dato"} else "sin_dato",
        "visible": len(live),
        "inventory_total": inventory_total,
        "quarantined": len(blocked),
        "provider_blocked": sum(blocklist[key] == "cannotDownloadAbusiveFile" for key in blocked),
        "supplement_only": len(set(supplements) - set(live)),
        "manifest": len(combined),
        "missing_previous": len(excluded),
        "duplicate_names": len(combined) - len({r["filename"] for r in combined.values()}),
        "pending_downloads": sum(s.startswith("pendiente") for s in statuses),
        "http_403": sum("403" in s for s in statuses),
        "extracted_ok": statuses.count("ok"),
    }
    if health["supplement_only"]:
        print(f"::warning::{health['supplement_only']} PDF del inventario complementario no aparecen en el listado actual. Validar vigencia y alcance OAuth.")
    if health["pending_downloads"] or health["http_403"]:
        print(f"::warning::Descargas pendientes: {health['pending_downloads']}. Respuestas 403: {health['http_403']}.")
    if health["quarantined"]:
        print(f"::warning::{health['quarantined']} exclusiones bibliográficas o de seguridad. Alertas de Drive: {health['provider_blocked']}.")
    if health["duplicate_names"]:
        print(f"::warning::{health['duplicate_names']} nombres repetidos en Drive. Revisar por ID.")
    health["status"] = "revisar" if any(health[k] for k in (
        "supplement_only", "quarantined", "missing_previous", "pending_downloads", "http_403", "duplicate_names"
    )) else "ok"
    temp = manifest.with_suffix(".csv.tmp")
    with temp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(combined.values())
    temp.replace(manifest)
    report = folder / "drive_visibility.json"
    report.write_text(json.dumps(health, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    line = (f"Drive · {len(live)} visibles · {health['supplement_only']} solo en inventario complementario"
            f" · {len(combined)} indexados · {health['http_403']} errores 403 · alcance {health['scope_class']}")
    print(line)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            print(line, file=f)
    return health


if __name__ == "__main__":
    reconcile(Path("data"), Path(sys.argv[1]), sys.argv[2])
