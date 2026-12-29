#!/usr/bin/env python3
"""Generate the self-signed TLS certificate used for the encrypted (wss) link.

The PC serves ``wss://`` with this cert; the Android app bundles the PUBLIC cert
(``deck-control.pem``) as its trust anchor and pins it, so the connection is both
encrypted and authenticated. The private key (``deck-control.key``) stays on the PC.

Run once:  ``python tools/make_cert.py``  (needs the ``cryptography`` package).
Regenerating invalidates the cert pinned in a previously-built APK.
"""
from __future__ import annotations

import datetime as _dt
import ipaddress
import pathlib
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

CERT_DIR = pathlib.Path(__file__).resolve().parent.parent / "cert"
CN = "deck-control"
DAYS = 3650  # ~10 years


def main() -> int:
    CERT_DIR.mkdir(parents=True, exist_ok=True)
    cert_path = CERT_DIR / "deck-control.pem"
    key_path = CERT_DIR / "deck-control.key"

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, CN)])
    now = _dt.datetime.now(_dt.timezone.utc)

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _dt.timedelta(days=1))
        .not_valid_after(now + _dt.timedelta(days=DAYS))
        .add_extension(
            x509.SubjectAlternativeName([
                x509.DNSName("localhost"),
                x509.DNSName(CN),
                x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
            ]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )

    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )

    fp = cert.fingerprint(hashes.SHA256()).hex()
    print(f"wrote {cert_path}")
    print(f"wrote {key_path}")
    print(f"SHA-256 fingerprint: {':'.join(fp[i:i+2] for i in range(0, len(fp), 2))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())