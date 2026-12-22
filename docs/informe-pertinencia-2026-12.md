# Revisión del filtro de pertinencia · diciembre de 2026

> Las marcas de esta muestra las hizo una IA (Claude) leyendo título y resumen. Es una estimación: **no reemplaza la validación humana** ni se guarda como tal. El acuerdo con las marcas del investigador fue bajo (kappa 0,31), así que las cifras valen como orden de magnitud.

## Resultado

- Casi todo lo pertinente que se reunió está dentro del corpus (exhaustividad 0,99). El problema es lo que sobra: cerca de 2 de cada 10 incluidos no tratan sobre dirección escolar.
- Se aplicaron dos reglas nuevas. Salen 277 de los 9.621 trabajos y no entra ninguno. **El corpus no se reescribió**: el cambio se verá en la próxima corrida del filtro.
- Falta que el investigador marque los 100 casos de `data/validacion/muestra_2026-12.xlsx`.

## Muestra y método

302 casos nuevos, sin repetir los 200 de octubre, sorteados con semilla 20261221 por fuente, decisión del filtro e idioma. La decisión quedó en un archivo aparte hasta cerrar las marcas. Se leyeron los primeros 1.200 caracteres de cada resumen. Hubo 18 dudosos en la muestra nueva, que no entran en el cálculo.

Se mezclaron otros 58 casos de octubre, sin identificarlos, para medir el acuerdo. Se tomaron solo de los 143 marcados por el investigador; los 57 premarcados por título quedaron fuera.

## Precisión y exhaustividad (filtro anterior al cambio)

Ponderadas por estrato, con intervalo del 95 %.

| Fuente | Precisión | Exhaustividad |
|---|---|---|
| Total | 0,79 (0,72–0,85) | 0,99 (0,97–0,99) |
| OpenAlex | 0,80 (0,73–0,86) | 0,99 (0,98–1,00) |
| CONICET | 0,16 (0,07–0,31) | sin estimar: 0 perdidos en 32 leídos, pero el intervalo va de 0,13 a 0,96 |

Los intervalos usan la distribución beta de Jeffreys en cada estrato. Contando los dudosos como «no», la precisión total baja a 0,74; como «si», sube a 0,80.

En OpenAlex, por idioma: inglés 0,84 (0,72–0,92), español 0,72 (0,59–0,82), portugués 0,90 (0,76–0,97). La exhaustividad se refiere a lo ya reunido por las búsquedas, no a toda la literatura.

## Qué entra por error

Casos «no» entre los 191 incluidos leídos. La estimación proyecta al corpus y es gruesa para los tipos con pocos casos.

| Tipo | OpenAlex | CONICET | Estimado en el corpus |
|---|---|---|---|
| Educación superior | 9 | 1 | 640 |
| Enseñanza, aula o formación docente | 9 | 1 | 520 |
| Directivos solo como entrevistados | 2 | 9 | 190 |
| Otro tema escolar | 2 | 4 | 160 |
| Ajeno a la escuela | 2 | 7 | 150 |
| Guía de biblioteca | 1 | 0 | 80 |
| Gestión genérica | 1 | 0 | 60 |
| Liderazgo docente | 1 | 0 | 60 |
| Política educativa general | 0 | 5 | 20 |
| Historia de la educación | 0 | 4 | 20 |

Entre los incluidos no apareció ningún aviso de revista ni reseña marcados «no»; hubo un editorial dudoso. La fila de guías se apoya en un solo caso y está muy inflada: al buscarlas por título y tipo en todo el corpus, quedaba solo esa.

## Acuerdo con el investigador

En 55 casos sin dudosos el acuerdo fue 84 % y **kappa 0,31** (intervalo de −0,08 a 0,64). Los 3 restantes fueron dudosos para la IA. El kappa sufre porque hay solo 7 «si» humanos y porque se quitaron los títulos obvios, pero el desacuerdo es real:

- 5 casos que la IA aceptó y el investigador no: rendición de cuentas en la gestión escolar, formación para la democracia escolar, cultura organizacional, liderazgo emprendedor y supervisión educativa.
- 4 al revés: una guía de biblioteca, condiciones institucionales del trabajo, educación física escolar y gobierno provincial de la secundaria.

En títulos no explícitos, la IA es más permisiva. Si se corrige con esa proporción, la precisión total queda cerca de 0,75 en lugar de 0,79. Es una cuenta con 8 casos.

## Cambios propuestos en `relevance_filter.py` 

Por decisión del investigador (22/12/2026) rige la regla 1 y la 2 está apagada (`EXCLUIR_MENCION_DE_PASO`). Las cifras de esta sección suponen las dos activas.

1. **Educación superior como foco.** Se rechaza si el título la nombra, o si el resumen la menciona tres veces o más, y no aparece ningún nivel ni cargo escolar. Quedan adentro, por ejemplo, los posgrados que forman directores de escuela. Salen 175.
2. **Repositorios (CONICET).** Si el título no nombra dirección ni gestión, el resumen debe mencionarlas al menos tres veces. Uno o dos «directivos» suelen ser los entrevistados. Salen 102.

