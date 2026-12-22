#!/usr/bin/env python3
"""Muestra de pertinencia de diciembre de 2026 clasificada por IA: sorteo, estimación y planilla.

ATENCIÓN: las marcas de data/validacion/estimacion_ia_2026-12.csv las hizo un modelo de
lenguaje (Claude) leyendo título y resumen. Son una ESTIMACIÓN, no una validación humana.

- sortear:   sorteo estratificado (fuente × decisión × idioma) sin los casos de la muestra
             anterior. Escribe por separado los textos a leer (sin decisión) y la clave.
- estimar:   precisión y exhaustividad ponderadas, con la clave original y con el filtro
             vigente, a partir del CSV.
- planilla:  100 casos para el investigador, proporcionales dentro de cada fuente × decisión.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import build_relevance_validation as brv  # noqa: E402
import relevance_filter as rf  # noqa: E402

SEED = 20261221
VAL = ROOT / "data" / "validacion"
MARKS = VAL / "estimacion_ia_2026-12.csv"
SHEET = VAL / "muestra_2026-12.xlsx"
ALLOCATION = {
    ("OpenAlex", "incluido", "en"): 60, ("OpenAlex", "incluido", "es"): 55,
    ("OpenAlex", "incluido", "pt"): 30, ("OpenAlex", "incluido", "otro"): 8,
    ("OpenAlex", "no incluido", "en"): 26, ("OpenAlex", "no incluido", "es"): 35,
    ("OpenAlex", "no incluido", "pt"): 14, ("OpenAlex", "no incluido", "otro"): 4,
    ("CONICET", "incluido", "es"): 32, ("CONICET", "incluido", "no-es"): 6,
    ("CONICET", "no incluido", "es"): 24, ("CONICET", "no incluido", "no-es"): 8,
}
# Planilla del investigador: reparto proporcional a la población por idioma, para que
# evaluate_relevance_validation.py (estratos fuente × decisión) no quede sesgado.
SHEET_ALLOCATION = {
    ("OpenAlex", "incluido", "en"): 25, ("OpenAlex", "incluido", "es"): 18,
    ("OpenAlex", "incluido", "pt"): 6, ("OpenAlex", "incluido", "otro"): 1,
    ("OpenAlex", "no incluido", "en"): 5, ("OpenAlex", "no incluido", "es"): 13,
    ("OpenAlex", "no incluido", "pt"): 2,
    ("CONICET", "incluido", "es"): 14, ("CONICET", "incluido", "no-es"): 1,
    ("CONICET", "no incluido", "es"): 12, ("CONICET", "no incluido", "no-es"): 3,
}


def source_of(row: dict) -> str:
    return "CONICET" if "conicet" in rf.source_name(row).lower() else "OpenAlex"


def draw(out: Path) -> None:
    import openpyxl
    from lingua import Language as L, LanguageDetectorBuilder

    detector = LanguageDetectorBuilder.from_languages(
        L.SPANISH, L.ENGLISH, L.PORTUGUESE, L.INDONESIAN, L.FRENCH, L.GERMAN, L.TURKISH,
        L.ITALIAN, L.CATALAN, L.RUSSIAN).build()
    ws = openpyxl.load_workbook(brv.OUT, read_only=True)["Muestra"]
    values = list(ws.values)
    old = [dict(zip(values[0], v)) for v in values[1:]]
    old_ids = {str(r["record_id"]) for r in old}
    old_titles = {rf.norm(r["titulo"]) for r in old}
    strata = collections.defaultdict(list)
    rows = {}
    for row in brv.candidates():
        found = detector.detect_language_of(f"{row['title']}. {rf.clean_abstract(row)}"[:350])
        code = found.iso_code_639_1.name.lower() if found else "otro"
        code = code if code in ("es", "en", "pt") else "otro"
        source = source_of(row)
        if source == "CONICET" and code != "es":
            code = "no-es"
        rows[rf.record_key(row)] = row
        strata[(source, brv.final_status(row), code)].append(rf.record_key(row))
    rng = random.Random(SEED)
    sample = []
    for key in sorted(ALLOCATION):
        pool = sorted(i for i in strata[key] if i not in old_ids and rf.norm(rows[i]["title"]) not in old_titles)
        for n, rid in enumerate(rng.sample(pool, ALLOCATION[key])):
            sample.append({"record_id": rid, "fuente": key[0], "decision_filtro": key[1], "idioma": key[2],
                           "poblacion_estrato": len(strata[key]), "mitad": "AB"[n % 2]})
    rng.shuffle(sample)
    (out / "clave").mkdir(parents=True, exist_ok=True)
    (out / "clave" / "clave.json").write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")
    texts = [f"#{n} {rows[s['record_id']]['title']}\n  {rf.clean_abstract(rows[s['record_id']])[:1200]}"
             for n, s in enumerate(sample, 1)]
    (out / "textos_sin_decision.txt").write_text("\n".join(texts), encoding="utf-8")
    print(f"{len(sample)} casos en {out}; la clave quedó aparte en {out / 'clave'}")


def read_marks() -> list[dict]:
    with MARKS.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def estimate(marks: list[dict], decide, draws: int = 4000) -> dict:
    """Precisión y exhaustividad ponderadas; IC 95 % remuestreando dentro de cada estrato."""
    strata = collections.defaultdict(list)
    for m in marks:
        if m["marca_ia"] in ("si", "no"):
            key = (m["fuente"], m["decision_filtro"], m["idioma"])
            strata[key].append((m["marca_ia"] == "si", decide(m), int(m["poblacion_estrato"])))
    rng = random.Random(SEED)

    def once(resample: bool):
        inc = hit = pos = 0.0
        for items in strata.values():
            chosen = rng.choices(items, k=len(items)) if resample else items
            weight = items[0][2] / len(items)
            inc += weight * sum(d for _, d, _ in chosen)
            hit += weight * sum(d and s for s, d, _ in chosen)
            pos += weight * sum(s for s, _, _ in chosen)
        return (hit / inc if inc else None, hit / pos if pos else None)

    point = once(False)
    boots = [once(True) for _ in range(draws)]
    out = {"casos": sum(map(len, strata.values()))}
    for i, name in enumerate(("precision", "exhaustividad")):
        values = sorted(b[i] for b in boots if b[i] is not None)
        out[name] = round(point[i], 3)
        out[f"ic95_{name}"] = [round(values[int(.025 * len(values))], 3), round(values[int(.975 * len(values))], 3)]
    return out


def estimate_all() -> dict:
    marks = read_marks()
    rows = {rf.record_key(r): r for r in brv.candidates()}
    now = {m["record_id"]: brv.final_status(rows[m["record_id"]]) == "incluido"
           for m in marks if m["record_id"] in rows}
    result = {}
    for label, decide in (("filtro_al_sortear", lambda m: m["decision_filtro"] == "incluido"),
                          ("filtro_vigente", lambda m: now.get(m["record_id"], False))):
        for source in ("total", "OpenAlex", "CONICET"):
            for half in ("AB", "A", "B"):
                part = [m for m in marks if m["mitad"] in half and source in ("total", m["fuente"])]
                result[f"{label} / {source} / mitad {half}"] = estimate(part, decide)
    return result


def build_sheet(path: Path = SHEET) -> None:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    rows = {rf.record_key(r): r for r in brv.candidates()}
    by_stratum = collections.defaultdict(list)
    population = collections.Counter()
    for m in read_marks():
        key = (m["fuente"], m["decision_filtro"], m["idioma"])
        population[key] = int(m["poblacion_estrato"])
        if m["mitad"] == "B":  # la mitad que no se usó para ajustar las reglas
            by_stratum[key].append(m["record_id"])
    rng = random.Random(SEED + 1)
    sample = [(key, rid) for key, size in sorted(SHEET_ALLOCATION.items())
              for rid in rng.sample(sorted(by_stratum[key]), size)]
    rng.shuffle(sample)

    wb = openpyxl.Workbook()
    guide = wb.active
    guide.title = "Instrucciones"
    for line in [
        "Validación del filtro de pertinencia · diciembre de 2026 · 100 casos",
        "",
        "En la hoja «Muestra», completar la columna «pertinente» con si / no / dudoso (hay lista desplegable).",
        "",
        "si: el objeto de estudio es la dirección, gestión, gobierno o liderazgo de escuelas (inicial, primaria,",
        "secundaria), sus actores directivos o las políticas que los regulan.",
        "no: todo lo demás, incluida la gestión en educación superior (decisión del 5/10/2026).",
        "dudoso: con el título y el resumen no alcanza para decidir. No entra en el cálculo.",
        "",
        "Casos de frontera: si aparece alguno de estos, conviene anotar el motivo en «nota».",
        "· los directivos son solo los entrevistados y el tema es otro",
        "· supervisión o inspección educativa",
        "· liderazgo de los docentes, no de la conducción",
        "· clima o cultura organizacional de la escuela, sin mención de la conducción",
        "· reseñas, editoriales y presentaciones de dossier",
        "",
        "Ningún caso viene marcado. La planilla no muestra qué decidió el filtro ni ninguna otra clasificación.",
        "Al terminar: python scripts/evaluate_relevance_validation.py --planilla data/validacion/muestra_2026-12.xlsx",
    ]:
        guide.append([line])
    guide.column_dimensions["A"].width = 115
    guide["A1"].font = Font(bold=True, size=13)

    ws = wb.create_sheet("Muestra")
    fields = ["id_muestra", "titulo", "resumen", "pertinente", "nota", "palabras_clave", "anio", "tipo",
              "url", "fuente", "marcado_por", "record_id"]
    ws.append(fields)
    for i, (_, rid) in enumerate(sample, 1):
        r = rows[rid]
        ws.append([i, r.get("title", ""), rf.clean_abstract(r)[:5000] or "(sin resumen)", None, None,
                   r.get("keywords", ""), r.get("publication_year", ""), r.get("document_type", ""),
                   r.get("url", ""), rf.source_name(r), None, rid])
    widths = {"titulo": 45, "resumen": 100, "nota": 28, "palabras_clave": 28, "url": 28, "pertinente": 13}
    for col, field in enumerate(fields, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = widths.get(field, 11)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    for cells in ws.iter_rows(min_row=2):
        for cell in cells:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if isinstance(cell.value, str) and cell.value.startswith("="):
                cell.data_type = "s"
        ws.row_dimensions[cells[0].row].height = min(400, max(45, 15 * (len(cells[2].value) // 105 + 2)))
        cells[3].fill = PatternFill("solid", fgColor="FFF2CC")
    dv = DataValidation(type="list", formula1='"si,no,dudoso"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"D2:D{len(sample) + 1}")
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions
    ws.column_dimensions["L"].hidden = True

    # Las usa el script de evaluación; «veryHidden» no se puede abrir desde el menú.
    meta = wb.create_sheet("Estratos")
    meta.append(["record_id", "fuente", "decision_filtro"])
    for key, rid in sample:
        meta.append([rid, key[0], key[1]])
    pop = wb.create_sheet("Poblacion")
    pop.append(["fuente", "decision_filtro", "registros", "muestra"])
    for pair in dict.fromkeys(k[:2] for k in SHEET_ALLOCATION):
        pop.append([*pair, sum(n for k, n in population.items() if k[:2] == pair),
                    sum(1 for k, _ in sample if k[:2] == pair)])
    meta.sheet_state = pop.sheet_state = "veryHidden"
    wb.active = 0
    wb.save(path)
    print(f"{len(sample)} casos en {path}")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("accion", choices=["sortear", "estimar", "planilla"])
    parser.add_argument("--carpeta", type=Path, default=Path("muestra_ia"), help="salida de «sortear»")
    args = parser.parse_args(argv)
    if args.accion == "sortear":
        draw(args.carpeta)
    elif args.accion == "estimar":
        print(json.dumps(estimate_all(), ensure_ascii=False, indent=2))
    elif SHEET.exists():
        raise SystemExit(f"{SHEET} ya existe: borrarla a mano si de verdad hay que rehacerla (puede tener marcas).")
    else:
        build_sheet()


if __name__ == "__main__":
    main()
