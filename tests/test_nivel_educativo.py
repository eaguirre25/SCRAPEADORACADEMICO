import pytest

from nivel_educativo import clasificar, clasificar_registros, leer_revisiones

RELLENO = " Se analizan entrevistas a equipos directivos y observaciones durante un ciclo lectivo completo."


@pytest.mark.parametrize("titulo, nivel", [
    ("Liderazgo directivo en escuelas secundarias", "Secundaria"),
    ("Instructional leadership of high school principals", "Secundaria"),
    ("Gestão escolar no ensino médio", "Secundaria"),
    ("Directores de nivel primario", "Primaria"),
    ("Principals in public elementary schools", "Primaria"),
    ("Gestão nos anos iniciais do ensino fundamental", "Primaria"),
    ("Gestão nos anos finais do ensino fundamental", "Secundaria"),
    ("Dirección en jardines de infantes", "Inicial"),
    ("Liderazgo directivo en educación superior", "Superior"),
    ("Primary and secondary school principals", "Multinivel"),
    ("Gestión en educación primaria y secundaria", "Multinivel"),
    ("Gestão escolar no ensino fundamental", "Multinivel"),
    ("Diretores do ensino básico e secundário", "Multinivel"),
    ("Gestión en educación básica y media", "Multinivel"),
    ("Gestión escolar y liderazgo", "General"),
    ("Gestión en la educación básica", "General"),
    ("K-12 school leadership", "General"),
])
def test_level_named_in_title(titulo, nivel):
    assert clasificar(titulo)[0] == nivel


@pytest.mark.parametrize("frase", [
    "Primary factors affecting school principals.", "We used secondary data from schools.",
    "Análisis de fuentes primarias y secundarias sobre la escuela.", "El 65 % quedó en nivel medio de desempeño.",
    "Atención primaria de la salud y escuela.", "La formación inicial de directivos.",
])
def test_same_words_with_another_meaning_are_ignored(frase):
    assert clasificar("Gestión escolar", frase + RELLENO)[0] == "General"


@pytest.mark.parametrize("paises, texto, nivel", [
    (["AR"], "Gestión en la EGB", "Multinivel"), (["AR"], "Directores del ciclo orientado", "Secundaria"),
    (["BO"], "Secundaria Comunitaria Productiva", "Secundaria"), (["BO"], "Primaria Comunitaria Vocacional", "Primaria"),
    (["BR"], "Gestão na educação básica", "General"), (["BR"], "Turmas do 1º ao 5º ano", "Primaria"),
    (["CL"], "Directoras de enseñanza básica", "Primaria"), (["CL"], "Educación básica y media", "Multinivel"),
    (["CO"], "Educación básica", "Multinivel"), (["CO"], "Básica primaria", "Primaria"), (["CO"], "Educación básica secundaria", "Secundaria"),
    (["CR"], "Educación General Básica", "Multinivel"), (["CR"], "III ciclo de la Educación General Básica", "Secundaria"),
    (["CU"], "Secundaria básica", "Secundaria"), (["CU"], "Directores de preuniversitarios", "Secundaria"),
    (["DO"], "Centros del nivel básico", "Primaria"),
    (["EC"], "Educación General Básica", "Multinivel"), (["EC"], "Educación Básica Superior", "Secundaria"), (["EC"], "Educación básica elemental", "Primaria"),
    (["ES"], "Directores de IES", "Secundaria"), (["ES"], "Liderazgo en un CEIP", "Multinivel"), (["ES"], "Tutoría en la ESO", "Secundaria"),
    (["GT"], "Ciclo básico", "Secundaria"), (["GT"], "Educación básica", "Secundaria"),
    (["HN"], "Tercer ciclo de educación básica", "Secundaria"), (["HN"], "Educación prebásica", "Inicial"),
    (["MX"], "Educación básica", "Multinivel"), (["MX"], "Telesecundarias rurales", "Secundaria"), (["MX"], "Educación media superior", "Secundaria"),
    (["NI"], "Educación básica", "General"), (["PA"], "Premedia", "Secundaria"), (["PA"], "Educación básica general", "Multinivel"),
    (["PE"], "Educación básica regular", "General"), (["PR"], "Escuela superior", "Secundaria"), (["PR"], "Escuela elemental", "Primaria"),
    (["PT"], "Ensino básico", "Multinivel"), (["PT"], "3.º ciclo do ensino básico", "Secundaria"), (["PT"], "1.º ciclo do ensino básico", "Primaria"),
    (["PY"], "Educación Escolar Básica", "Multinivel"), (["SV"], "Educación parvularia", "Inicial"), (["SV"], "Educación básica", "Multinivel"),
    (["UY"], "Ciclo básico", "Secundaria"), (["VE"], "Educación media general", "Secundaria"), (["VE"], "Educación básica", "General"),
    ([], "Educación básica", "General"), (["CL", "PE"], "Educación básica", "General"), (["CO", "EC"], "Educación básica", "Multinivel"),
    (["IE"], "Post-primary schools", "Secundaria"), ([], "Pre-primary schools", "Inicial"), (["FI"], "Comprehensive schools", "Multinivel"),
])
def test_same_word_is_read_with_each_country_system(paises, texto, nivel):
    assert clasificar(texto, paises=paises)[0] == nivel


def test_a_named_level_beats_an_umbrella_term():
    assert clasificar("Educación básica en México", "Encuesta a estudiantes de sexto de primaria." + RELLENO, paises=["MX"])[0] == "Primaria"


def test_title_rules_over_abstract():
    assert clasificar("Directores de secundaria", "Se compara con la educación primaria." + RELLENO) == ("Secundaria", ["Secundaria"], "título")
    assert clasificar("Liderazgo escolar", "Estudio en escuelas secundarias." + RELLENO)[::2] == ("Secundaria", "resumen")


def test_missing_information_is_told_apart_from_no_distinction():
    assert clasificar("Liderazgo escolar", RELLENO)[2] == "no distingue niveles"
    assert clasificar("Liderazgo escolar")[2].startswith("sin resumen")


def test_text_is_only_used_without_abstract_and_only_its_beginning():
    assert clasificar("Liderazgo", "", "Trabajo en escuelas secundarias.")[::2] == ("Secundaria", "comienzo del texto")
    assert clasificar("Liderazgo", "", "x " * 2000 + "escuelas secundarias")[0] == "General"


def test_human_review_wins(tmp_path):
    path = tmp_path / "r.csv"
    path.write_text("record_id,nivel,paises,nota\n7,secundaria,Perú; CL,leído\n8,,General,\n9,primaria,,\n", encoding="utf-8")
    filas = [{"record_id": c, "title": "Directores de primaria en Chile"} for c in "789"]
    filas[2]["title"] = "Directores en Chile"
    resultado = clasificar_registros(filas, revisiones=leer_revisiones(path))
    assert (resultado["7"]["nivel"], resultado["7"]["paises"]) == ("Secundaria", ["Chile", "Perú"])
    assert (resultado["8"]["nivel"], resultado["8"]["paises"]) == ("Primaria", [])
    assert (resultado["9"]["nivel"], resultado["9"]["paises"]) == ("Primaria", ["Chile"])
    for fila in ("7,media,,", "7,,Atlántida,"):
        path.write_text("record_id,nivel,paises,nota\n" + fila + "\n", encoding="utf-8")
        with pytest.raises(ValueError):
            leer_revisiones(path)
