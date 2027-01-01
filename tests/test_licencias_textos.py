import csv
import gzip
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import licencias_textos as lic

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("texto, categoria, licencia", [
    ("This is an open access article under the CC BY-SA license.", "cc", "CC-BY-SA"),
    ("Creative Commons Attribution 4.0 International License", "cc", "CC-BY"),
    ("Esta obra está bajo una Licencia Creative Commons Atribución-NoComercial-SinDerivar 4.0", "cc", "CC-BY-NC-ND"),
    ("Licencia Creative Commons Reconocimiento- NoComercial-CompartirIgual 4.0 Internacional", "cc", "CC-BY-NC-SA"),
    ("https://creativecommons.org/licenses/by-nc/4.0/ under a CC BY license", "cc", "CC-BY-NC"),
    ("disponibles bajo Licencia Creative Commons . Cómo citar", "cc", "CC sin especificar"),
    ("© 2020 Editorial. All rights reserved. Open access journal", "reservados", ""),
    ("© Copyright 2021: Servicio de Publicaciones", "aviso", ""),
    ("Artículo de acceso abierto sobre la atribución de liderazgo", "sin_senal", ""),
    ("El educador comunitario (cc by) y las licencias docentes", "cc", "CC-BY"),
    ("", "sin_senal", ""),
])
def test_detecta_la_licencia_declarada(texto, categoria, licencia):
    assert lic.detectar(texto) == {"categoria": categoria, "licencia": licencia}


def test_editorial_comercial_por_prefijo_doi():
    assert lic.detectar("Un artículo", "10.1080/123")["categoria"] == "comercial"
    assert lic.detectar("licensed under a Creative Commons Attribution 4.0", "10.1007/1")["licencia"] == "CC-BY"


def test_permiso_segun_modo_y_licencia_del_registro():
    estricto = {**lic.PREDETERMINADO, "modo": "segun_licencia"}
    assert lic.permite_completo("sin datos", "10.1/a", "", lic.PREDETERMINADO)
    assert not lic.permite_completo("sin datos", "10.1/a", "", estricto)
    assert lic.permite_completo("sin datos", "10.1/a", "cc-by", estricto)
    assert not lic.permite_completo("sin datos", "10.1/a", "cc-by-nc-nd", estricto)
    assert not lic.permite_completo("sin datos", "10.1/a", "publisher-specific-oa", estricto)
    # Lo que dice el texto prevalece sobre el registro.
    assert not lic.permite_completo("All rights reserved", "10.1/a", "cc-by", estricto)
    assert not lic.permite_completo("under a CC BY-NC-ND license", "10.1/a", "cc-by", estricto)


def test_sin_configuracion_rige_el_comportamiento_de_siempre(tmp_path):
    assert lic.leer_config(tmp_path / "no_existe.json") == lic.PREDETERMINADO
    assert lic.PREDETERMINADO["modo"] == "completo"
    assert set(lic.leer_config(ROOT / lic.CONFIG)) == set(lic.PREDETERMINADO)


def test_modo_desconocido_se_detiene(tmp_path):
    ruta = tmp_path / "c.json"
    ruta.write_text('{"modo": "completa"}', encoding="utf-8")
    with pytest.raises(SystemExit):
        lic.leer_config(ruta)


LIBRE = "Licencia Creative Commons Atribución 4.0. " + "palabra " * 400 + "FINAL"
CERRADO = "Todos los derechos reservados. " + "palabra " * 400 + "FINAL"


@pytest.mark.parametrize("modo, cerrado_completo", [(None, True), ("completo", True), ("segun_licencia", False)])
def test_los_generadores_respetan_la_configuracion(tmp_path, modo, cerrado_completo):
    (tmp_path / "data").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "config").mkdir()
    if modo:
        (tmp_path / lic.CONFIG).write_text(json.dumps({"modo": modo}), encoding="utf-8")
    dois = {"10.1/libre": LIBRE, "10.1/cerrado": CERRADO}
    with gzip.open(tmp_path / "data/corpus.csv.gz", "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["filename", "doi", "texto", "paginas", "status"])
        w.writerows([doi + ".pdf", doi, texto, 3, "ok"] for doi, texto in dois.items())
    with (tmp_path / "data/master_records.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["record_id", "doi", "title"])
        w.writerows([doi, doi, "T"] for doi in dois)
    (tmp_path / "docs/library_articles.json").write_text(json.dumps([{"doi": d} for d in dois]), encoding="utf-8")
    for script in ("generate_corpus_text_files.py", "build_fulltext_knowledge_base.py"):
        subprocess.run([sys.executable, str(ROOT / script)], cwd=tmp_path, check=True, capture_output=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    biblioteca = {a["doi"]: a for a in json.loads((tmp_path / "docs/library_articles.json").read_text(encoding="utf-8"))}
    kb = {a["doi"]: a for a in json.loads((tmp_path / "docs/fulltext_knowledge_base.json").read_text(encoding="utf-8"))}
    for doi, completo in (("10.1/libre", True), ("10.1/cerrado", cerrado_completo)):
        publicado = gzip.decompress((tmp_path / "docs" / biblioteca[doi]["text_file"]).read_bytes()).decode("utf-8")
        assert (publicado == dois[doi]) is completo
        assert ("FINAL" in publicado) is completo and ("FINAL" in "".join(kb[doi]["paragraphs"])) is completo
        assert ("text_partial" in biblioteca[doi]) is not completo and kb[doi]["has_fulltext"] is completo
        assert completo or publicado.endswith(f"https://doi.org/{doi}]")


def test_se_publican_los_textos_sin_doi(tmp_path):
    ident = "https://openalex.org/W123"
    (tmp_path / "data").mkdir()
    (tmp_path / "docs/textos").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config/keyword_thesaurus.csv").write_bytes((ROOT / "config/keyword_thesaurus.csv").read_bytes())
    (tmp_path / "docs/textos/viejo.txt").write_text("versión anterior sin comprimir", encoding="utf-8")
    with gzip.open(tmp_path / "data/corpus.csv.gz", "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["filename", "doi", "texto", "paginas", "status"])
        w.writerow(["a.pdf", ident, LIBRE, 7, "ok"])
        w.writerow(["b.pdf", "https://openalex.org/W999", LIBRE, 7, "ok"])
    with (tmp_path / "data/master_records.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["record_id", "doi", "title"])
        w.writerow([ident, "", "T"])
    for script in ("generate_research_library.py", "generate_corpus_text_files.py"):
        subprocess.run([sys.executable, str(ROOT / script)], cwd=tmp_path, check=True, capture_output=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    [articulo] = json.loads((tmp_path / "docs/library_articles.json").read_text(encoding="utf-8"))
    assert (articulo["text_status"], articulo["pages"], articulo["doi"]) == ("ok", "7", "")
    [archivo] = (tmp_path / "docs/textos").iterdir()  # ni el de otro registro ni el viejo
    assert articulo["text_file"] == f"textos/{archivo.name}"
    assert gzip.decompress(archivo.read_bytes()).decode("utf-8") == LIBRE