| Medición | Precisión antes → después | Exhaustividad antes → después |
|---|---|---|
| Mitad A (ajuste) | 0,84 → 0,89 | 0,99 → 0,99 |
| Mitad B (medición) | 0,74 → 0,77 (mejora de 0,004 a 0,072) | 1,00 → 1,00 |
| Marcas humanas, OpenAlex | 0,88 → 0,90 | 0,91 → 0,91 |
| Marcas humanas, CONICET | 0,46 → 1,00 | 0,86 → 0,86 |

En la muestra nueva CONICET pasa solo de 0,16 a 0,33, así que el 1,00 no se puede generalizar. Como salen 277 trabajos, la mejora real sobre el corpus es de unos **2 puntos** (de 0,79 a 0,81).

Al revisar los títulos y el comienzo de los resúmenes que salen, unos pocos parecen pertinentes, por ejemplo «De pastores a managers: prácticas de inclusión gerenciada en escuelas secundarias». Aun si fueran 10, la exhaustividad bajaría 0,1 puntos. Se recuperan con `config/relevance_overrides.csv`. La lista completa está en `data/validacion/cambios_filtro_2026-12.csv`.

### Quince que salen (al azar)

1. Instructional leadership in higher education: The case of Israel *(educación superior)*
2. Empatía tecnológica *(educación superior)*
3. Instructional Leadership and Role of Module Leaders *(educación superior)*
4. EL LIDERAZGO DIRECTIVO EN LAS INSTITUCIONES DE EDUCACIÓN SUPERIOR EN COLOMBIA *(educación superior)*
5. Integrando modelos de liderazgo por roles y dioses del management: estudio empírico de liderazgo directivo en una institución peruana *(educación superior)*
6. Género y liderazgo en la educación superior Argentina *(educación superior)*
7. Educational Leadership in Algeria *(educación superior)*
8. Liderazgo pedagógico de la dirección y engagement laboral docente en institutos de educación superior públicos *(educación superior)*
9. Educação física e eugênica”: Cultura física, educación del carácter y discursos sobre el mejoramiento de la raza en la Revista do Ensino (Minas Gerais, Brasil, 1925-1940) *(repositorio, mención de paso)*
10. Articulaciones locales en la implementación del programa Red Comunitaria de Apoyo Escolar: sentidos y representaciones de los actores según sus posiciones en el territori *(repositorio, mención de paso)*
11. Sociología, círculos católicos y dictadura: Conflicto en el Departamento de Sociología de la UCA durante la "Revolución Argentina" *(repositorio, mención de paso)*
12. Transformaciones en las relaciones de enseñanza y aprendizaje en el camino a la integralidad de la educación sexual. Una mirada desde la Ciudad de Buenos Aires *(repositorio, mención de paso)*
13. Del mandato de la inclusión educativa a las prácticas docentes en las escuelas *(repositorio, mención de paso)*
14. El ciclo de las políticas como enfoque teórico y metodológico para el estudio de programas de terminalidad educativa en Argentina: Recepción y puesta en acto del Plan Fin *(repositorio, mención de paso)*
15. Participacion política en las escuelas secundarias catamarqueñas *(repositorio, mención de paso)*

### Entran: ninguno

No hay ejemplos porque las reglas solo excluyen. Lo que sigue afuera y la IA consideró pertinente son 7 de los 79 rechazados de OpenAlex leídos, unos 70 en total:

- Systems-Focused Equity Leadership Learning: Shifting Practice Through Practice
- Validación de un cuestionario de liderazgo intermedio para profesores responsables de un departamento didáctico
- Educación y gestión en tiempos de pospandemia
- De la sucursal al ágora. (Re)politizar la escuela frente al neoliberalismo
- Interaction between Leadership, Interpersonal Relationships and Organisational Climate (región aymara, Perú)
- Strategi Kepala TK dalam Meningkatkan Mutu Pendidikan pada Masa Pandemi Covid 19
- Liderazgo Transformacional: Estrategia para mejorar la práctica docente en el aula

## Propuestas no aplicadas

- **«Gestión educativa» en el título de trabajos de aula.** La regla probada sacaba 88 registros, pero incluía trabajos legítimos sobre gestión.
- **«Liderazgo» en el título con contexto escolar.** Recuperaría 6 registros: demasiado pocos para una regla.

## Límites

- Los errores de las dos mitades se listaron juntos antes de escribir las reglas. La mitad B no es una prueba del todo independiente.
- Quien marcó y quien ajustó las reglas es la misma IA.
- Los rechazados pertinentes son pocos, y la exhaustividad de CONICET queda sin determinar.

## Próximo paso

Marcar la planilla de 100 casos y correr:

`python scripts/evaluate_relevance_validation.py --planilla data/validacion/muestra_2026-12.xlsx`

El resultado queda en `data/validacion/resultado_muestra_2026-12.json`, con el filtro del sorteo y con el vigente. Los 100 salen de la mitad B. Las marcas de la IA están en `data/validacion/estimacion_ia_2026-12.csv`: conviene no abrirlas antes de marcar. Las cifras se recalculan con `python scripts/relevance_ia_sample.py estimar`.
