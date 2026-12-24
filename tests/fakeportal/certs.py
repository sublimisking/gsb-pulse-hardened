"""Throw-away CA hierarchy for the fake portal. Nothing here touches the system store."""

from __future__ import annotations

import datetime as dt
import ipaddress
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

VARIANTS = ("valid", "wrong_name", "expired", "unknown_root", "missing_intermediate")


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _issue(cn, issuer=None, *, ca=False, path_length=None, sans=None, days=(-2, 30)):
    """Return (cert, key). issuer is a (cert, key) pair; None means self-signed."""
    key = ec.generate_private_key(ec.SECP256R1())
    issuer_name = issuer[0].subject if issuer else _name(cn)
    signer = issuer[1] if issuer else key
    now = dt.datetime.now(dt.timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(_name(cn))
        .issuer_name(issuer_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now + dt.timedelta(days=days[0]))
        .not_valid_after(now + dt.timedelta(days=days[1]))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=path_length), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=ca, crl_sign=ca, content_commitment=False,
                key_encipherment=False, data_encipherment=False, key_agreement=False,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
    )
    if not ca:
        builder = builder.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        builder = builder.add_extension(x509.SubjectAlternativeName(sans), critical=False)
    return builder.sign(signer, hashes.SHA256()), key


def _pem(cert) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


class Certs:
    """Writes root.pem (the trusted root), intermediate.pem, chain.pem and key.pem into `directory`.

    root.pem is always the root a correct client is given; in the unknown_root variant
    the server chain comes from a different root that is never written to disk.
    """

    def __init__(self, directory: str | Path, variant: str = "valid") -> None:
        if variant not in VARIANTS:
            raise ValueError(f"unknown TLS variant: {variant}")
        d = Path(directory)
        root = _issue("Fake Portal Root", ca=True)
        inter = _issue("Fake Portal Intermediate", root, ca=True, path_length=0)
        signer = inter
        if variant == "unknown_root":
            other = _issue("Rogue Root", ca=True)
            signer = _issue("Rogue Intermediate", other, ca=True, path_length=0)
        sans = (
            [x509.DNSName("wrong.example")]
            if variant == "wrong_name"
            else [x509.IPAddress(ipaddress.ip_address("127.0.0.1")), x509.DNSName("localhost")]
        )
        days = (-30, -1) if variant == "expired" else (-2, 30)
        leaf = _issue("fake-portal", signer, sans=sans, days=days)

        self.root_pem = d / "root.pem"
        self.intermediate_pem = d / "intermediate.pem"
        self.chain_pem = d / "chain.pem"
        self.key_pem = d / "key.pem"
        self.root_pem.write_bytes(_pem(root[0]))
        self.intermediate_pem.write_bytes(_pem(inter[0]))
        chain = _pem(leaf[0])
        if variant != "missing_intermediate":
            chain += _pem(signer[0])
        self.chain_pem.write_bytes(chain)
        self.key_pem.write_bytes(
            leaf[1].private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
