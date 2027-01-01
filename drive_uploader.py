"""
drive_uploader.py — versión OAuth2 (usa la cuota de tu cuenta de Google).

Secretos necesarios en GitHub (reemplazan a GOOGLE_CREDENTIALS_JSON):
  GOOGLE_CLIENT_ID      → client_id del JSON OAuth descargado
  GOOGLE_CLIENT_SECRET  → client_secret del JSON OAuth descargado
  GOOGLE_REFRESH_TOKEN  → obtenido ejecutando get_token.py una sola vez
"""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import os
from pathlib import Path
from typing import Optional

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

log = logging.getLogger(__name__)


class DriveUploader:
    """Sube archivos a Google Drive usando OAuth2 (cuenta de usuario)."""

    def __init__(self, folder_id: str) -> None:
        if not folder_id:
            raise ValueError("folder_id no puede estar vacío.")
        self.folder_id = folder_id

        client_id = os.environ["GOOGLE_CLIENT_ID"]
        client_secret = os.environ["GOOGLE_CLIENT_SECRET"]
        refresh_token = os.environ["GOOGLE_REFRESH_TOKEN"]

        # Sin pedir un alcance: vale todo lo autorizado al crear el token. Con drive.file solo se ven
        # los archivos que subió la propia aplicación; para el resto hace falta drive.readonly.
        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
        )
        # Refresca el access token automáticamente
        creds.refresh(Request())

        self.service = build("drive", "v3", credentials=creds, cache_discovery=False)
        self._by_digest = {}
        self._uploaded: set[str] = self._list_existing_files()
        log.info("Drive conectado. Archivos existentes en carpeta: %d", len(self._uploaded))

    def _list_existing_files(self) -> set[str]:
        try:
            names: set[str] = set()
            page_token = None
            while True:
                request = self.service.files().list(
                    q=f"'{self.folder_id}' in parents and trashed=false",
                    fields="nextPageToken,files(id,name,md5Checksum)",
                    pageSize=1000,
                    pageToken=page_token,
                )
                result = request.execute()
                for item in result.get("files", []):
                    if item.get("md5Checksum") and item.get("id"):
                        self._by_digest[item["md5Checksum"]] = item["id"]
                names.update(f["name"] for f in result.get("files", []) if f.get("name"))
                page_token = result.get("nextPageToken")
                if not page_token:
                    return names
        except Exception as exc:
            # Sin el listado se volvería a subir todo como duplicado.
            raise RuntimeError(f"no se pudo listar la carpeta de Drive ({exc})") from exc

    def free_gb(self) -> Optional[float]:
        """Espacio libre de la cuenta, o None si no tiene límite o no se puede leer."""
        try:
            quota = self.service.about().get(fields="storageQuota").execute()["storageQuota"]
            return round((int(quota["limit"]) - int(quota["usage"])) / 1e9, 1)
        except Exception:
            return None

    def existing_names(self) -> set[str]:
        return set(self._uploaded)

    def exists(self, file_name: str) -> bool:
        """Indica si un archivo ya figura en la carpeta de Drive."""
        return file_name in self._uploaded

    def same_content(self, file_path: Path) -> Optional[str]:
        # Drive ofrece MD5 como dato de igualdad binaria, no para autenticación.
        digest = hashlib.md5(usedforsecurity=False)
        with file_path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return self._by_digest.get(digest.hexdigest())

    def upload(self, file_path: Path) -> Optional[str]:
        """Sube un archivo. Omite si ya existe con el mismo nombre."""
        if file_path.name in self._uploaded:
            print(f"  Ya existe en Drive: {file_path.name}")
            return None

        mime_type, _ = mimetypes.guess_type(str(file_path))
        mime_type = mime_type or "application/octet-stream"

        metadata = {"name": file_path.name, "parents": [self.folder_id]}
        media = MediaFileUpload(str(file_path), mimetype=mime_type, resumable=True)

        try:
            result = (
                self.service.files()
                .create(body=metadata, media_body=media, fields="id,md5Checksum")
                .execute()
            )
            file_id = result.get("id")
            if not file_id:
                return None
            if result.get("md5Checksum"):
                self._by_digest[result["md5Checksum"]] = file_id
            self._uploaded.add(file_path.name)
            print(f"  Subido a Drive: {file_path.name}")
            log.info("Subido a Drive: %s (id=%s)", file_path.name, file_id)
            return file_id
        except Exception as exc:
            log.error("Error al subir %s a Drive: %s", file_path.name, exc)
            return None
