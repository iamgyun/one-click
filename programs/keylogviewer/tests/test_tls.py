"""TLS provisioning uses only temporary files and trusted loopback connections."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID

from ucc_viewer import tls


class TLSProvisioningTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="viewer-tls-test-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name) / "certificates"
        self.cert_path = self.directory / tls.CERTIFICATE_NAME
        self.key_path = self.directory / tls.PRIVATE_KEY_NAME
        self.info_path = self.directory / tls.CERTIFICATE_INFO_NAME
        host = patch.object(tls.socket, "gethostname", return_value="test-vm")
        addresses = patch.object(tls.socket, "getaddrinfo", return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.10", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.11", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("0.0.0.0", 0)),
        ])
        host.start()
        addresses.start()
        self.addCleanup(host.stop)
        self.addCleanup(addresses.stop)

    def certificate(self):
        return x509.load_pem_x509_certificate(self.cert_path.read_bytes())

    def key(self):
        return serialization.load_pem_private_key(self.key_path.read_bytes(), password=None)

    def configure_addresses(self, addresses):
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / tls.CONFIGURATION_NAME).write_text(
            json.dumps({"version": 1, "ip_addresses": addresses}), encoding="utf-8"
        )

    def replace_certificate(self, *, before=None, after=None, ca=False, eku=None):
        original = self.certificate()
        certificate = (
            x509.CertificateBuilder()
            .subject_name(original.subject)
            .issuer_name(original.issuer)
            .public_key(self.key().public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(before or original.not_valid_before_utc)
            .not_valid_after(after or original.not_valid_after_utc)
        )
        for extension in original.extensions:
            value = extension.value
            if isinstance(value, x509.BasicConstraints):
                value = x509.BasicConstraints(ca=ca, path_length=None)
            elif isinstance(value, x509.ExtendedKeyUsage) and eku is not None:
                value = x509.ExtendedKeyUsage(eku)
            certificate = certificate.add_extension(value, critical=extension.critical)
        certificate = certificate.sign(self.key(), hashes.SHA256())
        self.cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
        self.info_path.write_bytes(tls._certificate_info(certificate))

    def test_first_run_creates_supported_server_certificate_and_public_fingerprint(self):
        context = tls.create_tls_context(self.directory)
        certificate = self.certificate()
        self.assertEqual(context.protocol, ssl.PROTOCOL_TLS_SERVER)
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertIsInstance(self.key().curve, ec.SECP256R1)
        self.assertEqual(certificate.not_valid_after_utc - certificate.not_valid_before_utc, timedelta(days=365))
        self.assertFalse(certificate.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
        self.assertEqual(set(certificate.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value), {ExtendedKeyUsageOID.SERVER_AUTH})
        san = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertEqual(set(san.get_values_for_type(x509.DNSName)), {"localhost", "test-vm"})
        self.assertEqual(set(san.get_values_for_type(x509.IPAddress)), {
            ipaddress.IPv4Address("127.0.0.1"), ipaddress.IPv4Address("192.0.2.10"), ipaddress.IPv4Address("192.0.2.11"),
        })
        fingerprint = ":".join(f"{byte:02X}" for byte in certificate.fingerprint(hashes.SHA256()))
        public_info = self.info_path.read_text(encoding="utf-8")
        self.assertIn(fingerprint, public_info)
        self.assertNotIn("PRIVATE KEY", public_info)
        certificate.verify_directly_issued_by(certificate)

    def test_existing_files_are_reused_without_replacement_or_address_lookup(self):
        tls.create_tls_context(self.directory)
        originals = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in self.directory.iterdir()}
        with patch.object(tls.socket, "getaddrinfo", side_effect=AssertionError("Must not regenerate")):
            tls.create_tls_context(self.directory)
        self.assertEqual(originals, {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in self.directory.iterdir()})

    def test_explicit_ip_missing_from_hostname_lookup_is_included(self):
        self.configure_addresses(["198.51.100.20", "198.51.100.21"])
        tls.create_tls_context(self.directory)
        san = self.certificate().extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        addresses = set(san.get_values_for_type(x509.IPAddress))
        self.assertTrue({ipaddress.IPv4Address("198.51.100.20"), ipaddress.IPv4Address("198.51.100.21")}.issubset(addresses))
        self.assertIn("198.51.100.20", self.info_path.read_text(encoding="utf-8"))
        self.assert_tls_connection("198.51.100.20")
        self.assert_tls_connection("198.51.100.22", expect_mismatch=True)

    def test_explicit_ip_works_when_hostname_lookup_fails(self):
        self.configure_addresses(["198.51.100.20"])
        with patch.object(tls.socket, "getaddrinfo", side_effect=socket.gaierror("synthetic failure")):
            tls.create_tls_context(self.directory)
        self.assert_tls_connection("198.51.100.20")

    def test_configured_certificate_reuse_does_not_depend_on_hostname_lookup(self):
        self.configure_addresses(["198.51.100.20"])
        tls.create_tls_context(self.directory)
        originals = {path: path.read_bytes() for path in self.directory.iterdir()}
        with patch.object(tls.socket, "getaddrinfo", side_effect=AssertionError("Must not reissue")):
            tls.create_tls_context(self.directory)
        self.assertEqual(originals, {path: path.read_bytes() for path in self.directory.iterdir()})

    def test_changed_ip_fails_without_replacing_existing_material(self):
        self.configure_addresses(["198.51.100.20"])
        tls.create_tls_context(self.directory)
        self.configure_addresses(["198.51.100.21"])
        originals = {path: path.read_bytes() for path in self.directory.iterdir()}
        with self.assertRaisesRegex(tls.TLSConfigurationError, "접속 IP"):
            tls.create_tls_context(self.directory)
        self.assertEqual(originals, {path: path.read_bytes() for path in self.directory.iterdir()})

    def test_explicit_renewal_covers_new_ip_and_changes_public_fingerprint(self):
        self.configure_addresses(["198.51.100.20"])
        tls.create_tls_context(self.directory)
        original_fingerprint = self.certificate().fingerprint(hashes.SHA256())
        auth_file = self.directory / "auth.json"
        auth_file.write_bytes(b"unrelated local configuration")
        self.configure_addresses(["198.51.100.21"])
        # Reproduce the documented, stopped-server renewal of exactly three files.
        for path in (self.cert_path, self.key_path, self.info_path):
            path.unlink()
        tls.create_tls_context(self.directory)
        self.assertNotEqual(self.certificate().fingerprint(hashes.SHA256()), original_fingerprint)
        self.assertEqual(auth_file.read_bytes(), b"unrelated local configuration")
        self.assert_tls_connection("198.51.100.21")
        self.assert_tls_connection("198.51.100.20", expect_mismatch=True)

    def test_invalid_configuration_fails_before_creating_tls_files(self):
        invalid = [
            {}, [], {"version": True, "ip_addresses": ["192.0.2.1"]},
            {"version": 2, "ip_addresses": ["192.0.2.1"]},
            {"version": 1, "ip_addresses": [], "unexpected": True},
            {"version": 1, "ip_addresses": "192.0.2.1"},
        ]
        invalid.extend({"version": 1, "ip_addresses": values} for values in [
            [], [123], ["192.0.2.1", "192.0.2.1"], ["::1"], ["vm.example"],
            ["0.0.0.0"], ["224.0.0.1"], ["255.255.255.255"], ["192.0.2.1/24"],
            [f"192.0.2.{index}" for index in range(1, 34)],
        ])
        invalid_bytes = [json.dumps(value).encode("utf-8") for value in invalid]
        invalid_bytes.extend([
            b'{"version": 1, "version": 1, "ip_addresses": ["192.0.2.1"]}',
            b'{"version": 1, "ip_addresses": ["192.0.2.1"], "ip_addresses": ["192.0.2.2"]}',
            b"{", b"\xff", b" " * (tls.MAX_CONFIGURATION_BYTES + 1),
        ])
        for raw in invalid_bytes:
            with self.subTest(configuration=raw[:80]), tempfile.TemporaryDirectory(prefix="viewer-tls-config-") as temporary:
                directory = Path(temporary)
                config_path = directory / tls.CONFIGURATION_NAME
                config_path.write_bytes(raw)
                with self.assertRaises(tls.TLSConfigurationError):
                    tls.create_tls_context(directory)
                self.assertEqual(list(directory.iterdir()), [config_path])
                self.assertEqual(config_path.read_bytes(), raw)

    def test_malformed_configuration_does_not_replace_existing_certificate(self):
        tls.create_tls_context(self.directory)
        (self.directory / tls.CONFIGURATION_NAME).write_bytes(b"malformed")
        originals = {path: path.read_bytes() for path in self.directory.iterdir()}
        with self.assertRaises(tls.TLSConfigurationError):
            tls.create_tls_context(self.directory)
        self.assertEqual(originals, {path: path.read_bytes() for path in self.directory.iterdir()})

    def test_utf8_bom_configuration_is_supported(self):
        self.directory.mkdir()
        (self.directory / tls.CONFIGURATION_NAME).write_text(
            '{"version": 1, "ip_addresses": ["198.51.100.20"]}', encoding="utf-8-sig"
        )
        tls.create_tls_context(self.directory)
        self.assert_tls_connection("198.51.100.20")

    def test_configuration_directory_is_rejected(self):
        (self.directory / tls.CONFIGURATION_NAME).mkdir(parents=True)
        with self.assertRaises(tls.TLSConfigurationError):
            tls.create_tls_context(self.directory)
        self.assertEqual(list(self.directory.iterdir()), [self.directory / tls.CONFIGURATION_NAME])

    def test_any_partial_material_fails_without_replacing_it(self):
        for name in (tls.CERTIFICATE_NAME, tls.PRIVATE_KEY_NAME, tls.CERTIFICATE_INFO_NAME):
            with self.subTest(name=name), tempfile.TemporaryDirectory(prefix="viewer-tls-partial-") as temporary:
                directory = Path(temporary)
                path = directory / name
                path.write_bytes(b"keep existing material")
                with self.assertRaises(tls.TLSConfigurationError):
                    tls.create_tls_context(directory)
                self.assertEqual(list(directory.iterdir()), [path])
                self.assertEqual(path.read_bytes(), b"keep existing material")

    def test_invalid_certificate_is_not_replaced(self):
        tls.create_tls_context(self.directory)
        self.cert_path.write_bytes(b"not a certificate")
        with self.assertRaises(tls.TLSConfigurationError):
            tls.create_tls_context(self.directory)
        self.assertEqual(self.cert_path.read_bytes(), b"not a certificate")

    def test_mismatched_private_key_fails(self):
        tls.create_tls_context(self.directory)
        wrong_key = ec.generate_private_key(ec.SECP256R1())
        self.key_path.write_bytes(wrong_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        with self.assertRaises(tls.TLSConfigurationError):
            tls.create_tls_context(self.directory)

    def test_encrypted_private_key_fails_without_password_prompt(self):
        tls.create_tls_context(self.directory)
        self.key_path.write_bytes(self.key().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(b"test-password")))
        with self.assertRaises(tls.TLSConfigurationError):
            tls.create_tls_context(self.directory)

    def test_expired_or_not_yet_valid_certificate_fails_without_replacement(self):
        tls.create_tls_context(self.directory)
        now = datetime.now(timezone.utc)
        for before, after in ((now - timedelta(days=2), now - timedelta(days=1)), (now + timedelta(days=1), now + timedelta(days=2))):
            with self.subTest(before=before):
                self.replace_certificate(before=before, after=after)
                original = self.cert_path.read_bytes()
                with self.assertRaises(tls.TLSConfigurationError):
                    tls.create_tls_context(self.directory)
                self.assertEqual(self.cert_path.read_bytes(), original)

    def test_ca_or_non_server_certificate_is_rejected(self):
        tls.create_tls_context(self.directory)
        for options in ({"ca": True}, {"ca": False, "eku": [ExtendedKeyUsageOID.CLIENT_AUTH]}):
            with self.subTest(options=options):
                self.replace_certificate(**options)
                with self.assertRaises(tls.TLSConfigurationError):
                    tls.create_tls_context(self.directory)

    def test_invalid_signature_is_rejected(self):
        tls.create_tls_context(self.directory)
        encoded = bytearray(self.certificate().public_bytes(serialization.Encoding.DER))
        encoded[-1] ^= 1
        corrupted = x509.load_der_x509_certificate(bytes(encoded))
        self.cert_path.write_bytes(corrupted.public_bytes(serialization.Encoding.PEM))
        self.info_path.write_bytes(tls._certificate_info(corrupted))
        with self.assertRaises(tls.TLSConfigurationError):
            tls.create_tls_context(self.directory)

    def test_changed_public_fingerprint_info_is_rejected(self):
        tls.create_tls_context(self.directory)
        self.info_path.write_bytes(b"wrong fingerprint\n")
        with self.assertRaises(tls.TLSConfigurationError):
            tls.create_tls_context(self.directory)

    def test_address_lookup_failure_does_not_create_partial_material(self):
        with patch.object(tls.socket, "getaddrinfo", side_effect=socket.gaierror("synthetic failure")):
            with self.assertRaises(tls.TLSConfigurationError):
                tls.create_tls_context(self.directory)
        self.assertFalse(self.directory.exists())

    def test_default_path_uses_only_mocked_localappdata_or_home(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.directory)}):
            self.assertEqual(tls.default_certificate_directory(), self.directory / "HackerMonitor")
        with patch.dict(os.environ, clear=True), patch.object(Path, "home", return_value=self.directory):
            self.assertEqual(tls.default_certificate_directory(), self.directory / "AppData" / "Local" / "HackerMonitor")
        self.assertFalse(self.directory.exists())

    def test_functional_tls_connection_with_explicit_test_trust_and_hostname_verification(self):
        self.assert_tls_connection("localhost")

    def assert_tls_connection(self, server_hostname, *, expect_mismatch=False):
        server_context = tls.create_tls_context(self.directory)
        client_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client_context.load_verify_locations(cafile=str(self.cert_path))
        self.assertTrue(client_context.check_hostname)
        self.assertEqual(client_context.verify_mode, ssl.CERT_REQUIRED)
        outcomes = []
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(5)

            def serve():
                try:
                    connection, _ = listener.accept()
                    with connection:
                        connection.settimeout(5)
                        with server_context.wrap_socket(connection, server_side=True) as secured:
                            self.assertEqual(secured.recv(4), b"ping")
                            secured.sendall(b"pong")
                    outcomes.append("ok")
                except Exception as error:
                    outcomes.append(error)

            worker = threading.Thread(target=serve)
            worker.start()
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
                    connection.settimeout(5)
                    connection.connect(listener.getsockname())
                    if expect_mismatch:
                        with self.assertRaises(ssl.SSLCertVerificationError):
                            client_context.wrap_socket(connection, server_hostname=server_hostname)
                    else:
                        with client_context.wrap_socket(connection, server_hostname=server_hostname) as secured:
                            secured.sendall(b"ping")
                            self.assertEqual(secured.recv(4), b"pong")
                            self.assertIn(secured.version(), {"TLSv1.2", "TLSv1.3"})
            finally:
                worker.join(timeout=6)
            self.assertFalse(worker.is_alive())
            if expect_mismatch:
                self.assertEqual(len(outcomes), 1)
                # Windows may report the verified client's handshake rejection
                # as a peer reset instead of an SSL alert on the server side.
                error = outcomes[0]
                windows_peer_reset = isinstance(error, ConnectionResetError) and (
                    getattr(error, "winerror", None) == 10054 or error.errno == 10054
                )
                self.assertTrue(isinstance(error, ssl.SSLError) or windows_peer_reset, repr(error))
            else:
                self.assertEqual(outcomes, ["ok"])


if __name__ == "__main__":
    unittest.main()
