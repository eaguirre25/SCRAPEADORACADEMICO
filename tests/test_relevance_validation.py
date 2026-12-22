import importlib.util
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ev", ROOT / "scripts" / "evaluate_relevance_validation.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


def test_weighted_precision_and_recall(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Muestra"
    ws.append(["record_id", "pertinente"])
    est = wb.create_sheet("Estratos")
    est.append(["record_id", "fuente", "decision_filtro"])
    pop = wb.create_sheet("Poblacion")
    pop.append(["fuente", "decision_filtro", "registros", "muestra"])
    # Incluidos: 3 de 4 pertinentes (población 400). No incluidos: 1 de 4 (población 100).
    for i, label in enumerate(["si", "si", "si", "no"]):
        ws.append([f"a{i}", label]); est.append([f"a{i}", "OpenAlex", "incluido"])
    for i, label in enumerate(["si", "no", "no", "no", "dudoso"]):
        ws.append([f"b{i}", label]); est.append([f"b{i}", "OpenAlex", "no incluido"])
    pop.append(["OpenAlex", "incluido", 400, 4])
    pop.append(["OpenAlex", "no incluido", 100, 5])
    path = tmp_path / "m.xlsx"
    wb.save(path)
    result = ev.evaluate(path)
    assert result["total"]["precision"] == 0.75
    assert result["total"]["exhaustividad"] == round(300 / (300 + 25), 3)
    assert result["estratos"]["OpenAlex / no incluido"]["dudoso"] == 1


def test_current_filter_is_weighted_by_stratum(tmp_path):
    """El filtro vigente se mide con los pesos de los estratos del sorteo."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Muestra"
    ws.append(["record_id", "titulo", "fuente", "pertinente"])
    est = wb.create_sheet("Estratos")
    est.append(["record_id", "fuente", "decision_filtro"])
    cases = [("a", "Liderazgo escolar en primaria", "si", "incluido"),
             ("b", "Liderazgo directivo en una universidad", "no", "incluido"),
             ("c", "Dirección escolar y cambio", "si", "no incluido"),
             ("d", "Calidad del agua", "no", "no incluido")]
    for rid, title, label, decision in cases:
        ws.append([rid, title, "OpenAlex", label]); est.append([rid, "OpenAlex", decision])
    pop = wb.create_sheet("Poblacion")
    pop.append(["fuente", "decision_filtro", "registros", "muestra"])
    pop.append(["OpenAlex", "incluido", 80, 2])
    pop.append(["OpenAlex", "no incluido", 20, 2])
    path = tmp_path / "m.xlsx"
    wb.save(path)
    result = ev.evaluate(path)
    assert result["total"]["precision"] == 0.5
    assert result["filtro_vigente_ponderado"] == {"precision": 1.0, "exhaustividad": 1.0}
