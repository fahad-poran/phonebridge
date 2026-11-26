"""Local certificate authority + server certificate for the LAN.

Safari only allows microphone access on HTTPS pages, so PhoneBridge makes its
own tiny CA. You install the CA certificate on the iPhone once; after that the
server certificate (re-issued automatically when the PC's IP changes) is trusted.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _write_key(key, path: Path) -> None:
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )


def _load_key(path: Path):
    return serialization.load_pem_private_key(path.read_bytes(), password=None)


def ensure_ca(folder: Path):
    key_p, crt_p = folder / "ca.key", folder / "ca.crt"
    if key_p.exists() and crt_p.exists():
        return _load_key(key_p), x509.load_pem_x509_certificate(crt_p.read_bytes())

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PhoneBridge Local CA")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(_now() - dt.timedelta(days=1))
        .not_valid_after(_now() + dt.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True,
                content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    _write_key(key, key_p)
    crt_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return key, cert


def ensure_server_cert(folder: Path, ips: list[str], dns_names: list[str]) -> tuple[Path, Path]:
    """Return (cert_path, key_path) for a server cert covering all given IPs and names."""
    ca_key, ca_cert = ensure_ca(folder)
    crt_p, key_p = folder / "server.crt", folder / "server.key"
    wanted = {ipaddress.ip_address(i) for i in ips}
    wanted_dns = {n.lower() for n in dns_names if n} | {"localhost"}

    if crt_p.exists() and key_p.exists():
        try:
            cur = x509.load_pem_x509_certificate(crt_p.read_bytes())
            san = cur.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            have = set(san.get_values_for_type(x509.IPAddress))
            have_dns = {n.lower() for n in san.get_values_for_type(x509.DNSName)}
            fresh = cur.not_valid_after_utc - _now() > dt.timedelta(days=30)
            if wanted <= have and wanted_dns <= have_dns and fresh:
                return crt_p, key_p
        except Exception:
            pass

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    names: list[x509.GeneralName] = [x509.IPAddress(i) for i in sorted(wanted, key=str)]
    names += [x509.DNSName(n) for n in sorted(wanted_dns)]
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PhoneBridge")]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(_now() - dt.timedelta(days=1))
        # iOS rejects TLS server certs valid for more than 825 days
        .not_valid_after(_now() + dt.timedelta(days=800))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    _write_key(key, key_p)
    # full chain: server cert followed by CA
    crt_p.write_bytes(
        cert.public_bytes(serialization.Encoding.PEM)
        + ca_cert.public_bytes(serialization.Encoding.PEM)
    )
    return crt_p, key_p
