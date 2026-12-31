# extract_corpus.R
# Fase 1: Extracción de texto de PDFs desde Google Drive
# Usa httr directamente contra la Drive REST API (sin paquete googledrive)
# Output: data/corpus.csv

library(httr)
library(pdftools)
library(readr)
library(dplyr)

cat("=== Inicio de extracción de corpus ===\n")
cat("Fecha:", format(Sys.time(), "%Y-%m-%d %H:%M:%S"), "\n\n")

# ── Obtener access token ──────────────────────────────────────────────────────

TOKEN_URL <- Sys.getenv("GOOGLE_TOKEN_URL", "https://oauth2.googleapis.com/token")
FILES_URL <- Sys.getenv("GOOGLE_FILES_URL", "https://www.googleapis.com/drive/v3/files")
# Lo que no entre en este tiempo queda para la corrida siguiente.
MAX_MINUTOS <- as.numeric(Sys.getenv("EXTRACCION_MAX_MINUTOS", "130"))
# El permiso de Drive dura una hora: con muchos PDF hay que renovarlo en el camino.
TOKEN_MINUTOS <- as.numeric(Sys.getenv("TOKEN_MINUTOS", "40"))
inicio <- Sys.time()
minutos_desde <- function(momento) as.numeric(difftime(Sys.time(), momento, units = "mins"))

access_token <- NULL
token_obtenido <- inicio

renovar_token <- function() {
  resp <- RETRY(
    "POST", TOKEN_URL,
    body = list(
      client_id     = Sys.getenv("GOOGLE_CLIENT_ID"),
      client_secret = Sys.getenv("GOOGLE_CLIENT_SECRET"),
      refresh_token = Sys.getenv("GOOGLE_REFRESH_TOKEN"),
      grant_type    = "refresh_token"
    ),
    encode = "form", times = 4, terminate_on = c(400, 401, 403)
  )
  stop_for_status(resp)
  access_token   <<- content(resp)$access_token
  token_obtenido <<- Sys.time()
}

renovar_token()
cat("Access token obtenido OK.\n\n")

# ── Funciones Drive REST API ──────────────────────────────────────────────────

drive_headers <- function() {
  if (minutos_desde(token_obtenido) >= TOKEN_MINUTOS) renovar_token()
  add_headers(Authorization = paste("Bearer", access_token))
}

# Listar archivos en una carpeta
drive_list_files <- function(folder_id) {
  all_files <- list()
  page_token <- NULL

  repeat {
    params <- list(
      q         = sprintf("'%s' in parents and trashed=false and mimeType='application/pdf'", folder_id),
      fields    = "nextPageToken,incompleteSearch,files(id,name)",
      pageSize  = 1000
    )
    if (!is.null(page_token)) params$pageToken <- page_token

    r <- RETRY("GET", FILES_URL, drive_headers(), query = params, times = 4)
    stop_for_status(r)
    data <- content(r)
    if (isTRUE(data$incompleteSearch)) stop("Drive devolvió un listado parcial.")
    all_files <- c(all_files, data$files)

    page_token <- data$nextPageToken
    if (is.null(page_token)) break
  }

  if (!length(all_files)) stop("La carpeta no devolvió ningún PDF. Revisar permisos o ubicación.")
  data.frame(
    id   = sapply(all_files, `[[`, "id"),
    name = sapply(all_files, `[[`, "name"),
    stringsAsFactors = FALSE
  )
}

# Descargar un archivo por ID
drive_download_file <- function(file_id, destino) {
  r <- RETRY(
    "GET", sprintf("%s/%s", FILES_URL, file_id),
    drive_headers(),
    query   = list(alt = "media"),
    write_disk(destino, overwrite = TRUE), timeout(180),
    times = 3, terminate_on = c(401, 403, 404)
  )
  stop_for_status(r)
  invisible(destino)
}

# ── Rutas ─────────────────────────────────────────────────────────────────────

