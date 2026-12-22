"""Completa certificados mal instalados, sin dejar de verificarlos.

Muchas revistas universitarias olvidan enviar el certificado intermedio: el navegador lo busca solo
y `requests` da error. Aquí se descarga el que indica el propio certificado (campo AIA) y se agrega
a la lista de confianza, solo si lo firmó una autoridad reconocida.
"""
from __future__ import annotations

import socket
import ssl
import tempfile
from pathlib import Path
from typing import Callable, List, Optional

import certifi
import requests

try:
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding, pkcs7
    from cryptography.x509.oid import AuthorityInformationAccessOID, ExtensionOID
except ImportError:  # sin la biblioteca, el error de certificado queda como estaba
    x509 = None


def _del_sitio(host: str, port: int, timeout: float) -> "x509.Certificate":
    # Solo se lee qué certificado presenta el sitio; no se intercambia nada más por esta conexión.
    contexto = ssl.create_default_context()
    contexto.check_hostname, contexto.verify_mode = False, ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=timeout) as s, contexto.wrap_socket(s, server_hostname=host) as tls:
        return x509.load_der_x509_certificate(tls.getpeercert(binary_form=True))


def _emisor(cert: "x509.Certificate", bajar: Callable[[str], bytes]) -> Optional["x509.Certificate"]:
    try:
        accesos = cert.extensions.get_extension_for_oid(ExtensionOID.AUTHORITY_INFORMATION_ACCESS).value
    except x509.ExtensionNotFound:
        return None
    for acceso in accesos:
        if acceso.access_method != AuthorityInformationAccessOID.CA_ISSUERS:
            continue
        datos = bajar(acceso.access_location.value)
        for leer in (x509.load_der_x509_certificate, x509.load_pem_x509_certificate, lambda d: pkcs7.load_der_pkcs7_certificates(d)[0]):
            try:
                emisor = leer(datos)
            except ValueError:
                continue
            cert.verify_directly_issued_by(emisor)  # lanza una excepción si no lo firmó
            return emisor
    return None


def _lo_firmo_una_raiz(cert: "x509.Certificate", raices: bytes) -> bool:
    # Se comprueba acá porque algunas versiones de Python aceptan un intermedio sin mirar quién lo firmó.
    for raiz in x509.load_pem_x509_certificates(raices):
        if raiz.subject == cert.issuer:
            try:
                cert.verify_directly_issued_by(raiz)
                return True
            except Exception:
                continue
    return False


def completar(host: str, port: int = 443, *, raices: str = "", timeout: float = 10,
              bajar: Optional[Callable[[str], bytes]] = None) -> Optional[str]:
    """Ruta a una lista de confianza con los intermedios que faltaban, o None."""
    if x509 is None:
        return None
    bajar = bajar or (lambda url: requests.get(url, timeout=timeout).content)
    intermedios: List["x509.Certificate"] = []
    try:
        cert = _del_sitio(host, port, timeout)
        while len(intermedios) < 3 and (emisor := _emisor(cert, bajar)) is not None and emisor.subject != emisor.issuer:
            intermedios.append(emisor)
            cert = emisor
        confianza = Path(raices or certifi.where()).read_bytes()
        if not intermedios or not _lo_firmo_una_raiz(intermedios[-1], confianza):
            return None
    except Exception:  # certificado vencido, sitio caído, formato raro: queda el error original
        return None
    with tempfile.NamedTemporaryFile("wb", suffix=".pem", delete=False) as salida:
        salida.write(confianza + b"\n" + b"".join(c.public_bytes(Encoding.PEM) for c in intermedios))
    return salida.name
