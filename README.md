# SCRAPEADORACADEMICO

Reúne la literatura académica sobre **dirección, gestión y liderazgo escolar** y la muestra como una red navegable.

**Página:** https://eaguirre25.github.io/SCRAPEADORACADEMICO/

## Qué hace

Una sola automatización, **Actualizar todo**, corre cada tres días en GitHub Actions. No necesita ninguna computadora encendida.

| Paso | Qué hace | Qué deja |
|---|---|---|
| 1 · Buscar | Consulta OpenAlex, CONICET, SEDICI y RIAA; descarta lo no pertinente; une duplicados; descarga los PDF de acceso abierto a Drive | `data/master_records.csv`, `data/publicaciones.xlsx` |
| 2 · Textos | Extrae el texto de los PDF | `data/corpus.csv.gz` |
| 3 · Temas | Actualiza las STM y rearma los temas de BERTopic cuando entran artículos nuevos. Los parámetros quedan fijos: los cambios reflejan la literatura y no el azar del cálculo. Un tema que se mantiene conserva número, color y título; `evolucion_temas.csv` guarda los que nacen, se dividen o se unen | `output/topic_models/` |
| 4 · Argentina | Analiza aparte los estudios situados en Argentina | `output/argentina/` |
| 5 · Publicar | Calcula las conexiones y genera el sitio | `docs/` |

Si fallan los pasos 2, 3 o 4, el 5 publica igual con los últimos resultados válidos. Si falla el 1, la página queda como estaba.

## Qué muestra la página

- **La red.** Cada punto es un artículo. Una línea une dos artículos que:
  - comparten **palabras clave** (vista inicial);
  - tienen **contenido** parecido, según título y resumen;
  - comparten **citas** (aparece cuando haya referencias descargadas).
- **Los colores.** Indican el tema que un modelo estadístico asignó a cada artículo. Los grises no tienen tema.
- **La tabla de artículos**, con buscador y cita APA.
- **La matriz de textos.** Distingue fichas curadas de extracciones automáticas.
- **Páginas aparte:** biblioteca y fichado, Argentina y asistente de consulta.

### Cómo leerla

- **Tamaño de un punto:** cuántas conexiones tiene el artículo.
- **Espacio de un tema:** cuántos artículos conectados reúne.
- **Distancia entre temas:** cuánto se diferencian sus palabras clave. Es una aproximación; «Cómo se construye esta red» informa su exactitud.
- **Lugar dentro de un tema:** cerca de los artículos con los que se conecta.
- **Nivel educativo:** filtro arriba de la red y en las tablas. Es el nivel que estudia el trabajo: Inicial, Primaria, Secundaria o Superior; **Multinivel** si combina dos o más; **General** si no distingue. Lo decide el título y, si no lo nombra, el resumen.
- **País estudiado:** otro filtro. Es donde se sitúa la investigación, no el país de los autores. Un trabajo sobre varios países aparece en todos; si no nombra ninguno, es **General**.
- Los temas son exploratorios y todavía no tienen validación humana.
- Los artículos sin líneas arrancan ocultos, con aviso y botón para mostrarlos. No son irrelevantes: no comparten suficientes datos con otros.

## Cómo usar la automatización

En **Actions → Actualizar todo → Run workflow** se puede ejecutar en el momento. Opciones:

- **reajustar_bertopic:** vuelve a elegir los parámetros de los temas. Puede cambiar todos los grupos; no hace falta para la actualización normal.
- **upload_after_date:** reintenta los PDF de artículos incorporados desde esa fecha.
- **openalex_desde:** vuelve a buscar desde esa fecha. Puede agrandar mucho el corpus.

Al terminar, la corrida muestra una tabla con el resultado de cada paso. Los pasos 1 a 5 también se pueden correr por separado.

**Secretos necesarios:** `DRIVE_FOLDER_ID`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN`, `GMAIL_USER`, `GMAIL_APP_PASSWORD`, `RECIPIENT_EMAIL`. **Opcionales:** `UNPAYWALL_EMAIL` (un correo tuyo), `CORE_API_KEY` (clave gratuita de core.ac.uk) y `SEMANTIC_SCHOLAR_API_KEY` suman fuentes de PDF abiertos; `OPENALEX_API_KEY` amplía el cupo de consultas.

### Cómo se consigue cada PDF

Para cada artículo se prueba, en este orden y hasta lograrlo:

1. el enlace del registro y la vía directa de su plataforma (OJS, DSpace, Zenodo, Figshare, SciELO, Dialnet, OSF, PMC, HAL);
2. las copias abiertas que informan OpenAlex y Unpaywall;
3. la página del artículo;
4. Semantic Scholar, CORE, Crossref (con licencia abierta) y ERIC;
5. otra versión abierta con el mismo título y autor.

Se atienden ocho sitios a la vez, de a un artículo por sitio. Se respetan `robots.txt` y los bloqueos, y no se usan sitios piratas. Un error pasajero se reintenta en la corrida siguiente; los demás, a la semana, después al mes y, tras cuatro intentos, cada cuatro meses. El resumen de la corrida en Actions muestra cuántos PDF entraron, de dónde salieron y por qué faltan los demás.

## Validar los temas

Todos los grupos tienen un título provisorio. Para validarlo o corregirlo, editá `human_label` en `config/topic_labels.csv` y poné `validated` en `label_status`. Guía: [docs/guia-validacion-temas.md](docs/guia-validacion-temas.md).

## Corregir el nivel educativo o el país

La clasificación es automática y se recalcula en cada publicación, también para los artículos nuevos. Para corregir un artículo, agregá una fila en `config/revisiones_nivel_y_pais.csv` con su `record_id` y lo que quieras fijar: `nivel`, `paises` (separados por `;`, o `General`) o ambos. Esa corrección manda siempre.

- **País** (`pais_estudiado.py`). Reconoce nombres, gentilicios, provincias, ciudades y siglas de `config/paises.csv`. Si falta un lugar, agregalo ahí.
- **Nivel** (`nivel_educativo.py`). Los términos se leen según el país. «Educación básica» es Primaria en Chile y República Dominicana, y Secundaria en Guatemala. En Colombia, Costa Rica, Ecuador, El Salvador, Honduras, México, Panamá, Paraguay y Portugal reúne algunos niveles: Multinivel. En Brasil, Perú, Venezuela y Nicaragua cubre toda la escolaridad, y sin país es ambigua: General. Si el trabajo nombra además un nivel concreto, manda ese.

## Dónde mirar si algo falla

| Pregunta | Archivo |
|---|---|
| ¿Respondió cada fuente? | `data/scraper_run_report.json` |
| ¿Por qué no se bajó un PDF? | `data/pdf_upload_report.json` y `data/pdf_retry_queue.csv` |
| ¿Cuántos artículos se descartaron? | `data/relevance_filter_report.json` |
| ¿El sitio coincide con los datos? | `data/dashboard_healthcheck.json` |

Más información: [detalle técnico](docs/DETALLE_TECNICO.md) y [modelado de temas](docs/TOPIC_MODELING.md).
