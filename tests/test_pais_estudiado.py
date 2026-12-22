import pytest

from pais_estudiado import detectar, iberoamericanos, nombres, tabla


@pytest.mark.parametrize("titulo, paises", [
    ("Dirección escolar en la Argentina", ["Argentina"]),
    ("Directores de escuelas chilenas y peruanas", ["Chile", "Perú"]),
    ("Gestão escolar em Minas Gerais", ["Brasil"]),
    ("Gestão escolar no Pará", ["Brasil"]),
    ("Gestão democrática em Salvador, Bahia", ["Brasil"]),
    ("Liderazgo directivo en una UGEL de Arequipa", ["Perú"]),
    ("School principals in New South Wales", ["Australia"]),
    ("Principals in New Mexico", ["Estados Unidos"]),
    ("US principals and accountability", ["Estados Unidos"]),
    ("Teachers in Punjab, India", ["India"]),
    ("South African school management", ["Sudáfrica"]),
    ("Gestión escolar en Santiago de Cali", ["Colombia"]),
    ("Gestión escolar en Santiago del Estero", ["Argentina"]),
])
def test_country_studied(titulo, paises):
    assert nombres(detectar(titulo)[0]) == paises


@pytest.mark.parametrize("titulo", [
    "Liderazgo escolar", "Teaching Spanish language to principals", "Tell us about school leadership",
    "Gestión para la mejora escolar", "Michael Jordan and school leadership", "La paz en la escuela", "Una escuela con otras misiones",
])
def test_words_that_are_not_places(titulo):
    assert detectar(titulo)[0] == []


def test_evidence_order():
    assert detectar("Directores en Chile", "Se cita un modelo de Finlandia.") == (["CL"], "título")
    assert set(detectar("Estudio comparado de Chile y otros", "Escuelas de Chile y España.")[0]) == {"CL", "ES"}
    assert detectar("Directores", "Escuelas de Ecuador.") == (["EC"], "resumen")
    assert detectar("Directores", "", "liderazgo; Uruguay") == (["UY"], "palabras clave")


def test_ambiguous_places_only_count_alone():
    assert detectar("Escuelas de Córdoba", "Estudio realizado en Colombia.") == (["CO"], "resumen")
    assert detectar("Escuelas de Córdoba")[0] == ["AR"]


def test_full_text_needs_a_clear_majority_and_skips_affiliations():
    portada = "Universidad de Chile. " * 60
    assert detectar("Directores", "", "", portada + " escuela " * 50)[0] == []
    assert detectar("Directores", "", "", portada + " las escuelas de Paraguay " * 20) == (["PY"], "texto completo")
    assert detectar("Directores", "", "", portada + " Paraguay y Chile " * 20)[0] == []


def test_region_is_reported_but_is_not_a_country():
    paises, segun = detectar("Liderazgo escolar en América Latina")
    assert paises == [] and "América Latina" in segun


def test_table_covers_iberoamerica():
    assert {"Argentina", "Bolivia", "Brasil", "Chile", "Colombia", "Costa Rica", "Cuba", "Ecuador", "El Salvador", "España", "Guatemala", "Honduras",
            "México", "Nicaragua", "Panamá", "Paraguay", "Perú", "Portugal", "Puerto Rico", "República Dominicana", "Uruguay", "Venezuela"} <= set(iberoamericanos())
    assert len(tabla()["paises"]) > 190


@pytest.mark.parametrize("titulo, paises", [
    ("Escuelas de Villa María del Triunfo", ["Perú"]), ("Escuelas de Villa María", ["Argentina"]),
    ("Escuelas de San Martín de Porres", ["Perú"]), ("Escuelas del Partido de San Martín", ["Argentina"]),
    ("Escuelas de Cereté, Córdoba", ["Colombia"]), ("Entrevista a Germán Pereira", []),
])
def test_places_that_share_a_name(titulo, paises):
    assert nombres(detectar(titulo)[0]) == paises
