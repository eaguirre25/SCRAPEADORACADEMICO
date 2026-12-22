# Propuesta de búsqueda: términos y fuentes a sumar

Nada de esto está activado. Los números salen de `data/master_records.csv` (9.621) y `data/rejected_records.csv` (2.570) al 19/12/2026.

## Qué aporta cada término hoy

«Exclusivos» son los registros que solo encontró ese término.

| Término | En el maestro | Exclusivos | Rechazados |
|---|---:|---:|---:|
| school management | 1.160 | 1.104 | 500 |
| educational leadership | 984 | 947 | 130 |
| gestión escolar | 893 | 656 | 214 |
| gestión educativa | 824 | 705 | 542 |
| dirección escolar | 817 | 412 | 448 |
| school principal | 670 | 599 | 238 |
| school leadership | 630 | 573 | 0 |
| equipo directivo | 622 | 509 | 6 |
| principalship | 621 | 555 | 9 |
| instructional leadership | 616 | 580 | 0 |
| gestão escolar | 611 | 533 | 0 |
| liderazgo escolar | 604 | 302 | 48 |
| liderazgo directivo | 592 | 407 | 1 |
| diretor escolar | 566 | 481 | 75 |
| director escolar | 539 | 260 | 180 |
| Los cuatro términos con «Argentina» | 1 | 1 | 1 |

Dos lecturas:

1. **Casi todos los términos se agrupan cerca de 600.** Es el tope del código (3 páginas de 200, ordenadas por relevancia), no el tamaño de la literatura. El corpus de OpenAlex es una muestra de lo más relevante y citado. No es exhaustivo, y conviene decirlo al publicar resultados.
2. **Los términos con «Argentina» no rinden.** Se buscan como frase exacta («dirección escolar Argentina») y casi nadie la escribe.

El 94 % del maestro contiene algún término actual en título, resumen o palabras clave. Por eso la búsqueda de novedades se limita a título y resumen.

## Decisión principal: recuperar lo que quedó detrás del tope

La corrida ahora trae todo lo publicado en los últimos 120 días, pero no lo anterior. Para recuperarlo, lanzar **Academic Scraper** a mano con `openalex_desde: 2020-01-01`.

- **Costo:** hasta 50 consultas por término (10.000 obras). El informe `data/scraper_run_report.json` muestra cuántas hay disponibles por término.
- **Riesgo:** el corpus puede crecer mucho y cambiar los tópicos de STM y BERTopic. Además, `rejected_records.csv` puede acercarse al límite de 100 MB por archivo de GitHub.
- **Sugerencia:** mirar primero los totales del informe y avanzar por tramos (2025, 2024…), antes de una versión nueva de los modelos y no en medio de un análisis.

## Términos a sumar

«Sin términos actuales» cuenta registros del maestro que tienen la expresión y ningún término de búsqueda en título, resumen o palabras clave: llegaron por el texto completo o por azar, señal de que hay más afuera.

| Término | En el maestro | Sin términos actuales | Rechazados con la expresión |
|---|---:|---:|---:|
| liderazgo pedagógico | 298 | 59 | 0 |
| school administrators | 420 | 32 | 3 |
| directivos escolares | 61 | 13 | 0 |
| liderazgo distribuido | 96 | 12 | 3 |
| gestão democrática | 347 | 10 | 0 |
| school governance | 285 | 10 | 0 |
| headteacher / headteachers | 38 | 3 | 1 |
| gobierno escolar | 12 | 5 | 0 |

- **Primero:** liderazgo pedagógico, directivos escolares, school administrators, headteacher y gestão democrática.
- **No sumar:** gestão educacional (17 rechazados) ni directoras a secas (trae otros sentidos).
- **Reemplazar los cuatro términos con «Argentina»** por los mismos términos con el filtro de OpenAlex `authorships.countries:AR`. Encuentra autorías argentinas, no estudios sobre Argentina; la detección territorial actual sigue haciendo falta.
- **Costo:** unas 3 consultas por término y corrida, más las novedades.
- **Riesgo:** bajo. El filtro de pertinencia sigue decidiendo.

## Fuentes a sumar

Direcciones y condiciones **sin verificar en vivo**: se redactó sin acceso a esos servicios.

| Fuente | Qué suma | Acceso | Costo | Riesgo |
|---|---|---|---|---|
| **ERIC** (IES, EE. UU.) | Educación, con descriptores asignados por catalogadores | API pública | Bajo: un extractor nuevo | Muy anglófona; mucho solapamiento |
| **DOAJ** | Revistas abiertas, con palabras clave que suelen ser de autor | API y OAI-PMH | Bajo | Solapa con OpenAlex; sirve sobre todo para las palabras clave |
| **SciELO** | Revistas iberoamericanas, con palabras clave de autor en varios idiomas | OAI-PMH por colección | Medio: cosecha y filtro local | Una colección por país; las traducciones pueden duplicar |
| **LA Referencia** | Tesis y artículos de repositorios, incluida Argentina | OAI-PMH o portal | Medio a alto por volumen | Metadatos desparejos; duplica CONICET, SEDICI y RIAA |
| **Redalyc** | Revistas iberoamericanas | OAI-PMH | Medio | Confirmar que el servicio siga abierto y sus condiciones |

Orden sugerido: DOAJ, SciELO, ERIC, LA Referencia, Redalyc. DOAJ y SciELO van primero porque aportarían las palabras clave de autor que hoy faltan en las redes.

Antes de sumar fuentes conviene revisar **SEDICI y RIAA**: están en el código, pero ningún registro del maestro ni de los rechazados las tiene como fuente. El informe de la próxima corrida dirá si fallan o responden vacías.