MASTER_CSV <- "data/master_records.csv"
CORPUS_CSV <- "data/corpus.csv.gz"
CORPUS_CSV_LEGACY <- "data/corpus.csv"  # formato previo, sin comprimir (se migra una vez)
LOG_FILE   <- "data/extraction_log.csv"
TEMP_DIR   <- tempdir()
folder_id  <- Sys.getenv("DRIVE_FOLDER_ID")

# ── Leer metadatos ────────────────────────────────────────────────────────────

metadata <- read_csv(MASTER_CSV, show_col_types = FALSE) %>%
  mutate(across(everything(), as.character))
cat(sprintf("Metadatos cargados: %d registros\n\n", nrow(metadata)))

# ── Cargar corpus previo ──────────────────────────────────────────────────────

corpus_fuente <- if (file.exists(CORPUS_CSV)) CORPUS_CSV else if (file.exists(CORPUS_CSV_LEGACY)) CORPUS_CSV_LEGACY else NA_character_
if (!is.na(corpus_fuente)) {
  corpus_prev   <- read_csv(corpus_fuente, show_col_types = FALSE) %>%
    mutate(across(everything(), as.character))
  ya_procesados <- corpus_prev$filename
  cat(sprintf("Corpus previo: %d archivos ya procesados.\n\n", length(ya_procesados)))
} else {
  corpus_prev   <- NULL
  ya_procesados <- character(0)
}

# ── Listar PDFs ───────────────────────────────────────────────────────────────

cat(sprintf("Listando PDFs en carpeta: %s\n", folder_id))
archivos_drive <- drive_list_files(folder_id)
cat(sprintf("PDFs encontrados: %d\n", nrow(archivos_drive)))

archivos_pendientes <- archivos_drive[!archivos_drive$name %in% ya_procesados, ]
quarantine_path <- "data/drive_quarantine.csv"
if (file.exists(quarantine_path)) {
  quarantine <- read_csv(quarantine_path, col_types = cols(.default = col_character()))
  bloqueados <- archivos_pendientes$id %in% quarantine$drive_file_id
  if (any(bloqueados)) cat(sprintf("::warning::Se omiten %d archivos por exclusión bibliográfica o de seguridad.\n", sum(bloqueados)))
  archivos_pendientes <- archivos_pendientes[!bloqueados, , drop = FALSE]
}
control_path <- "data/extraccion_2026_12_31.csv"
if (file.exists(control_path)) {
  control <- read_csv(control_path, col_types = cols(.default = col_character()))
  excluir <- control$drive_file_id[control$status == "otro_documento"]
  archivos_pendientes <- archivos_pendientes[!archivos_pendientes$id %in% excluir, , drop = FALSE]
  invisibles <- sum(!control$drive_file_id %in% archivos_drive$id)
  if (invisibles > 0) cat(sprintf("::warning::Drive no enumeró %d PDF del lote auditado.\n", invisibles))
}
cat(sprintf("PDFs pendientes:  %d\n\n", nrow(archivos_pendientes)))

# ── Funciones de extracción ───────────────────────────────────────────────────

doi_desde_nombre <- function(nombre) {
  doi <- sub("\\.pdf$", "", nombre, ignore.case = TRUE)
  doi <- sub("_", "/", doi, fixed = TRUE)
  tolower(trimws(doi))
}

extraer_texto <- function(file_id, nombre) {
  destino <- tempfile(tmpdir = TEMP_DIR, fileext = ".pdf")
  descarga <- tryCatch({
    drive_download_file(file_id, destino)
    ""
  }, error = function(e) conditionMessage(e))
  if (nzchar(descarga)) {
    # No llegó a leerse: queda pendiente para la próxima corrida.
    if (file.exists(destino)) file.remove(destino)
    return(list(texto = "", paginas = 0, status = paste0("pendiente: ", descarga)))
  }
  tryCatch({
    paginas <- pdf_text(destino)
    texto   <- trimws(paste(paginas, collapse = "\n"))
    file.remove(destino)
    if (nchar(texto) < 100) {
      return(list(texto = "", paginas = length(paginas), status = "vacio"))
    }
    list(texto = texto, paginas = length(paginas), status = "ok")
  }, error = function(e) {
    if (file.exists(destino)) file.remove(destino)
    list(texto = "", paginas = 0, status = paste0("error: ", conditionMessage(e)))
  })
}

