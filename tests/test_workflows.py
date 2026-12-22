"""Ejecuta bloques reales de los workflows contra un origin local."""
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout


def step(workflow, name):
    job = next(iter(yaml.safe_load((WORKFLOWS / workflow).read_text(encoding="utf-8"))["jobs"].values()))
    return next(s["run"] for s in job["steps"] if s.get("name") == name)


@pytest.mark.parametrize("name, changed", [
    ("Commit updated data files", "data/master_records.csv"),
    ("Commit PDF upload report", "data/pdf_upload_report.json"),
])
def test_search_results_are_saved_when_main_advances_meanwhile(tmp_path, monkeypatch, name, changed):
    script = step("1-buscar.yml", name)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "commit.gpgsign")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "false")
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "origin.git")
    git(tmp_path, "clone", "-q", "origin.git", "job")
    job = tmp_path / "job"
    git(job, "checkout", "-q", "-B", "main")
    git(job, "config", "user.name", "t")
    git(job, "config", "user.email", "t@t")
    tracked = [w for w in step("1-buscar.yml", "Commit updated data files").replace("\\", " ").split()
               if w.startswith("data/")] + ["docs/index.html"]
    for file in tracked:
        (job / file).parent.mkdir(exist_ok=True)
        (job / file).write_text("v1\n")
    git(job, "add", ".")
    git(job, "commit", "-qm", "base")
    git(job, "push", "-q", "origin", "main")
    # Otro workflow publica mientras la búsqueda trabaja.
    git(tmp_path, "clone", "-q", "origin.git", "otro")
    (tmp_path / "otro/docs/index.html").write_text("v2\n")
    git(tmp_path / "otro", "commit", "-qam", "publicar")
    git(tmp_path / "otro", "push", "-q", "origin", "main")

    (job / changed).write_text("nuevo\n")
    result = subprocess.run(["bash", "-e", "-c", script], cwd=job, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    origin = tmp_path / "origin.git"
    assert git(origin, "show", f"main:{changed}") == "nuevo\n"
    assert git(origin, "show", "main:docs/index.html") == "v2\n"
