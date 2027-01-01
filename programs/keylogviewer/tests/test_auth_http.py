"""Real HTTPS/auth checks with temporary credentials, logs and synthetic records."""
from contextlib import closing
from http.client import HTTPSConnection
import json
from pathlib import Path
import sqlite3
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch

from ucc_viewer.auth import AuthManager, credentials_from_password
from ucc_viewer.diagnostics import KeyloggerDiagnostics
from ucc_viewer.server import SQLiteContentSource, ViewerError, create_server
from ucc_viewer.tls import create_tls_context


class AuthHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.password = "synthetic-test-password-94"
        cls.credentials = credentials_from_password(cls.password)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="viewer-auth-http-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.database = self.directory / "synthetic.db"
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("CREATE TABLE keylogger(id TEXT PRIMARY KEY, content TEXT NOT NULL)")
            connection.execute("INSERT INTO keylogger VALUES ('PRIVATE-ID-CANARY', 'PRIVATE-INPUT-CANARY')")
        self.source = SQLiteContentSource(self.database)
        self.now = [100.0]
        self.auth = AuthManager(self.credentials, clock=lambda: self.now[0], allowed_ips=["127.0.0.2"])
        self.server = create_server(self.source, auth=self.auth,
            diagnostics=KeyloggerDiagnostics(self.directory / "missing.log"),
            tls_context=create_tls_context(self.directory / "tls"))
        self.context = ssl.create_default_context(cafile=str(self.directory / "tls/server-cert.pem"))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.origin = f"https://127.0.0.1:{self.server.server_address[1]}"

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, route, method="GET", payload=None, cookie=None, origin=True,
                client_ip="127.0.0.1", extra_headers=None):
        connection = HTTPSConnection(*self.server.server_address, context=self.context, timeout=5,
                                     source_address=(client_ip, 0))
        headers = {}
        if cookie:
            headers["Cookie"] = cookie
        if origin:
            headers["Origin"] = self.origin
        if payload is not None:
            headers["Content-Type"] = "application/json"
        headers.update(extra_headers or {})
        try:
            connection.request(method, route, body=json.dumps(payload) if payload is not None else None, headers=headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def login(self):
        status, headers, body = self.request("/api/login", "POST", {"password": self.password})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["expires_in"], 600)
        for attribute in ("Secure", "HttpOnly", "SameSite=Strict", "Max-Age=600"):
            self.assertIn(attribute, headers["Set-Cookie"])
        return headers["Set-Cookie"].split(";", 1)[0]

    def test_unauthenticated_screen_redirect_and_all_data_blocked(self):
        for route in ("/", "/index.html"):
            status, headers, body = self.request(route)
            self.assertEqual(status, 303)
            self.assertEqual(headers["Location"], "/login")
            self.assertEqual(body, b"")
        for route in ("/api/config", "/api/snapshot", "/api/events", "/api/diagnostics", "/api/auth/status", "/app.js"):
            status, headers, body = self.request(route)
            self.assertEqual(status, 401, route)
            self.assertNotIn(b"PRIVATE-", body)
            self.assertEqual(headers["Cache-Control"], "no-store")
        status, _, body = self.request("/login")
        self.assertEqual(status, 200)
        self.assertNotIn(b"PRIVATE-", body)

    def test_authorized_data_and_fixed_ten_minute_expiration(self):
        cookie = self.login()
        self.assertEqual(self.request("/")[0], 303)
        self.assertEqual(self.request("/", cookie=cookie)[0], 200)
        self.assertIn(b"PRIVATE-INPUT-CANARY", self.request("/api/snapshot", cookie=cookie)[2])
        self.now[0] += 599
        self.assertEqual(json.loads(self.request("/api/auth/status", cookie=cookie)[2])["expires_in"], 1)
        self.now[0] += 1
        for route in ("/api/snapshot", "/api/events", "/api/config", "/api/diagnostics"):
            status, _, body = self.request(route, cookie=cookie)
            self.assertEqual(status, 401)
            self.assertNotIn(b"PRIVATE-", body)

    def test_expiration_during_slow_database_read_blocks_returned_content(self):
        cookie = self.login()
        snapshot = self.source.read_snapshot()
        def delayed_snapshot():
            self.now[0] += 601
            return snapshot
        with patch.object(self.source, "read_snapshot", side_effect=delayed_snapshot):
            status, _, body = self.request("/api/snapshot", cookie=cookie)
        self.assertEqual(status, 401)
        self.assertNotIn(b"PRIVATE-", body)

    def test_logout_invalidates_cookie_on_server(self):
        cookie = self.login()
        status, headers, _ = self.request("/api/logout", "POST", cookie=cookie)
        self.assertEqual(status, 204)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(self.request("/api/snapshot", cookie=cookie)[0], 401)

    def test_login_requires_origin_and_wrong_password_is_rate_limited(self):
        self.assertEqual(self.request("/api/login", "POST", {"password": self.password}, origin=False)[0], 403)
        for _ in range(5):
            status, _, body = self.request("/api/login", "POST", {"password": "wrong-synthetic-password"})
            self.assertEqual(status, 401)
            self.assertNotIn(b"wrong-synthetic", body)
        self.assertEqual(self.request("/api/login", "POST", {"password": self.password})[0], 429)

    def test_forged_or_duplicate_cookie_and_other_session_are_rejected(self):
        cookie = self.login()
        for supplied in ("HM_SESSION=forged", cookie + "; " + cookie):
            self.assertEqual(self.request("/api/snapshot", cookie=supplied)[0], 401)
        replacement = AuthManager(self.credentials, clock=lambda: self.now[0])
        self.assertFalse(replacement.verify_cookie([cookie]))

    def test_plain_http_is_not_allowed_on_network_interface(self):
        with self.assertRaises(ViewerError):
            create_server(self.source, host="0.0.0.0", auth=self.auth, tls_context=None)

    def test_unlisted_socket_peer_cannot_read_or_logout_even_with_valid_cookie(self):
        cookie = self.login()
        attempts = list(self.auth._global_attempts)
        with patch("ucc_viewer.auth.hashlib.pbkdf2_hmac", side_effect=AssertionError("must not hash")):
            for route, method, payload in [
                ("/login", "GET", None), ("/", "GET", None),
                ("/api/config", "GET", None), ("/api/snapshot", "GET", None),
                ("/api/events", "GET", None), ("/api/diagnostics", "GET", None),
                ("/api/login", "POST", {"password": self.password}),
                ("/api/logout", "POST", None),
            ]:
                with self.subTest(route=route):
                    status, headers, body = self.request(route, method, payload, cookie=cookie,
                        client_ip="127.0.0.3", extra_headers={
                            "X-Forwarded-For": "127.0.0.1", "Forwarded": "for=127.0.0.1"})
                    self.assertEqual(status, 403)
                    self.assertEqual(json.loads(body)["code"], "ACCESS_DENIED")
                    self.assertNotIn(b"PRIVATE-", body)
                    self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(list(self.auth._global_attempts), attempts)
        self.assertNotIn("127.0.0.3", self.auth._attempts_by_ip)
        self.assertTrue(self.auth.verify_cookie([cookie]))

    def test_other_allowed_socket_peer_keeps_its_own_login_budget(self):
        for _ in range(5):
            self.assertEqual(self.request("/api/login", "POST", {"password": "wrong-synthetic-password"})[0], 401)
        self.assertEqual(self.request("/api/login", "POST", {"password": self.password})[0], 429)
        status, headers, body = self.request("/api/login", "POST", {"password": self.password}, client_ip="127.0.0.2")
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.assertEqual(json.loads(body)["expires_in"], 600)
        self.assertIn(b"PRIVATE-INPUT-CANARY", self.request("/api/snapshot", cookie=cookie, client_ip="127.0.0.2")[2])


if __name__ == "__main__":
    unittest.main()
