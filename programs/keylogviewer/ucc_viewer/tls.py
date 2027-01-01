"""Provision a local server certificate without changing any client trust store."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


CERTIFICATE_NAME = "server-cert.pem"
PRIVATE_KEY_NAME = "server-key.pem"
CERTIFICATE_INFO_NAME = "certificate-info.txt"
CONFIGURATION_NAME = "tls-config.json"
MAX_FILE_BYTES = 64 * 1024
MAX_CONFIGURATION_BYTES = 4096
MAX_CONFIGURED_ADDRESSES = 32


class TLSConfigurationError(RuntimeError):
    """The server must not start with incomplete or invalid TLS material."""


def default_certificate_directory() -> Path:
    local_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_data) if local_data else Path.home() / "AppData" / "Local"
    return base / "HackerMonitor"


def _unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate configuration key")
        result[name] = value
    return result


def _configured_addresses(directory: Path) -> tuple[ipaddress.IPv4Address, ...]:
    path = directory / CONFIGURATION_NAME
    if not os.path.lexists(path):
        return ()
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError()
        with path.open("rb") as stream:
            raw = stream.read(MAX_CONFIGURATION_BYTES + 1)
        if len(raw) > MAX_CONFIGURATION_BYTES:
            raise ValueError()
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object)
        if (not isinstance(data, dict) or set(data) != {"version", "ip_addresses"}
                or type(data["version"]) is not int or data["version"] != 1
                or not isinstance(data["ip_addresses"], list)
                or not 1 <= len(data["ip_addresses"]) <= MAX_CONFIGURED_ADDRESSES):
            raise ValueError()
        addresses = []
        for value in data["ip_addresses"]:
            if not isinstance(value, str):
                raise ValueError()
            address = ipaddress.IPv4Address(value)
            if (address.is_unspecified or address.is_multicast
                    or str(address) == "255.255.255.255" or address in addresses):
                raise ValueError()
            addresses.append(address)
        return tuple(addresses)
    except (OSError, ValueError, TypeError, RecursionError):
        raise TLSConfigurationError("tls-config.json의 version과 IPv4 접속 주소 목록을 확인하세요.") from None


def _subject_alternative_names(
    configured_addresses: tuple[ipaddress.IPv4Address, ...] = (),
) -> list[x509.GeneralName]:
    hostname = socket.gethostname().rstrip(".").encode("idna").decode("ascii").lower()
    if not hostname or "*" in hostname:
        raise TLSConfigurationError("TLS 인증서에 사용할 컴퓨터 이름을 확인할 수 없습니다.")
    addresses = {ipaddress.IPv4Address("127.0.0.1"), *configured_addresses}
    try:
        discovered = socket.getaddrinfo(hostname, None, socket.AF_INET, socket.SOCK_STREAM)
    except socket.gaierror:
        if not configured_addresses:
            raise
        # Explicit addresses also support VMs whose host name cannot be resolved.
        discovered = []
    for result in discovered:
        address = ipaddress.IPv4Address(result[4][0])
        if not address.is_unspecified and not address.is_multicast and str(address) != "255.255.255.255":
            addresses.add(address)
    names = [x509.DNSName(name) for name in dict.fromkeys(("localhost", hostname))]
    return names + [x509.IPAddress(address) for address in sorted(addresses)]


def _certificate_info(certificate: x509.Certificate) -> bytes:
    san = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    fingerprint = ":".join(f"{byte:02X}" for byte in certificate.fingerprint(hashes.SHA256()))
    text = (
        "HackerMonitor server certificate (public information)\n"
        f"SHA-256 fingerprint: {fingerprint}\n"
        f"Valid from (UTC): {certificate.not_valid_before_utc.isoformat()}\n"
        f"Valid until (UTC): {certificate.not_valid_after_utc.isoformat()}\n"
        f"DNS names: {', '.join(san.get_values_for_type(x509.DNSName))}\n"
        f"IP addresses: {', '.join(str(value) for value in san.get_values_for_type(x509.IPAddress))}\n"
    )
    return text.encode("utf-8")


def _write_new_file(path: Path, content: bytes, mode: int) -> None:
    # Exclusive creation never replaces a certificate or key, including on races.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def _provision(directory: Path, configured_addresses=()) -> None:
    names = _subject_alternative_names(configured_addresses)
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "HackerMonitor local server")])
    valid_from = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=5)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(valid_from)
        .not_valid_after(valid_from + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.KeyUsage(
            digital_signature=True, content_commitment=False, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=False,
            crl_sign=False, encipher_only=False, decipher_only=False,
        ), critical=True)
        .sign(key, hashes.SHA256())
    )
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    _write_new_file(directory / PRIVATE_KEY_NAME, key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ), 0o600)
    _write_new_file(directory / CERTIFICATE_NAME, certificate.public_bytes(serialization.Encoding.PEM), 0o644)
    _write_new_file(directory / CERTIFICATE_INFO_NAME, _certificate_info(certificate), 0o644)


def _read_file(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise TLSConfigurationError("TLS 인증서 파일 구성을 확인해야 합니다.")
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if not data or len(data) > MAX_FILE_BYTES:
        raise TLSConfigurationError("TLS 인증서 파일 크기나 내용을 확인해야 합니다.")
    return data


def _validate(directory: Path, configured_addresses=()) -> None:
    certificates = x509.load_pem_x509_certificates(_read_file(directory / CERTIFICATE_NAME))
    if len(certificates) != 1:
        raise TLSConfigurationError("TLS 서버 인증서는 한 개만 있어야 합니다.")
    certificate = certificates[0]
    key = serialization.load_pem_private_key(_read_file(directory / PRIVATE_KEY_NAME), password=None)
    public_key = certificate.public_key()
    if (
        not isinstance(key, ec.EllipticCurvePrivateKey)
        or not isinstance(key.curve, ec.SECP256R1)
        or not isinstance(public_key, ec.EllipticCurvePublicKey)
        or not isinstance(public_key.curve, ec.SECP256R1)
        or key.public_key().public_numbers() != public_key.public_numbers()
        or not isinstance(certificate.signature_hash_algorithm, hashes.SHA256)
    ):
        raise TLSConfigurationError("TLS 인증서와 개인 키가 일치하는 지원 형식인지 확인해야 합니다.")
    certificate.verify_directly_issued_by(certificate)
    now = datetime.now(timezone.utc)
    if not certificate.not_valid_before_utc <= now < certificate.not_valid_after_utc:
        raise TLSConfigurationError("TLS 인증서가 만료되었거나 아직 유효하지 않습니다. 자동 교체하지 않습니다.")
    basic = certificate.extensions.get_extension_for_class(x509.BasicConstraints).value
    usage = certificate.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    key_usage = certificate.extensions.get_extension_for_class(x509.KeyUsage).value
    san = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    names = san.get_values_for_type(x509.DNSName)
    addresses = san.get_values_for_type(x509.IPAddress)
    if (
        basic.ca or set(usage) != {ExtendedKeyUsageOID.SERVER_AUTH}
        or not key_usage.digital_signature or key_usage.key_cert_sign or key_usage.crl_sign
        or "localhost" not in names or any("*" in name for name in names)
        or ipaddress.IPv4Address("127.0.0.1") not in addresses
        or any(address.is_unspecified or address.is_multicast for address in addresses)
    ):
        raise TLSConfigurationError("TLS 인증서의 서버 용도와 접속 주소를 확인해야 합니다.")
    if _read_file(directory / CERTIFICATE_INFO_NAME) != _certificate_info(certificate):
        raise TLSConfigurationError("TLS 인증서와 공개 지문 안내가 일치하지 않습니다.")
    if not set(configured_addresses).issubset(addresses):
        raise TLSConfigurationError(
            "설정한 접속 IP가 기존 인증서에 없습니다. 서버를 종료하고 안내에 따라 인증서를 갱신하세요."
        )


def create_tls_context(directory: Path | None = None) -> ssl.SSLContext:
    """Return a TLS 1.2+ server context; never wrap a listening socket here.

    All three files must exist together or be absent for first-time provisioning.
    Invalid, expired, or partial material is left intact and fails closed.
    Explicit addresses in tls-config.json must be covered by an existing SAN.
    """
    directory = default_certificate_directory() if directory is None else Path(directory)
    try:
        configured_addresses = _configured_addresses(directory)
        paths = [directory / name for name in (CERTIFICATE_NAME, PRIVATE_KEY_NAME, CERTIFICATE_INFO_NAME)]
        existing = [os.path.lexists(path) for path in paths]
        if any(existing) and not all(existing):
            raise TLSConfigurationError("TLS 인증서 파일이 일부만 있습니다. 자동 교체하지 않습니다.")
        if not any(existing):
            _provision(directory, configured_addresses)
        _validate(directory, configured_addresses)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(directory / CERTIFICATE_NAME, directory / PRIVATE_KEY_NAME)
        return context
    except TLSConfigurationError:
        raise
    except Exception:
        # Do not turn a configuration failure into HTTP or disclose key/path data.
        raise TLSConfigurationError("TLS 인증서 설정을 읽거나 검증하지 못했습니다. 서버를 시작하지 않습니다.") from None
