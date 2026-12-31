# Genera un manifiesto de los PDFs ya guardados en Google Drive.
# No descarga archivos: solo lista ID, nombre y URL de vista previa.

library(httr)
library(readr)
library(dplyr)

cat("=== Generando manifiesto de Google Drive ===\n")

resp <- POST(
  "https://oauth2.googleapis.com/token",
  body = list(
    client_id     = Sys.getenv("GOOGLE_CLIENT_ID"),
    client_secret = Sys.getenv("GOOGLE_CLIENT_SECRET"),
    refresh_token = Sys.getenv("GOOGLE_REFRESH_TOKEN"),
    grant_type    = "refresh_token"
  ),
  encode = "form"
)
stop_for_status(resp)
access_token <- content(resp)$access_token
# Solo se registra la categoría devuelta por OAuth. No se solicita otro alcance.
scopes <- unlist(strsplit(as.character(content(resp)$scope), " ", fixed = TRUE))
kind <- "sin_dato"
if ("https://www.googleapis.com/auth/drive.file" %in% scopes) kind <- "drive.file"
if (any(scopes %in% c("https://www.googleapis.com/auth/drive.metadata.readonly", "https://www.googleapis.com/auth/drive.metadata"))) kind <- "metadatos"
if (any(scopes %in% c("https://www.googleapis.com/auth/drive", "https://www.googleapis.com/auth/drive.readonly"))) kind <- "lectura"
headers <- add_headers(Authorization = paste("Bearer", access_token))
folder_id <- Sys.getenv("DRIVE_FOLDER_ID")

all_files <- list()
page_token <- NULL
repeat {
  params <- list(
    q = sprintf("'%s' in parents and trashed=false and mimeType='application/pdf'", folder_id),
    fields = "nextPageToken,incompleteSearch,files(id,name,size,modifiedTime,webViewLink)",
    pageSize = 1000
  )
  if (!is.null(page_token)) params$pageToken <- page_token
  r <- RETRY("GET", "https://www.googleapis.com/drive/v3/files", headers, query=params, times=4, terminate_on=c(401,403))
  stop_for_status(r)
  dat <- content(r)
  if (isTRUE(dat$incompleteSearch)) stop("Listado incompleto de Drive. Conservar el último manifiesto.")
  all_files <- c(all_files, dat$files)
  page_token <- dat$nextPageToken
  if (is.null(page_token)) break
}

getv <- function(x, name) if (is.null(x[[name]])) "" else as.character(x[[name]])
doi_from_name <- function(nombre) {
  doi <- sub("\\.pdf$", "", nombre, ignore.case=TRUE)
  doi <- sub("_", "/", doi, fixed=TRUE)
  doi <- tolower(trimws(doi))
  if (grepl("^10\\.[0-9]{4,9}/", doi)) doi else ""
}

manifest <- tibble(
  drive_file_id = sapply(all_files, getv, name="id"),
  filename = sapply(all_files, getv, name="name"),
  size = sapply(all_files, getv, name="size"),
  modified_time = sapply(all_files, getv, name="modifiedTime"),
  web_view_link = sapply(all_files, getv, name="webViewLink")
) %>%
  mutate(
    doi = vapply(filename, doi_from_name, character(1)),
    preview_url = ifelse(drive_file_id != "", paste0("https://drive.google.com/file/d/", drive_file_id, "/preview"), ""),
    open_url = ifelse(drive_file_id != "", paste0("https://drive.google.com/file/d/", drive_file_id, "/view"), web_view_link)
  )

dir.create("data", showWarnings=FALSE)
actual <- tempfile(fileext = ".csv")
write_csv(manifest, actual)
resultado <- system2("python3", c("scripts/reconcile_drive.py", shQuote(actual), kind))
unlink(actual)
if (resultado != 0L) stop("No se pudo conciliar el inventario de Drive.")
