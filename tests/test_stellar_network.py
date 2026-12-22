"""Pruebas de la lógica de la red temática (docs/stellar-network.js), ejecutadas con Node."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="requiere Node")


def run(expression):
    source = (ROOT / "docs" / "stellar-network.js").read_text(encoding="utf-8")
    script = f"const window={{}};\n{source}\nconst N=window.StellarNetwork;\nconsole.log(JSON.stringify({expression}));"
    result = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(result.stdout)


NODES = '[{id:"a",topic:"1",year:"2020"},{id:"b",topic:"",year:"2021"},{id:"c",topic:"2",year:"2022"},{id:"d",topic:"1",year:""},{id:"e",topic:"",year:"2024"}]'
EDGES = "[{source:0,target:1,weight:.5},{source:1,target:2,weight:.4}]"


def test_layer_rows_keep_evidence_and_published_weight():
    edges = run('N.parseLayer([[0,1,2,["A cita a B"]],[0,2,4,[]]],3)')
    assert edges[0] == {"source": 0, "target": 1, "weight": 0.5, "value": 2, "shared_keywords": ["A cita a B"]}
    assert edges[1]["weight"] == 1


def test_invalid_layer_rows_are_discarded():
    assert run('N.parseLayer([[1,0,1,[]],[0,9,1,[]],[0,1,0,[]],["0",1,1,[]],null,[0,1,.6]],3).length') == 1
    assert run("N.parseLayer({error:1},3)") == []


def test_filters_never_hide_documents_without_counting_them():
    view = run(f"N.filterView({NODES},{EDGES},{{isolated:false}})")
    assert [n["id"] for n in view["nodes"]] == ["a", "b", "c"]
    assert view["hidden"] == {"total": 2, "isolated": 2, "noTopic": 0, "period": 0, "level": 0, "country": 0}
    # Un documento puede cumplir dos condiciones: el total no lo cuenta dos veces.
    view = run(f"N.filterView({NODES},{EDGES},{{isolated:false,noTopic:false}})")
    assert view["hidden"] == {"total": 3, "isolated": 2, "noTopic": 2, "period": 0, "level": 0, "country": 0}
    assert view["totals"] == {"isolated": 2, "noTopic": 2}


def test_filtered_edges_point_to_the_right_documents():
    view = run(f"N.filterView({NODES},{EDGES},{{from:'2021',to:'2024'}})")
    assert view["hidden"]["period"] == 2  # 2020 y el registro sin año
    assert [n["id"] for n in view["nodes"]] == ["b", "c", "e"]
    assert view["linked"] == 2
    pairs = [(view["nodes"][e["source"]]["id"], view["nodes"][e["target"]]["id"]) for e in view["edges"]]
    assert pairs == [("b", "c")]
    assert view["nodes"][0]["degree"] == 2  # conserva el total de la capa, aunque uno esté oculto


def test_level_filter_counts_what_it_hides():
    nodes = '[{id:"a",nivel:"Secundaria"},{id:"b",nivel:"General"},{id:"c",nivel:"Multinivel"}]'
    view = run(f"N.filterView({nodes},[],{{level:'Secundaria'}})")
    assert [n["id"] for n in view["nodes"]] == ["a"]
    assert view["hidden"]["level"] == view["hidden"]["total"] == 2


def test_country_filter_matches_every_country_studied():
    nodes = '[{id:"a",paises:["Chile","Perú"]},{id:"b",paises:[]},{id:"c",paises:["Chile"]}]'
    ids = lambda c: [n["id"] for n in run(f"N.filterView({nodes},[],{{country:'{c}'}})")["nodes"]]
    assert ids("Chile") == ["a", "c"] and ids("Perú") == ["a"] and ids("General") == ["b"]


def test_labels_wrap_between_words():
    assert run('N.wrapLabel("T1 · uno · dos",40,2)') == ["T1\u00a0· uno\u00a0· dos"]
    lines = run('N.wrapLabel("T3 · leadership educational · educational leadership · otra",24,2)')
    assert len(lines) == 2 and lines[-1].endswith("…")
    assert not any(line.startswith("·") for line in lines)


def test_layers_differ_in_stroke_and_not_only_in_color():
    styles = run('["keywords","content","citation","otra"].map(N.layerStyle)')
    assert len({json.dumps(s["dash"]) for s in styles}) == len({s["color"] for s in styles}) == 4
