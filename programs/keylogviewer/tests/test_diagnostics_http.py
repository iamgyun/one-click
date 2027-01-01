"""Diagnostics stay available during DB failures and never serve raw log files."""

from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from ucc_viewer.diagnostics import KeyloggerDiagnostics
from ucc_viewer.server import SQLiteContentSource
from http_fixture import local_test_server as create_server


class DiagnosticsHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="viewer-diagnostics-http-")
        self.addCleanup(self.temporary.cleanup)
        directory = Path(self.temporary.name)
        self.database = directory / "synthetic.db"
        self.log = directory / "synthetic.log"
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("CREATE TABLE keylogger(id TEXT PRIMARY KEY, content TEXT NOT NULL)")
            connection.execute("INSERT INTO keylogger VALUES ('fake-id', 'fake-input')")
        self.source = SQLiteContentSource(self.database)
        self.server = create_server(self.source, diagnostics=KeyloggerDiagnostics(self.log))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, path, host=None):
        connection = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            connection.request("GET", path, headers={"Host": host} if host else {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_diagnostics_remain_available_while_database_reads_fail(self):
        self.log.write_text("2026-12-27 10:00:00,001 WARNING DB 저장 실패: SQLITE_BUSY\n", encoding="utf-8")
        with patch.object(self.source, "read_snapshot", side_effect=sqlite3.OperationalError("locked")):
            self.assertEqual(self.request("/api/snapshot")[0], 503)
            status, headers, body = self.request("/api/diagnostics")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(body)["state"], "warning")
        self.assertNotIn(b"fake-input", body)
        self.assertNotIn(b"fake-id", body)

    def test_missing_log_is_not_reported_as_healthy(self):
        status, _, body = self.request("/api/diagnostics")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["state"], "unavailable")
        self.assertFalse(self.log.exists())

    def test_no_client_path_or_log_download_is_accepted(self):
        self.assertEqual(self.request("/api/diagnostics?path=private.log")[0], 400)
        self.assertEqual(self.request("/keylogger.log")[0], 404)
        self.assertEqual(self.request("/api/diagnostics", host="untrusted.example")[0], 403)

    def test_unrecognized_message_never_exposes_raw_log_content(self):
        self.log.write_text("2026-12-27 10:00:00,001 ERROR <script>PRIVATE-CANARY</script>\n", encoding="utf-8")
        status, _, body = self.request("/api/diagnostics")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["state"], "error")
        self.assertNotIn(b"PRIVATE-CANARY", body)
        self.assertNotIn(b"<script>", body)

    def test_frontend_script_is_served_with_same_origin_policy(self):
        status, headers, body = self.request("/diagnostics.js")
        self.assertEqual(status, 200)
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        self.assertIn(b"/api/diagnostics", body)


if __name__ == "__main__":
    unittest.main()
