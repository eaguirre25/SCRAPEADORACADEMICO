"""Un sitio que olvida su certificado intermedio se puede verificar igual; uno falso, no."""
import datetime
import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

pytest.importorskip("cryptography")
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import AuthorityInformationAccessOID as AIA, NameOID  # noqa: E402

import cadena_tls  # noqa: E402


def certificate(name, issuer=None, ca=True, aia=""):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    signer_name, signer_key = (issuer[0].subject, issuer[1]) if issuer else (subject, key)
    build = (x509.CertificateBuilder().subject_name(subject).issuer_name(signer_name).public_key(key.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(1)).not_valid_after(now + datetime.timedelta(9))
             .add_extension(x509.BasicConstraints(ca=ca, path_length=None), True)
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer_key.public_key()), False)
             .add_extension(x509.KeyUsage(True, False, False, False, False, ca, ca, False, False), True))
    if not ca:
        build = build.add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
    if aia:
        build = build.add_extension(x509.AuthorityInformationAccess([x509.AccessDescription(AIA.CA_ISSUERS, x509.UniformResourceIdentifier(aia))]), False)
    return build.sign(signer_key, hashes.SHA256()), key


@pytest.fixture
def site(tmp_path):
    root = certificate("Raiz de prueba")
    middle = certificate("Intermedia", root)
    leaf = certificate("localhost", middle, ca=False, aia="http://ca.example/intermedia.crt")
    (tmp_path / "leaf.pem").write_bytes(leaf[0].public_bytes(serialization.Encoding.PEM) + leaf[1].private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (tmp_path / "raiz.pem").write_bytes(root[0].public_bytes(serialization.Encoding.PEM))
    (tmp_path / "otra.pem").write_bytes(certificate("Otra")[0].public_bytes(serialization.Encoding.PEM))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "leaf.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port, tmp_path, lambda url: middle[0].public_bytes(serialization.Encoding.DER)
    server.shutdown()
    server.server_close()


def test_missing_intermediate_is_completed(site):
    port, folder, download = site
    session = requests.Session()
    session.trust_env = False
    with pytest.raises(requests.exceptions.SSLError):
        session.get(f"https://localhost:{port}/", verify=str(folder / "raiz.pem"), timeout=5)
    bundle = cadena_tls.completar("localhost", port, raices=str(folder / "raiz.pem"), bajar=download)
    assert session.get(f"https://localhost:{port}/", verify=bundle, timeout=5).text == "ok"


def test_unknown_authority_is_still_rejected(site):
    port, folder, download = site
    assert cadena_tls.completar("localhost", port, raices=str(folder / "otra.pem"), bajar=download) is None
