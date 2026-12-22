"""Posiciones precalculadas de la red: el navegador debe aceptarlas solo si corresponden a lo que dibuja."""
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("scipy")
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_network_layout", ROOT / "scripts/build_network_layout.py")
net = importlib.util.module_from_spec(spec)
spec.loader.exec_module(net)


def build(folder, size=60):
    """Dos temas y un grupo sin tema; el último documento queda sin enlaces."""
    nodes = [{"id": f"dó𝒸-{i}", "topic": ["1", "2", ""][i % 3]} for i in range(size + 1)]
    rows = [[i, j, 0.5, []] for i in range(size) for j in (i + 3, i + 6) if j < size] + [[0, 1, 0.2, []]]
    (folder / "network-m.json").write_text(json.dumps(nodes), encoding="utf-8")
    (folder / "keyword-edges-balanced.json").write_text(json.dumps(rows), encoding="utf-8")
    net.main(["--data", str(folder)])
    return nodes, rows, json.loads((folder / "posiciones/m--keywords-balanced.json").read_text(encoding="utf-8"))


def read_in_browser(file, nodes, rows):
    source = (ROOT / "docs/stellar-network.js").read_text(encoding="utf-8")
    call = f"N.readLayout({json.dumps(file)},{json.dumps(nodes)},N.parseLayer({json.dumps(rows)},{len(nodes)}))"
    script = f"const window={{}};\n{source}\nconst N=window.StellarNetwork;console.log(JSON.stringify({call}));"
    done = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(done.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="requiere Node")
def test_browser_reads_positions_only_for_the_same_corpus(tmp_path):
    nodes, rows, file = build(tmp_path)
    points = read_in_browser(file, nodes, rows)
    assert points[-1] is None and all(len(p) == 2 for p in points[:-1])
    assert read_in_browser(file, nodes[1:] + nodes[:1], rows) is None  # otro orden
    assert read_in_browser(file, [{**nodes[0], "topic": "2"}, *nodes[1:]], rows) is None  # otro tema
    assert read_in_browser(file, nodes, rows[1:]) is None  # otros enlaces
    assert read_in_browser({**file, "xy": file["xy"][:-8]}, nodes, rows) is None  # archivo cortado
    assert read_in_browser(None, nodes, rows) is None


def test_layout_is_deterministic_groups_topics_and_removes_old_files(tmp_path):
    old = tmp_path / "posiciones/viejo--content.json"
    old.parent.mkdir()
    old.write_text("{}")
    first = build(tmp_path)[2]
    assert build(tmp_path)[2] == first
    assert not old.exists()
    topics = np.array([[0, 1, -1][i % 3] for i in range(60)])
    edges = np.array([[i, i + 3] for i in range(57)])
    points, topic_centres, _ = net.layout(topics, edges, np.full(len(edges), 0.5), [["a"], ["b"], []] * 20)
    assert set(topic_centres) == {0, 1}
    assert np.isfinite(points).all()
    centres = [points[topics == t].mean(axis=0) for t in (0, 1)]
    for t in (0, 1):
        own, other = (np.linalg.norm(points[topics == t] - centres[c], axis=1) for c in (t, 1 - t))
        assert (own < other).mean() > 0.95


def test_page_does_not_depend_on_a_cdn_for_d3():
    assert "cdnjs" not in (ROOT / "generate_dashboard.py").read_text(encoding="utf-8")
    assert "jsdelivr" not in (ROOT / "docs/argentina.html").read_text(encoding="utf-8")
    assert "Mike Bostock" in (ROOT / "docs/vendor/d3-LICENSE.txt").read_text(encoding="utf-8")
    assert (ROOT / "docs/vendor/d3-7.8.5.min.js").stat().st_size > 200_000
