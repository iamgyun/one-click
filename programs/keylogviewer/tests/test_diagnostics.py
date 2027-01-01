"""Diagnostic summaries read only synthetic logs in temporary directories."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ucc_viewer.diagnostics import KeyloggerDiagnostics, MAX_TAIL_BYTES, default_log_path


def line(level, message, second=0):
    return f"2026-12-29 10:20:{second:02d},123 {level} {message}\n"


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="keylogger-diagnostic-test-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.path = self.directory / "keylogger.log"
        self.previous = self.directory / "keylogger.log.1"
        self.reader = KeyloggerDiagnostics(self.path)

    def write(self, text, *, previous=False):
        (self.previous if previous else self.path).write_bytes(text.encode("utf-8"))

    def assert_shape(self, status):
        self.assertEqual(set(status), {"state", "code", "message", "time"})
        self.assertIn(status["state"], {"warning", "error", "no_errors", "unavailable"})
        if status["time"] is not None:
            self.assertRegex(status["time"], r"^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3}$")

    def test_missing_empty_and_malformed_logs_are_unavailable(self):
        self.assertEqual(self.reader.read_status()["state"], "unavailable")
        for content in ("", "private input with no timestamp\n", "2026-99-99 99:99:99,123 ERROR secret\n"):
            with self.subTest(content=content):
                self.write(content)
                result = self.reader.read_status()
                self.assert_shape(result)
                self.assertEqual(result["state"], "unavailable")
                self.assertIsNone(result["time"])

    def test_no_errors_explicitly_does_not_claim_process_is_running(self):
        self.write(line("INFO", "전역 키보드 입력 기록 시작") + line("INFO", "프로그램 종료 코드: 0", 1))
        result = self.reader.read_status()
        self.assertEqual(result["state"], "no_errors")
        self.assertIn("실제 실행 상태는 확인되지 않았습니다", result["message"])
        self.assertEqual(result["time"], "2026-12-29 10:20:01,123")

    def test_warning_survives_zero_exit_and_is_never_returned_raw(self):
        secret = "PRIVATE_INPUT_ACCOUNT_AND_EXCEPTION_59"
        self.write(line("WARNING", f"DB 저장 실패: {secret}") + line("INFO", "프로그램 종료 코드: 0", 1))
        result = self.reader.read_status()
        self.assertEqual(result["state"], "warning")
        self.assertEqual(result["code"], "DB_SAVE_FAILED")
        self.assertEqual(result["time"], "2026-12-29 10:20:00,123")
        self.assertNotIn(secret, json.dumps(result))

    def test_error_is_not_hidden_by_later_warning(self):
        self.write(line("ERROR", "종료 시 저장 실패: 입력 8자가 DB에 저장되지 않았습니다.") + line("WARNING", "DB 저장 실패: secret", 1))
        result = self.reader.read_status()
        self.assertEqual(result["state"], "error")
        self.assertEqual(result["code"], "FINAL_SAVE_FAILED")

    def test_last_error_at_same_severity_is_selected(self):
        self.write(line("ERROR", "실행 오류: first") + line("ERROR", "예상하지 못한 실행 오류: second", 1))
        self.assertEqual(self.reader.read_status()["code"], "UNEXPECTED_ERROR")

    def test_new_start_clears_old_error(self):
        self.write(line("ERROR", "실행 오류: old") + line("INFO", "전역 키보드 입력 기록 시작", 1))
        self.assertEqual(self.reader.read_status()["state"], "no_errors")

    def test_exit_one_is_error_even_when_previous_message_is_unknown(self):
        self.write(line("INFO", "unrecognized metadata") + line("INFO", "프로그램 종료 코드: 1", 1))
        result = self.reader.read_status()
        self.assertEqual(result["state"], "error")
        self.assertEqual(result["code"], "EXITED_WITH_ERROR")

    def test_exit_one_keeps_specific_error_cause(self):
        self.write(line("ERROR", "입력 기록 중지: DB 저장 3회 연속 실패") + line("INFO", "프로그램 종료 코드: 1", 1))
        self.assertEqual(self.reader.read_status()["code"], "DB_FAILURE_LIMIT_REACHED")

    def test_oversized_numeric_exit_value_is_summarized_without_integer_conversion(self):
        self.write(line("INFO", "프로그램 종료 코드: " + "9" * 10000))
        result = self.reader.read_status()
        self.assertEqual(result["state"], "error")
        self.assertEqual(result["code"], "EXITED_WITH_ERROR")
        self.assertLess(len(json.dumps(result)), 1000)

    def test_known_writer_errors_have_fixed_codes(self):
        cases = {
            "종료 시 저장 실패: 입력 99자가 DB에 저장되지 않았습니다.": "FINAL_SAVE_FAILED",
            "입력 기록 중지: 미저장 입력 보관 한도 초과": "BUFFER_LIMIT_REACHED",
            "입력 기록 중지: 미저장 입력 큐 한도 초과": "BUFFER_LIMIT_REACHED",
            "입력 기록 중지: DB 저장 3회 연속 실패": "DB_FAILURE_LIMIT_REACHED",
            "실행 오류: private-value": "STARTUP_FAILED",
            "예상하지 못한 실행 오류: private-value": "UNEXPECTED_ERROR",
            "저장 경로와 폴더 쓰기 권한을 확인하세요: private-value": "STORAGE_ACCESS_FAILED",
        }
        for message, code in cases.items():
            with self.subTest(code=code):
                self.write(line("ERROR", message))
                result = self.reader.read_status()
                self.assertEqual(result["code"], code)
                self.assertEqual(result["state"], "error")
                self.assertNotIn("private-value", json.dumps(result))

    def test_unknown_warning_error_and_critical_are_generic_and_sanitized(self):
        secret = '<script>PRIVATE_ACCOUNT_92</script> C:\\private\\input.db\r hidden-exception'
        for level, state, code in (
            ("WARNING", "warning", "RECORDED_WARNING"),
            ("ERROR", "error", "RECORDED_ERROR"),
            ("CRITICAL", "error", "RECORDED_ERROR"),
        ):
            with self.subTest(level=level):
                self.write(line(level, secret))
                result = self.reader.read_status()
                self.assert_shape(result)
                self.assertEqual((result["state"], result["code"]), (state, code))
                self.assertNotIn("PRIVATE_ACCOUNT", json.dumps(result))
                self.assertNotIn("<script>", json.dumps(result))
                self.assertNotIn("input.db", json.dumps(result))

    def test_rotation_retains_error_with_informational_current_log(self):
        self.write(line("ERROR", "실행 오류: previous"), previous=True)
        self.write(line("INFO", "프로그램 종료 코드: 0", 1))
        self.assertEqual(self.reader.read_status()["code"], "STARTUP_FAILED")

    def test_rotation_new_start_resets_previous_error(self):
        self.write(line("ERROR", "실행 오류: previous"), previous=True)
        self.write(line("INFO", "전역 키보드 입력 기록 시작", 1))
        self.assertEqual(self.reader.read_status()["state"], "no_errors")

    def test_truncation_and_later_absence_recovery_do_not_cache_old_error(self):
        self.write(line("ERROR", "실행 오류: old"))
        self.assertEqual(self.reader.read_status()["state"], "error")
        self.write(line("INFO", "전역 키보드 입력 기록 시작", 1))
        self.assertEqual(self.reader.read_status()["state"], "no_errors")
        self.path.unlink()
        self.assertEqual(self.reader.read_status()["state"], "unavailable")
        self.write(line("WARNING", "DB 저장 실패: new", 2))
        self.assertEqual(self.reader.read_status()["state"], "warning")

    def test_stale_rotated_error_does_not_substitute_for_missing_current_log(self):
        self.write(line("ERROR", "실행 오류: stale"), previous=True)
        self.assertEqual(self.reader.read_status()["state"], "unavailable")

    def test_incomplete_tail_and_partial_utf8_are_not_parsed_as_records(self):
        complete = line("INFO", "전역 키보드 입력 기록 시작").encode("utf-8")
        incomplete = line("ERROR", "실행 오류: 아직 쓰는 중", 1).encode("utf-8")[:-2]
        self.path.write_bytes(complete + incomplete)
        self.assertEqual(self.reader.read_status()["state"], "no_errors")
        self.path.write_bytes(complete + b"\xff\xfe\n" + line("ERROR", "safe", 2).encode("utf-8"))
        self.assertEqual(self.reader.read_status()["state"], "error")

    def test_crlf_is_supported(self):
        self.write(line("WARNING", "DB 저장 실패: test").replace("\n", "\r\n"))
        self.assertEqual(self.reader.read_status()["code"], "DB_SAVE_FAILED")

    def test_each_file_reads_at_most_tail_limit_and_only_current_and_one_backup(self):
        old_error = line("ERROR", "실행 오류: outside tail").encode("utf-8")
        body = old_error + b"x" * (MAX_TAIL_BYTES + 100) + b"\n" + line("INFO", "metadata", 1).encode("utf-8")
        reads = []
        opened = []

        class BoundedStream(io.BytesIO):
            def read(self, size=-1):
                reads.append(size)
                if size < 0 or size > MAX_TAIL_BYTES:
                    raise AssertionError("Unbounded log read")
                return super().read(size)

        def fake_open(path, mode):
            opened.append((path, mode))
            return BoundedStream(body)

        with patch.object(Path, "open", fake_open):
            result = self.reader.read_status()
        self.assertEqual(result["state"], "no_errors")
        self.assertEqual({path for path, mode in opened}, {self.path, self.previous})
        self.assertTrue(all(mode == "rb" for path, mode in opened))
        self.assertEqual(len(reads), 2)
        self.assertTrue(all(size <= MAX_TAIL_BYTES for size in reads))

    def test_permission_failures_are_unavailable_and_never_expose_paths(self):
        self.write(line("INFO", "metadata"))
        with patch.object(Path, "open", side_effect=PermissionError("PRIVATE_USER_PATH_52")):
            result = self.reader.read_status()
        self.assertEqual(result["state"], "unavailable")
        self.assertNotIn("PRIVATE_USER_PATH", json.dumps(result))

    def test_unreadable_rotated_file_does_not_claim_no_errors(self):
        self.write(line("INFO", "metadata"))
        original_open = Path.open

        def selective_open(path, *args, **kwargs):
            if path == self.previous:
                raise PermissionError("private rotated path")
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", selective_open):
            self.assertEqual(self.reader.read_status()["state"], "unavailable")

    def test_default_path_uses_localappdata_and_home_fallback(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.directory)}):
            self.assertEqual(default_log_path(), self.directory / "OneClickKeylogger" / "keylogger.log")
        with patch.dict(os.environ, clear=True), patch.object(Path, "home", return_value=self.directory):
            self.assertEqual(default_log_path(), self.directory / "AppData" / "Local" / "OneClickKeylogger" / "keylogger.log")


if __name__ == "__main__":
    unittest.main()
