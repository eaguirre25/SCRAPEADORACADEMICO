"""Relaciona cada registro del catálogo con su PDF en Drive.

Los PDF se suben con el nombre que arma main.build_pdf_filename (autores - año - título) y los
más antiguos, con el DOI. Reproducir ese nombre es más seguro que comparar títulos parecidos.
"""
from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

MANIFEST = Path("data/drive_manifest.csv")


def clave(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\.pdf$", "", text.strip()))


def doi_limpio(value: Any) -> str:
    text = str(value or "").strip().lower()
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", text).rstrip(".")


def nombres_posibles(record: Dict[str, Any]) -> List[str]:
    """Claves con las que pudo guardarse el PDF del registro, de la más a la menos específica."""
    from main import build_pdf_filename  # main importa este módulo
    names = [record.get("doi") and doi_limpio(record["doi"]), record.get("title") and build_pdf_filename(record)]
    return [key for key in map(clave, filter(None, names)) if len(key) > 8]


def leer_manifiesto(path: Path = MANIFEST) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="", errors="replace") as handle:
        return list(csv.DictReader(handle))


class PdfsEnDrive:
    """Archivos conocidos de Drive, buscables por registro."""

    def __init__(self, rows: Iterable[Dict[str, Any]] = (), names: Iterable[str] = ()) -> None:
        self.by_key: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            for key in (clave(doi_limpio(row.get("doi"))) if doi_limpio(row.get("doi")).startswith("10.") else "",
                        clave(row.get("filename"))):
                if key:
                    self.by_key.setdefault(key, row)
        for name in names:
            self.by_key.setdefault(clave(name), {"filename": name})

    def buscar(self, record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return next((self.by_key[key] for key in nombres_posibles(record) if key in self.by_key), None)
