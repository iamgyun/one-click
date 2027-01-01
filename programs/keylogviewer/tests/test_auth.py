"""Operator-auth tests use synthetic passwords and temporary credential files."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ucc_viewer.auth import (
    AuthConfigurationError,
    AuthManager,
    PBKDF2_ITERATIONS,
    credentials_from_password,
    credentials_to_dict,
    default_auth_directory,
    load_auth,
)


PASSWORD = "synthetic-operator-password-42"


class Clock:
    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value


class AuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.credentials = credentials_from_password(PASSWORD)

    def setUp(self):
        self.clock = Clock()
        self.manager = AuthManager(self.credentials, clock=self.clock)

    def login(self, address="127.0.0.1"):
        status, token = self.manager.login(PASSWORD, address)
        self.assertEqual(status, 200)
        self.assertRegex(token, r"^[A-Za-z0-9_-]{43}$")
        return token

    @staticmethod
    def cookies(token):
        return [f"HM_SESSION={token}"]

    def test_actual_password_verification_and_no_secret_in_failure(self):
        self.assertEqual(self.manager.login("wrong-password-value", "127.0.0.1"), (401, None))
        token = self.login()
        self.assertTrue(self.manager.verify_cookie(self.cookies(token)))
        self.assertEqual(self.manager.session_ttl, 600)
        self.assertNotIn(PASSWORD, repr(self.manager.__dict__))

    def test_standard_pbkdf2_parameters_and_random_salt(self):
        with patch("ucc_viewer.auth.hashlib.pbkdf2_hmac", wraps=hashlib.pbkdf2_hmac) as derive:
            credentials = credentials_from_password(PASSWORD)
        self.assertEqual(derive.call_args.args[0], "sha256")
        self.assertEqual(derive.call_args.args[3], 600000)
        self.assertEqual(credentials.iterations, PBKDF2_ITERATIONS)
        self.assertEqual(len(credentials.salt), 32)
        self.assertEqual(len(credentials.password_hash), 32)
        self.assertNotEqual(credentials.salt, self.credentials.salt)

    def test_digest_comparison_uses_standard_constant_time_api(self):
        import hmac
        with patch("ucc_viewer.auth.hmac.compare_digest", wraps=hmac.compare_digest) as compare:
            self.login()
        compare.assert_called_once()
        self.assertEqual(len(compare.call_args.args[0]), 32)
        self.assertEqual(len(compare.call_args.args[1]), 32)

    def test_password_cap_is_utf8_bytes_and_rejects_invalid_unicode(self):
        for password in ("x" * 257, "한" * 86, "\ud800", None):
            with self.subTest(kind=type(password).__name__):
                self.assertEqual(self.manager.login(password, "127.0.0.1"), (401, None))
        capped = "x" * 256
        manager = AuthManager(credentials_from_password(capped), clock=self.clock)
        self.assertEqual(manager.login(capped, "127.0.0.1")[0], 200)

    def test_absolute_ten_minute_expiry_has_no_idle_extension(self):
        token = self.login()
        cookies = self.cookies(token)
        self.assertEqual(self.manager.remaining_seconds(cookies), 600)
        self.clock.value += 500
        self.assertTrue(self.manager.verify_cookie(cookies))
        self.assertEqual(self.manager.remaining_seconds(cookies), 100)
        self.clock.value += 99.5
        self.assertEqual(self.manager.remaining_seconds(cookies), 1)
        self.clock.value += 0.5
        self.assertFalse(self.manager.verify_cookie(cookies))
        self.assertEqual(self.manager.remaining_seconds(cookies), 0)

    def test_server_restart_invalidates_existing_session(self):
        token = self.login()
        restarted = AuthManager(self.credentials, clock=self.clock)
        self.assertFalse(restarted.verify_cookie(self.cookies(token)))

    def test_sessions_store_only_hashes_and_evict_oldest_after_eight(self):
        self.manager = AuthManager(self.credentials, clock=self.clock,
                                   allowed_ips=["127.0.0.2", "127.0.0.3"])
        tokens = [self.login(f"127.0.0.{1 + index // 4}") for index in range(9)]
        self.assertEqual(len(self.manager._sessions), 8)
        self.assertTrue(all(isinstance(key, bytes) and len(key) == 32 for key in self.manager._sessions))
        self.assertFalse(self.manager.verify_cookie(self.cookies(tokens[0])))
        self.assertTrue(self.manager.verify_cookie(self.cookies(tokens[-1])))
        stored = repr(self.manager.__dict__)
        self.assertTrue(all(token not in stored for token in tokens))

    def test_cookie_rejects_duplicate_headers_names_and_malformed_values(self):
        token = self.login()
        valid = f"HM_SESSION={token}"
        malformed = [
            [], [valid, valid], [valid + "; " + valid], [valid + ";"],
            [valid + ";; a=b"], [valid + "; a=b; a=c"],
            ["HM_SESSION =" + token], ["hm_session=" + token],
            ['HM_SESSION="' + token + '"'], [valid + "\r\nX-Injected: 1"],
            [valid + "; a=bad value"], [valid + ",other=value"],
            [valid + "; bad"], ["x" * 5000], [123],
        ]
        for headers in malformed:
            with self.subTest(headers=repr(headers)[:40]):
                self.assertFalse(self.manager.verify_cookie(headers))
                self.assertEqual(self.manager.remaining_seconds(headers), 0)
        self.assertTrue(self.manager.verify_cookie(['theme=dark; ' + valid + '; timezone="UTC"']))

    def test_logout_invalidates_only_a_valid_unambiguous_session(self):
        first = self.login()
        second = self.login()
        self.manager.logout([f"HM_SESSION={first}; HM_SESSION={second}"])
        self.assertTrue(self.manager.verify_cookie(self.cookies(first)))
        self.manager.logout(self.cookies(first))
        self.assertFalse(self.manager.verify_cookie(self.cookies(first)))
        self.assertTrue(self.manager.verify_cookie(self.cookies(second)))
        self.manager.logout(self.cookies(first))

    def test_cookie_flags_and_expiration_match_absolute_ttl(self):
        token = self.login()
        secure = self.manager.cookie_header(token, secure=True)
        for flag in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=600", "Secure"):
            self.assertIn(flag, secure)
        self.assertNotIn("; Secure", self.manager.cookie_header(token, secure=False))
        expired = self.manager.expired_cookie_header(secure=True)
        self.assertTrue(expired.startswith("HM_SESSION=;"))
        self.assertIn("Max-Age=0", expired)
        self.assertIn("SameSite=Strict", expired)
        self.assertIn("; Secure", expired)
        with self.assertRaises(ValueError) as caught:
            self.manager.cookie_header("PRIVATE_TOKEN\r\nInjected: yes", secure=True)
        self.assertNotIn("PRIVATE_TOKEN", str(caught.exception))

    def test_per_ip_rate_limit_resets_at_exact_window_boundary(self):
        for _ in range(5):
            self.assertEqual(self.manager.login("", "127.0.0.1"), (401, None))
        with patch("ucc_viewer.auth.hashlib.pbkdf2_hmac", side_effect=AssertionError("must not hash")):
            self.assertEqual(self.manager.login(PASSWORD, "127.0.0.1"), (429, None))
        self.clock.value += 59.999
        self.assertEqual(self.manager.login("", "127.0.0.1"), (429, None))
        self.clock.value += 0.001
        self.assertEqual(self.manager.login("", "127.0.0.1"), (401, None))

    def test_other_allowed_clients_cannot_exhaust_operators_remaining_budget(self):
        addresses = [f"192.0.2.{index}" for index in range(1, 6)]
        self.manager = AuthManager(self.credentials, clock=self.clock, allowed_ips=addresses)
        for address in ["127.0.0.1", *addresses[:-1]]:
            for _ in range(5):
                self.assertEqual(self.manager.login("", address), (401, None))
            self.assertEqual(self.manager.login(PASSWORD, address), (429, None))
        self.assertEqual(len(self.manager._global_attempts), 25)
        for _ in range(5):
            self.assertEqual(self.manager.login(PASSWORD, addresses[-1])[0], 200)
        self.assertEqual(len(self.manager._global_attempts), 30)
        self.assertEqual(len(self.manager._attempts_by_ip), 6)
        self.assertEqual(self.manager.login(PASSWORD, addresses[-1]), (429, None))
        self.clock.value += 60
        self.assertEqual(self.manager.login(PASSWORD, addresses[-1])[0], 200)
        self.assertEqual(len(self.manager._attempts_by_ip), 1)

    def test_unlisted_or_invalid_peers_never_consume_budget_or_hash_passwords(self):
        addresses = [f"192.0.2.{index}" for index in range(1, 101)]
        addresses += ["127.0.0.2", "::1", "::ffff:127.0.0.1", "2001:db8::1", "localhost",
                      "127.0.0.1/32", "127.0.0.1 ", "", None, 2130706433]
        with patch("ucc_viewer.auth.hashlib.pbkdf2_hmac", side_effect=AssertionError("must not hash")):
            for address in addresses:
                with self.subTest(address=address):
                    self.assertFalse(self.manager.allows_client(address))
                    self.assertEqual(self.manager.login(PASSWORD, address), (403, None))
        self.assertEqual(len(self.manager._global_attempts), 0)
        self.assertEqual(self.manager._attempts_by_ip, {})
        self.assertEqual(self.manager._sessions, {})
        self.login()

    def test_constructor_rejects_access_lists_that_could_exhaust_another_peers_budget(self):
        invalid = [None, "192.0.2.1", [f"192.0.2.{index}" for index in range(1, 7)],
                   ["192.0.2.1", "192.0.2.1"], ["127.0.0.1"], ["0.0.0.0"],
                   ["224.0.0.1"], ["255.255.255.255"], ["192.0.2.0/24"], ["::1"], [123]]
        for allowed_ips in invalid:
            with self.subTest(allowed_ips=allowed_ips), self.assertRaises(ValueError):
                AuthManager(self.credentials, allowed_ips=allowed_ips)

    def test_concurrent_attempts_cannot_exceed_per_ip_budget(self):
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda _: self.manager.login("", "127.0.0.1")[0], range(20)))
        self.assertEqual(results.count(401), 5)
        self.assertEqual(results.count(429), 15)


class AuthBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="hacker-monitor-auth-test-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name) / "operator"
        self.directory.mkdir()
        self.initial = self.directory / "initial-password.txt"
        self.config = self.directory / "auth.json"

    def test_chosen_bootstrap_is_hashed_silent_and_deleted_on_first_login(self):
        password = PASSWORD
        self.initial.write_text(password, encoding="utf-8")
        output = io.StringIO()
        with patch("sys.stdout", output), patch("sys.stderr", output):
            manager = load_auth(self.directory)
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(self.initial.read_text(encoding="utf-8"), password)
        raw = self.config.read_text(encoding="utf-8")
        self.assertNotIn(password, raw)
        data = json.loads(raw)
        self.assertEqual(data["iterations"], 600000)
        self.assertEqual(data["algorithm"], "pbkdf2_sha256")
        self.assertEqual(manager.login("wrong-synthetic-password", "127.0.0.1"), (401, None))
        self.assertTrue(self.initial.exists())
        status, token = manager.login(password, "127.0.0.1")
        self.assertEqual(status, 200)
        self.assertFalse(self.initial.exists())
        restarted = load_auth(self.directory)
        self.assertFalse(self.initial.exists())
        self.assertFalse(restarted.verify_cookie([f"HM_SESSION={token}"]))
        self.assertEqual(restarted.login(password, "127.0.0.1")[0], 200)
        self.assertEqual(self.config.read_text(encoding="utf-8"), raw)

    def test_missing_credentials_fail_closed_without_generating_a_password(self):
        with patch("ucc_viewer.auth.secrets.token_urlsafe", side_effect=AssertionError("no password generation")):
            with self.assertRaises(AuthConfigurationError):
                load_auth(self.directory)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.initial.exists())

    def test_hash_only_preconfiguration_requires_no_plaintext_file(self):
        password = "testpass"
        credentials = credentials_from_password(password)
        serialized = json.dumps(credentials_to_dict(credentials))
        self.assertNotIn(password, serialized)
        self.config.write_text(serialized, encoding="utf-8")
        manager = load_auth(self.directory)
        self.assertEqual(manager.login(password, "127.0.0.1")[0], 200)
        self.assertFalse(self.initial.exists())
        with self.assertRaises(ValueError):
            credentials_from_password("short7x")

    def test_operator_selected_password_preserves_spaces_and_handles_utf8_bom(self):
        password = "  synthetic personally chosen password  "
        original = b"\xef\xbb\xbf" + password.encode("utf-8") + b"\r\n"
        self.initial.write_bytes(original)
        manager = load_auth(self.directory)
        self.assertEqual(self.initial.read_bytes(), original)
        self.assertNotIn(password, self.config.read_text(encoding="utf-8"))
        self.assertEqual(manager.login(password.strip(), "127.0.0.1"), (401, None))
        self.assertEqual(manager.login(password, "127.0.0.1")[0], 200)
        self.assertFalse(self.initial.exists())

    def test_invalid_operator_password_file_fails_closed_without_changes(self):
        cases = [b"short\n", ("한" * 86).encode("utf-8"), b"\xffbad-utf8-password", b"x" * 2000]
        for raw in cases:
            with self.subTest(length=len(raw)):
                self.initial.write_bytes(raw)
                with self.assertRaises(AuthConfigurationError) as caught:
                    load_auth(self.directory)
                self.assertNotIn("short", str(caught.exception))
                self.assertFalse(self.config.exists())
                self.assertEqual(self.initial.read_bytes(), raw)
                self.assertFalse((self.directory / ".auth-bootstrap.lock").exists())

    def test_existing_configuration_is_authoritative_over_password_file(self):
        self.initial.write_text(PASSWORD, encoding="utf-8")
        load_auth(self.directory)
        config = self.config.read_bytes()
        self.initial.write_text("replacement-invalid", encoding="utf-8")
        manager = load_auth(self.directory)
        self.assertEqual(self.config.read_bytes(), config)
        self.assertEqual(manager.login(PASSWORD, "127.0.0.1")[0], 200)

    def test_first_login_removes_password_file_without_reading_it(self):
        self.initial.write_text(PASSWORD, encoding="utf-8")
        manager = load_auth(self.directory)
        with patch.object(Path, "open", side_effect=AssertionError("login must not read files")):
            self.assertEqual(manager.login(PASSWORD, "127.0.0.1")[0], 200)
        self.assertFalse(self.initial.exists())

    def test_password_file_removal_is_best_effort(self):
        self.initial.write_text(PASSWORD, encoding="utf-8")
        manager = load_auth(self.directory)
        with patch.object(Path, "unlink", side_effect=PermissionError("private detail")):
            self.assertEqual(manager.login(PASSWORD, "127.0.0.1")[0], 200)
        self.assertTrue(self.initial.exists())

    def test_corrupt_or_oversized_configuration_never_reinitializes_credentials(self):
        for raw in (
            b"", b'{"private":"PRIVATE_SECRET"}', b'{"version":1,"version":1}',
            b"x" * 5000, b"[" * 2000 + b"]" * 2000,
        ):
            with self.subTest(size=len(raw)):
                self.config.write_bytes(raw)
                with self.assertRaises(AuthConfigurationError) as caught:
                    load_auth(self.directory)
                self.assertEqual(str(caught.exception), "운영자 인증 설정을 읽거나 준비할 수 없습니다.")
                self.assertEqual(self.config.read_bytes(), raw)
                self.assertFalse(self.initial.exists())

    def test_configuration_rejects_reduced_or_excessive_iteration_counts(self):
        self.initial.write_text(PASSWORD, encoding="utf-8")
        load_auth(self.directory)
        original = json.loads(self.config.read_text(encoding="utf-8"))
        for iterations in (1, 599999, 600001, True, "600000", 10**100):
            with self.subTest(iterations=iterations):
                data = dict(original, iterations=iterations)
                self.config.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(AuthConfigurationError):
                    load_auth(self.directory)

    def test_initial_password_read_is_bounded_to_one_kib(self):
        reads = []

        class BoundedInput(io.BytesIO):
            def read(self, size=-1):
                reads.append(size)
                return super().read(size)

        def fake_open(path, *args, **kwargs):
            if path == self.directory / "operator-access.json":
                raise FileNotFoundError()
            if path == self.config:
                raise FileNotFoundError()
            if path == self.initial:
                return BoundedInput(b"PRIVATE_VALUE" * 1000)
            raise AssertionError("Unexpected file read")

        with patch.object(Path, "open", fake_open):
            with self.assertRaises(AuthConfigurationError):
                load_auth(self.directory)
        self.assertEqual(reads, [1024])

    def test_missing_access_file_allows_only_loopback_without_changing_credentials(self):
        self.initial.write_text(PASSWORD, encoding="utf-8")
        manager = load_auth(self.directory)
        original = self.config.read_bytes()
        self.assertTrue(manager.allows_client("127.0.0.1"))
        self.assertEqual(manager.login(PASSWORD, "192.0.2.10"), (403, None))
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.directory / "operator-access.json").exists())

    def test_access_file_admits_only_named_ipv4_and_changes_apply_on_restart(self):
        self.initial.write_text(PASSWORD, encoding="utf-8")
        access = self.directory / "operator-access.json"
        access.write_text(json.dumps({"version": 1, "allowed_ips": ["192.0.2.10"]}), encoding="utf-8-sig")
        manager = load_auth(self.directory)
        original = self.config.read_bytes()
        self.assertTrue(manager.allows_client("127.0.0.1"))
        self.assertEqual(manager.login(PASSWORD, "192.0.2.10")[0], 200)
        access.write_text(json.dumps({"version": 1, "allowed_ips": ["192.0.2.11"]}), encoding="utf-8")
        self.assertTrue(manager.allows_client("192.0.2.10"))
        restarted = load_auth(self.directory)
        self.assertFalse(restarted.allows_client("192.0.2.10"))
        self.assertEqual(restarted.login(PASSWORD, "192.0.2.11")[0], 200)
        self.assertEqual(self.config.read_bytes(), original)

    def test_invalid_access_file_fails_closed_before_credential_bootstrap(self):
        access = self.directory / "operator-access.json"
        self.initial.write_text(PASSWORD, encoding="utf-8")
        cases = [b"", b"x" * 5000, b"[]", b'{"version":1,"allowed_ips":[],"extra":true}',
                 b'{"version":1,"version":1,"allowed_ips":[]}',
                 b'{"version":true,"allowed_ips":[]}',
                 b'{"version":1,"allowed_ips":"192.0.2.10"}',
                 b'{"version":1,"allowed_ips":["PRIVATE-CONFIG-CANARY"]}',
                 b'{"version":1,"allowed_ips":["192.0.2.10","192.0.2.10"]}',
                 json.dumps({"version": 1, "allowed_ips": [f"192.0.2.{i}" for i in range(1, 7)]}).encode(),
                 b"[" * 2000 + b"]" * 2000]
        for raw in cases:
            with self.subTest(raw=raw[:60]):
                access.write_bytes(raw)
                with self.assertRaises(AuthConfigurationError) as caught:
                    load_auth(self.directory)
                self.assertEqual(str(caught.exception), "운영자 인증 설정을 읽거나 준비할 수 없습니다.")
                self.assertEqual(access.read_bytes(), raw)
                self.assertFalse(self.config.exists())
                self.assertEqual(self.initial.read_text(encoding="utf-8"), PASSWORD)

    def test_access_file_rejects_symbolic_links(self):
        self.initial.write_text(PASSWORD, encoding="utf-8")
        target = self.directory / "operator-access.json"
        original_is_symlink = Path.is_symlink
        with patch.object(Path, "is_symlink", lambda path: path == target or original_is_symlink(path)):
            with self.assertRaises(AuthConfigurationError):
                load_auth(self.directory)
        self.assertFalse(self.config.exists())

    def test_configuration_read_is_bounded(self):
        sizes = []

        class BoundedConfig(io.BytesIO):
            def read(self, size=-1):
                sizes.append(size)
                return super().read(size)

        def fake_open(path, *args, **kwargs):
            if path == self.directory / "operator-access.json":
                raise FileNotFoundError()
            self.assertEqual(path, self.config)
            return BoundedConfig(b"x" * 10000)

        with patch.object(Path, "open", fake_open):
            with self.assertRaises(AuthConfigurationError):
                load_auth(self.directory)
        self.assertEqual(sizes, [4097])

    def test_access_file_read_is_bounded_before_other_files_are_opened(self):
        sizes = []

        class BoundedConfig(io.BytesIO):
            def read(self, size=-1):
                sizes.append(size)
                return super().read(size)

        def fake_open(path, *args, **kwargs):
            self.assertEqual(path, self.directory / "operator-access.json")
            return BoundedConfig(b"x" * 10000)

        with patch.object(Path, "open", fake_open):
            with self.assertRaises(AuthConfigurationError):
                load_auth(self.directory)
        self.assertEqual(sizes, [4097])

    def test_incomplete_concurrent_bootstrap_fails_closed(self):
        lock = self.directory / ".auth-bootstrap.lock"
        lock.write_text("synthetic", encoding="utf-8")
        with self.assertRaises(AuthConfigurationError):
            load_auth(self.directory)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.initial.exists())
        self.assertTrue(lock.exists())

    def test_default_directory_uses_localappdata_and_home_fallback(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.directory)}):
            self.assertEqual(default_auth_directory(), self.directory / "HackerMonitor")
        with patch.dict(os.environ, clear=True), patch.object(Path, "home", return_value=self.directory):
            self.assertEqual(default_auth_directory(), self.directory / "AppData" / "Local" / "HackerMonitor")


if __name__ == "__main__":
    unittest.main()
