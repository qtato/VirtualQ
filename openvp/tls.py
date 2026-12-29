"""Automatic Local Root CA + multi-SAN TLS certificate generator for VirtualQ HTTPS/WSS."""

from __future__ import annotations

import base64
import ipaddress
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def get_root_ca_path(cert_dir: Path) -> Path:
    return cert_dir / "virtualq_root_ca.crt"


def _ensure_root_ca(cert_dir: Path) -> tuple[rsa.RSAPrivateKey, x509.Certificate, bytes]:
    ca_cert_path = get_root_ca_path(cert_dir)
    ca_key_path = cert_dir / "virtualq_root_ca.key"

    if ca_cert_path.exists() and ca_key_path.exists():
        try:
            ca_key = serialization.load_pem_private_key(ca_key_path.read_bytes(), password=None)
            ca_pem = ca_cert_path.read_bytes()
            ca_cert = x509.load_pem_x509_certificate(ca_pem)
            if isinstance(ca_key, rsa.RSAPrivateKey):
                return ca_key, ca_cert, ca_pem
        except Exception:
            pass

    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "VirtualQ Studio"),
        x509.NameAttribute(NameOID.COMMON_NAME, "VirtualQ Studio Local Root CA"),
    ])
    now = datetime.now(timezone.utc)
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    ca_key_path.write_bytes(
        ca_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    ca_cert_path.write_bytes(ca_pem)
    return ca_key, ca_cert, ca_pem


def ensure_self_signed_cert(cert_dir: Path, lan_ips: list[str]) -> tuple[Path, Path]:
    """Generate or reuse a Local Root CA and CA-signed RSA-2048 leaf cert for localhost & all LAN IPs."""
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "virtualq.crt"
    key_path = cert_dir / "virtualq.key"
    ips_file = cert_dir / "ips.txt"
    ca_cert_path = get_root_ca_path(cert_dir)
    ca_key_path = cert_dir / "virtualq_root_ca.key"

    clean_ips = sorted({ip.strip() for ip in lan_ips if ip and ip.strip()})
    ips_sig = f"v3_365d:{','.join(clean_ips)}"

    if (
        cert_path.exists()
        and key_path.exists()
        and ips_file.exists()
        and ca_cert_path.exists()
        and ca_key_path.exists()
    ):
        if ips_file.read_text(encoding="utf-8").strip() == ips_sig:
            return cert_path, key_path

    ca_key, ca_cert, ca_pem = _ensure_root_ca(cert_dir)

    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "VirtualQ Studio"),
        x509.NameAttribute(NameOID.COMMON_NAME, "VirtualQ Local Studio"),
    ])

    san_list: list[x509.GeneralName] = [
        x509.DNSName("localhost"),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
    ]
    for ip_str in clean_ips:
        try:
            san_list.append(x509.IPAddress(ipaddress.ip_address(ip_str)))
        except ValueError:
            pass

    now = datetime.now(timezone.utc)
    leaf_cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca_cert.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.SubjectAlternativeName(san_list), critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    key_path.write_bytes(
        leaf_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    leaf_pem = leaf_cert.public_bytes(serialization.Encoding.PEM)
    cert_path.write_bytes(leaf_pem + ca_pem)
    ips_file.write_text(ips_sig, encoding="utf-8")
    return cert_path, key_path


def build_ios_mobileconfig(cert_dir: Path) -> bytes:
    """Build an Apple .mobileconfig profile containing the VirtualQ Local Root CA."""
    ca_path = get_root_ca_path(cert_dir)
    ca_cert = x509.load_pem_x509_certificate(ca_path.read_bytes())
    b64_der = base64.b64encode(ca_cert.public_bytes(serialization.Encoding.DER)).decode("ascii")
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>PayloadContent</key>
    <array>
        <dict>
            <key>PayloadCertificateFileName</key>
            <string>VirtualQ-Root-CA.cer</string>
            <key>PayloadContent</key>
            <data>{b64_der}</data>
            <key>PayloadDescription</key>
            <string>VirtualQ Studio Local Root CA</string>
            <key>PayloadDisplayName</key>
            <string>VirtualQ Studio Local Root CA</string>
            <key>PayloadIdentifier</key>
            <string>com.diqin.virtualq.rootca</string>
            <key>PayloadType</key>
            <string>com.apple.security.root</string>
            <key>PayloadUUID</key>
            <string>7B5E8C10-1234-4A5B-9C6D-112233445566</string>
            <key>PayloadVersion</key>
            <integer>1</integer>
        </dict>
    </array>
    <key>PayloadDescription</key>
    <string>Allows VirtualQ on iPhone Safari to use HTTPS, Camera, and 60Hz Gyro over your local studio network.</string>
    <key>PayloadDisplayName</key>
    <string>VirtualQ Studio Trust Profile</string>
    <key>PayloadIdentifier</key>
    <string>com.diqin.virtualq.profile</string>
    <key>PayloadRemovalDisallowed</key>
    <false/>
    <key>PayloadType</key>
    <string>Configuration</string>
    <key>PayloadUUID</key>
    <string>7B5E8C10-1234-4A5B-9C6D-AABBCCDDEEFF</string>
    <key>PayloadVersion</key>
    <integer>1</integer>
</dict>
</plist>
"""
    return plist.encode("utf-8")