# ── Procesar PDFs ─────────────────────────────────────────────────────────────

resultados <- list()
log_rows   <- list()
n          <- nrow(archivos_pendientes)
fallos_seguidos <- 0

for (i in seq_len(n)) {
  nombre  <- archivos_pendientes$name[i]
  file_id <- archivos_pendientes$id[i]

  if (minutos_desde(inicio) >= MAX_MINUTOS) {
    cat(sprintf("::notice title=Textos pendientes::Quedan %d PDF para la próxima corrida.\n", n - i + 1))
    break
  }
  if (fallos_seguidos >= 20) {
    cat("::warning title=Drive no responde::Veinte descargas seguidas fallaron; se guarda lo hecho.\n")
    break
  }
  cat(sprintf("[%d/%d] %s\n", i, n, nombre))

  resultado   <- extraer_texto(file_id, nombre)
  sin_bajar   <- startsWith(resultado$status, "pendiente")
  fallos_seguidos <- if (sin_bajar) fallos_seguidos + 1 else 0
  doi_archivo <- doi_desde_nombre(nombre)

  meta_fila <- metadata %>%
    filter(
      tolower(trimws(doi))       == doi_archivo |
      tolower(trimws(record_id)) == doi_archivo
    ) %>%
    slice(1)

  if (!sin_bajar) resultados[[length(resultados) + 1]] <- tibble(
    filename         = nombre,
    doi              = if (nrow(meta_fila) > 0) meta_fila$doi[1]              else doi_archivo,
    titulo           = if (nrow(meta_fila) > 0) meta_fila$title[1]            else "",
    anio             = if (nrow(meta_fila) > 0) meta_fila$publication_year[1] else "",
    autores          = if (nrow(meta_fila) > 0) meta_fila$authors[1]          else "",
    revista          = if (nrow(meta_fila) > 0) meta_fila$origin[1]           else "",
    texto            = resultado$texto,
    paginas          = resultado$paginas,
    status           = resultado$status,
    fecha_extraccion = Sys.Date()
  ) %>% mutate(across(everything(), as.character))

  log_rows[[length(log_rows) + 1]] <- tibble(
    filename = nombre,
    status   = resultado$status,
    paginas  = resultado$paginas,
    chars    = nchar(resultado$texto)
  ) %>% mutate(across(everything(), as.character))

  if (i %% 500 == 0) {
    parcial <- bind_rows(resultados)
    if (!is.null(corpus_prev)) parcial <- bind_rows(corpus_prev, parcial)
    write_csv(parcial, CORPUS_CSV, na = "")
    cat(sprintf("  → Progreso guardado (%d/%d)\n", i, n))
  }
}

# ── Guardar corpus final ──────────────────────────────────────────────────────

corpus_nuevo <- bind_rows(resultados)
corpus_final <- if (!is.null(corpus_prev)) bind_rows(corpus_prev, corpus_nuevo) else corpus_nuevo

write_csv(corpus_final, CORPUS_CSV, na = "")
if (length(log_rows)) {
  write_csv(bind_rows(log_rows), LOG_FILE)
} else {
  write_csv(tibble(filename = character(), status = character(), paginas = character(), chars = character()), LOG_FILE)
}

cat("\n=== Resumen ===\n")
cat(sprintf("Total en corpus:  %d\n", nrow(corpus_final)))
cat(sprintf("Exitosos (ok):    %d\n", sum(corpus_final$status == "ok")))
cat(sprintf("Vacíos:           %d\n", sum(corpus_final$status == "vacio")))
cat(sprintf("Con error:        %d\n", sum(grepl("^error", corpus_final$status))))
cat(sprintf("Tamaño:           %.1f MB\n", file.size(CORPUS_CSV) / 1024 / 1024))
cat("=== Extracción completada ===\n")
