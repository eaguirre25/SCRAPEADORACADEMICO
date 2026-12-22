# Cómo validar los nombres de los temas en una hora

Los títulos de `config/topic_labels.csv` son propuestas hechas con asistencia de IA. Se basan en los términos, unos 20 títulos por tema y el comienzo de algunos resúmenes. Ninguno está validado.

Los temas se rearman cuando entran artículos nuevos. Si un tema se mantiene, conserva el título y tu validación; si nace uno nuevo, aparece con un título provisorio armado con sus términos.

## Qué leer

Los archivos están en `output/topic_models/bertopic/metadata_multilingual/preferred_solution/`. Filtrá por `topic_id`. Leé títulos y abrí el resumen solo si el título no alcanza.

| Confianza | Temas | Documentos por tema |
|---|---|---|
| Baja: empezá por acá | T13, T15, T16, T20, T31, T34 | 5 de `central_documents.csv` y 10 de `random_documents.csv` |
| Media | T0, T6, T7, T8, T11, T17, T22, T24, T25, T27, T29, T30 | 3 centrales y 5 al azar |
| Alta | T1, T2, T3, T4, T5, T9, T10, T12, T14, T18, T19, T21, T23, T26, T28, T32, T33 | 5 al azar |

Los números corresponden a la versión del 11 de diciembre de 2026; la confianza de cada tema figura en la tabla.

Los documentos al azar pesan más que los centrales, porque los centrales siempre favorecen al nombre.

## Con qué criterio

Preguntá por cada documento: ¿alguien del campo lo buscaría bajo este nombre?

- **Entran 4 de cada 5 o más:** el nombre sirve.
- **Entran 2 o 3 de cada 5:** corregilo o hacelo más amplio, y volvé a probar.
- **Entran menos:** es un tema residual. No le des un nombre sustantivo.

Después revisá tres cosas:

1. **¿Lo une un problema, o solo un idioma, un país o una expresión?** Si es lo segundo, el nombre tiene que decirlo.
2. **¿Respeta las distinciones del campo?** Dirección, gestión y liderazgo no son sinónimos. Tampoco lo son instruccional y pedagógico, administración y *management*, o director y equipo directivo.
3. **¿Se distingue de su vecino?** Si no podés explicar la diferencia en una oración, anotá «posible fusión».

## Cómo registrarlo

En el sitio, abrí el tema, corregí el nombre, elegí el estado y anotá las dudas. Al terminar, usá «Exportar revisiones»: hasta entonces, todo queda solo en tu navegador.

Para que el cambio llegue al sitio público, editá `human_label` en la última fila de ese tema en `config/topic_labels.csv` y poné `validated` en `label_status`. Desde entonces el sitio deja de marcarlo como provisorio. Si más adelante vas a presentar los temas como resultado de investigación, conviene además una segunda lectura independiente.
