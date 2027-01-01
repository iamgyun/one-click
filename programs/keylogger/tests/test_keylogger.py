"""Safety regressions using synthetic keys, mock listeners, and temporary DBs only."""

import importlib.util
import io
import logging
import os
import queue
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from enum import Enum
from pathlib import Path
from unittest import mock


SOURCE = Path(__file__).resolve().parents[1] / "keylogger.py"


class FakeKeyCode:
    def __init__(self, char):
        self.char = char

    def __str__(self):
        return "[synthetic-key]"


class FakeKey(Enum):
    space = "space"
    enter = "enter"
    tab = "tab"
    backspace = "backspace"
    esc = "esc"
    shift = "shift"


def forbidden_listener(*args, **kwargs):
    raise AssertionError("Tests must inject a mock listener; real capture is forbidden")


def load_subject():
    keyboard = types.ModuleType("pynput.keyboard")
    keyboard.KeyCode = FakeKeyCode
    keyboard.Key = FakeKey
    keyboard.Listener = forbidden_listener
    pynput = types.ModuleType("pynput")
    pynput.keyboard = keyboard
    spec = importlib.util.spec_from_file_location("keylogger_safety_test_subject", SOURCE)
    subject = importlib.util.module_from_spec(spec)
    # Restore every previous sys.modules entry as soon as importing finishes.
    with mock.patch.dict(
        sys.modules,
        {"pynput": pynput, "pynput.keyboard": keyboard, spec.name: subject},
    ):
        spec.loader.exec_module(subject)
    return subject


class MockListener:
    def __init__(self, on_press, *, initial, alive_checks):
        self.on_press = on_press
        self.initial = initial
        self.alive_checks = alive_checks
        self.checks = 0
        self.lifecycle = []
        self.alive = False

    def start(self):
        self.lifecycle.append("start")
        self.alive = True
        for key in self.initial:
            if self.on_press(key) is False:
                self.alive = False
                break

    def is_alive(self):
        self.checks += 1
        if self.checks > self.alive_checks:
            self.alive = False
        return self.alive

    def stop(self):
        self.lifecycle.append("stop")
        self.alive = False

    def join(self):
        self.lifecycle.append("join")


class ListenerFactory:
    def __init__(self, text="", *, alive_checks=12):
        self.initial = [FakeKeyCode(char) for char in text]
        self.alive_checks = alive_checks
        self.instance = None

    def __call__(self, *, on_press, suppress):
        if suppress is not False:
            raise AssertionError("Input must not be suppressed")
        self.instance = MockListener(
            on_press, initial=self.initial, alive_checks=self.alive_checks
        )
        return self.instance


class ControlledConnection:
    """Delegate to SQLite, optionally failing only the synthetic append operation."""

    def __init__(
        self, connection, *, failures=(), before_write=None, failure_message="synthetic write failure"
    ):
        self.connection = connection
        self.failures = list(failures)
        self.before_write = before_write
        self.failure_message = failure_message
        self.write_attempts = 0
        self.closed = False

    def __enter__(self):
        self.connection.__enter__()
        return self

    def __exit__(self, *args):
        return self.connection.__exit__(*args)

    def execute(self, sql, parameters=()):
        if sql.lstrip().upper().startswith("INSERT INTO KEYLOGGER"):
            self.write_attempts += 1
            if self.before_write is not None:
                self.before_write()
            if self.failures and self.failures.pop(0):
                raise sqlite3.OperationalError(self.failure_message)
        return self.connection.execute(sql, parameters)

    def close(self):
        self.closed = True
        self.connection.close()


class FailingLogStream:
    """Inject an I/O failure while retaining the real temporary file lifecycle."""

    def __init__(self, stream, operation):
        self.stream = stream
        self.operation = operation

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def write(self, text):
        if self.operation == "write":
            raise OSError("SYNTHETIC_PRIVATE_LOG_WRITE_ERROR")
        return self.stream.write(text)

    def flush(self):
        if self.operation == "flush":
            raise OSError("SYNTHETIC_PRIVATE_LOG_FLUSH_ERROR")
        return self.stream.flush()

    def close(self):
        self.stream.close()
        if self.operation == "close":
            raise OSError("SYNTHETIC_PRIVATE_LOG_CLOSE_ERROR")


class KeyLoggerSafetyTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        output_patch = mock.patch("sys.stdout", self.output)
        output_patch.start()
        self.addCleanup(output_patch.stop)
        process_logger = logging.getLogger("one_click.keylogger")
        logger_state = (
            list(process_logger.handlers),
            process_logger.level,
            process_logger.propagate,
            process_logger.disabled,
        )
        self.addCleanup(self.restore_logger, process_logger, logger_state)
        self.subject = load_subject()
        self.directory = tempfile.TemporaryDirectory(prefix="keylogger-safety-test-")
        self.addCleanup(self.directory.cleanup)
        self.db_path = Path(self.directory.name) / "synthetic.sqlite3"
        self.subject.DB_PATH = self.db_path
        self.subject.RECORD_ID = "synthetic-participant"
        self.connection = sqlite3.connect(
            self.db_path, timeout=0.02, check_same_thread=False
        )
        self.addCleanup(self.connection.close)
        with self.connection:
            self.connection.execute(
                "CREATE TABLE keylogger ("
                "id TEXT PRIMARY KEY NOT NULL, content TEXT NOT NULL DEFAULT '')"
            )

    @staticmethod
    def restore_logger(logger, state):
        handlers, level, propagate, disabled = state
        for handler in list(logger.handlers):
            if handler not in handlers:
                logger.removeHandler(handler)
                handler.close()
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate
        logger.disabled = disabled

    def logger(self, connection=None, **kwargs):
        kwargs.setdefault("listener_factory", forbidden_listener)
        kwargs.setdefault("save_interval", 0)
        return self.subject.KeyLogger(
            self.connection if connection is None else connection, **kwargs
        )

    def type_text(self, logger, text):
        for char in text:
            self.assertIsNot(logger.on_press(FakeKeyCode(char)), False)

    def saved(self):
        row = self.connection.execute(
            "SELECT content FROM keylogger WHERE id = ?",
            (self.subject.RECORD_ID,),
        ).fetchone()
        return "" if row is None else row[0]

    def assert_empty_budget(self, logger):
        self.assertEqual(logger.buffered_events, 0)
        self.assertEqual(logger.buffered_chars, 0)

    def test_accumulates_and_preserves_existing_rows(self):
        with self.connection:
            self.connection.execute(
                "INSERT INTO keylogger VALUES (?, ?)",
                (self.subject.RECORD_ID, "existing:"),
            )
            self.connection.execute("INSERT INTO keylogger VALUES ('other', 'unchanged')")
        logger = self.logger()
        self.type_text(logger, "abc")
        self.assertTrue(logger.save_pending())
        self.type_text(logger, "de")
        self.assertTrue(logger.save_pending())
        self.assertEqual(self.saved(), "existing:abcde")
        self.assertEqual(
            self.connection.execute("SELECT content FROM keylogger WHERE id='other'").fetchone(),
            ("unchanged",),
        )
        self.assert_empty_budget(logger)

    def test_existing_special_key_encoding_is_preserved(self):
        logger = self.logger()
        for key in (FakeKey.space, FakeKey.enter, FakeKey.tab, FakeKey.backspace, FakeKey.esc):
            self.assertIsNot(logger.on_press(key), False)
        self.assertTrue(logger.save_pending())
        self.assertEqual(self.saved(), " \n\t[BACKSPACE][ESC]")
        self.assert_empty_budget(logger)

    def test_transient_failures_preserve_order_without_duplicates(self):
        connection = ControlledConnection(self.connection, failures=[True, True, False])
        logger = self.logger(connection)
        self.type_text(logger, "a")
        self.assertFalse(logger.save_pending())
        self.assertEqual(logger.consecutive_failures, 1)
        self.type_text(logger, "b")
        self.assertFalse(logger.save_pending())
        self.assertEqual(logger.consecutive_failures, 2)
        self.type_text(logger, "c")
        self.assertTrue(logger.save_pending())
        self.assertEqual(self.saved(), "abc")
        self.assertEqual(logger.consecutive_failures, 0)
        self.assertIsNone(logger.failure_reason)
        self.assertFalse(logger.stop_event.is_set())
        self.assert_empty_budget(logger)
        self.assertTrue(logger.save_pending())
        self.assertEqual(connection.write_attempts, 3)

    def test_event_limit_counts_pending_and_queued_input_together(self):
        connection = ControlledConnection(self.connection, failures=[True, False])
        logger = self.logger(connection, max_buffered_events=2, max_buffered_chars=100)
        self.assertIsInstance(logger.events, queue.Queue)
        self.type_text(logger, "a")
        self.assertFalse(logger.save_pending())
        self.type_text(logger, "b")
        self.assertEqual(logger.buffered_events, 2)
        self.assertIs(logger.on_press(FakeKeyCode("c")), False)
        self.assertTrue(logger.stop_event.is_set())
        self.assertIsNotNone(logger.failure_reason)
        self.assertEqual(logger.buffered_events, 2)
        self.assertTrue(logger.save_pending())
        self.assertEqual(self.saved(), "ab")
        self.assert_empty_budget(logger)

    def test_character_limit_counts_pending_and_queued_input_together(self):
        connection = ControlledConnection(self.connection, failures=[True, False])
        logger = self.logger(connection, max_buffered_events=10, max_buffered_chars=3)
        self.type_text(logger, "a")
        self.assertFalse(logger.save_pending())
        self.type_text(logger, "bc")
        self.assertEqual(logger.buffered_chars, 3)
        self.assertIs(logger.on_press(FakeKeyCode("d")), False)
        self.assertTrue(logger.stop_event.is_set())
        self.assertEqual(logger.buffered_chars, 3)
        self.assertTrue(logger.save_pending())
        self.assertEqual(self.saved(), "abc")

    def test_single_encoded_key_cannot_exceed_character_budget(self):
        logger = self.logger(max_buffered_events=100, max_buffered_chars=5)
        self.assertIs(logger.on_press(FakeKey.backspace), False)
        self.assertTrue(logger.stop_event.is_set())
        self.assertIsNotNone(logger.failure_reason)
        self.assert_empty_budget(logger)

    def test_successful_commit_releases_budget_for_later_input(self):
        logger = self.logger(max_buffered_events=2, max_buffered_chars=2)
        self.type_text(logger, "ab")
        self.assertTrue(logger.save_pending())
        self.assert_empty_budget(logger)
        self.type_text(logger, "cd")
        self.assertTrue(logger.save_pending())
        self.assert_empty_budget(logger)
        self.assertEqual(self.saved(), "abcd")
        self.assertFalse(logger.stop_event.is_set())

    def test_callbacks_after_stop_collect_nothing(self):
        factory = ListenerFactory(alive_checks=0)
        logger = self.logger(listener_factory=factory)
        self.assertEqual(logger.run(), 0)
        self.assertTrue(logger.stop_event.is_set())
        self.assertIs(logger.on_press(FakeKeyCode("x")), False)
        self.assertIs(logger.on_press(FakeKey.enter), False)
        self.assert_empty_budget(logger)
        self.assertTrue(logger.save_pending())
        self.assertEqual(self.saved(), "")

    def test_stop_signal_immediately_rejects_new_callbacks(self):
        logger = self.logger()
        logger.stop_event.set()
        self.assertIs(logger.on_press(FakeKeyCode("x")), False)
        self.assert_empty_budget(logger)

    def test_inflight_write_still_counts_toward_buffer_budget(self):
        write_started = threading.Event()
        release_write = threading.Event()
        outcomes = {}

        def block_write():
            write_started.set()
            if not release_write.wait(3):
                raise AssertionError("Test failed to release synthetic SQLite write")

        connection = ControlledConnection(self.connection, before_write=block_write)
        logger = self.logger(connection, max_buffered_events=2, max_buffered_chars=2)
        self.type_text(logger, "ab")

        def save():
            try:
                outcomes["save"] = logger.save_pending()
            except BaseException as exc:
                outcomes["save_error"] = exc

        def callback():
            try:
                outcomes["callback"] = logger.on_press(FakeKeyCode("c"))
                outcomes["budget_during_write"] = (logger.buffered_events, logger.buffered_chars)
            except BaseException as exc:
                outcomes["callback_error"] = exc

        saving = threading.Thread(target=save, daemon=True)
        incoming = threading.Thread(target=callback, daemon=True)
        saving.start()
        try:
            self.assertTrue(write_started.wait(1), "SQLite write did not begin")
            incoming.start()
            incoming.join(1)
            callback_finished_before_commit = not incoming.is_alive()
        finally:
            release_write.set()
            saving.join(2)
            if incoming.ident is not None:
                incoming.join(2)
        self.assertFalse(saving.is_alive())
        self.assertFalse(incoming.is_alive())
        self.assertNotIn("save_error", outcomes)
        self.assertNotIn("callback_error", outcomes)
        self.assertTrue(callback_finished_before_commit, "Callback blocked behind a DB write")
        self.assertIs(outcomes["callback"], False)
        self.assertEqual(outcomes["budget_during_write"], (2, 2))
        self.assertTrue(outcomes["save"])
        self.assertEqual(self.saved(), "ab")
        self.assertTrue(logger.stop_event.is_set())
        self.assert_empty_budget(logger)

    def test_real_sqlite_exclusive_lock_recovers_without_duplicate_input(self):
        locker = sqlite3.connect(self.db_path, timeout=0.02)
        self.addCleanup(locker.close)
        logger = self.logger()
        locker.execute("BEGIN EXCLUSIVE")
        try:
            self.type_text(logger, "a")
            self.assertFalse(logger.save_pending())
            self.assertEqual(logger.consecutive_failures, 1)
            self.type_text(logger, "b")
            self.assertEqual(logger.buffered_events, 2)
        finally:
            locker.rollback()
        self.assertTrue(logger.save_pending())
        self.assertEqual(self.saved(), "ab")
        self.assertEqual(logger.consecutive_failures, 0)
        self.assert_empty_budget(logger)

    def test_sqlite_commit_failure_keeps_budget_and_rolls_back_before_retry(self):
        reader = sqlite3.connect(self.db_path, timeout=0.02)
        self.addCleanup(reader.close)
        statements = []
        self.connection.set_trace_callback(statements.append)
        logger = self.logger()
        # A shared read lock permits INSERT but prevents the writer's COMMIT.
        reader.execute("BEGIN")
        reader.execute("SELECT id FROM keylogger").fetchall()
        try:
            self.type_text(logger, "ab")
            self.assertFalse(logger.save_pending())
            self.assertIn("COMMIT", statements)
            self.assertIn("ROLLBACK", statements)
            self.assertEqual(logger.buffered_events, 2)
            self.assertEqual(logger.buffered_chars, 2)
            self.assertEqual(logger.consecutive_failures, 1)
        finally:
            reader.rollback()
            self.connection.set_trace_callback(None)
        self.assertEqual(self.saved(), "")
        self.assertTrue(logger.save_pending())
        self.assertEqual(self.saved(), "ab")
        self.assert_empty_budget(logger)

    def test_three_failures_stop_join_then_try_exactly_one_final_flush(self):
        factory = ListenerFactory("x")
        observations = []
        connection = ControlledConnection(
            self.connection,
            failures=[True] * 20,
            before_write=lambda: observations.append(tuple(factory.instance.lifecycle)),
        )
        logger = self.logger(connection, listener_factory=factory, max_save_failures=3)
        self.assertEqual(logger.run(), 1)
        self.assertEqual(connection.write_attempts, 4)
        self.assertEqual(factory.instance.lifecycle, ["start", "stop", "join"])
        self.assertEqual(observations[:3], [("start",)] * 3)
        self.assertEqual(observations[3], ("start", "stop", "join"))
        self.assertTrue(logger.stop_event.is_set())
        self.assertIsNotNone(logger.failure_reason)
        self.assertEqual(logger.buffered_events, 1)
        self.assertIs(logger.on_press(FakeKeyCode("after-stop")), False)
        self.assertEqual(logger.buffered_events, 1)

    def test_final_flush_recovery_does_not_erase_failure_exit(self):
        factory = ListenerFactory("x")
        connection = ControlledConnection(self.connection, failures=[True, True, True, False])
        logger = self.logger(connection, listener_factory=factory, max_save_failures=3)
        self.assertEqual(logger.run(), 1)
        self.assertEqual(connection.write_attempts, 4)
        self.assertEqual(self.saved(), "x")
        self.assertIsNotNone(logger.failure_reason)
        self.assertTrue(logger.stop_event.is_set())
        self.assert_empty_budget(logger)

    def test_overflow_remains_failure_even_when_final_flush_succeeds(self):
        factory = ListenerFactory("abc")
        logger = self.logger(
            listener_factory=factory, max_buffered_events=2, max_buffered_chars=100
        )
        self.assertEqual(logger.run(), 1)
        self.assertEqual(self.saved(), "ab")
        self.assertEqual(factory.instance.lifecycle, ["start", "stop", "join"])
        self.assertTrue(logger.stop_event.is_set())
        self.assert_empty_budget(logger)

    def test_normal_listener_end_performs_final_flush_and_returns_zero(self):
        factory = ListenerFactory("final", alive_checks=0)
        logger = self.logger(listener_factory=factory)
        self.assertEqual(logger.run(), 0)
        self.assertEqual(self.saved(), "final")
        self.assertEqual(factory.instance.lifecycle, ["start", "stop", "join"])
        self.assert_empty_budget(logger)

    def test_main_returns_one_if_final_flush_fails_and_uses_only_temp_database(self):
        real_connect = sqlite3.connect
        factory = ListenerFactory("unsaved", alive_checks=0)
        opened = []

        def connect_temp_only(path, *args, **kwargs):
            self.assertEqual(Path(path).resolve(), self.db_path.resolve())
            connection = ControlledConnection(real_connect(path, *args, **kwargs), failures=[True])
            opened.append(connection)
            return connection

        with mock.patch.object(self.subject.sqlite3, "connect", side_effect=connect_temp_only):
            with mock.patch.object(self.subject.keyboard, "Listener", factory):
                self.assertEqual(self.subject.main(), 1)
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].closed)
        self.assertEqual(opened[0].write_attempts, 1)
        self.assertEqual(factory.instance.lifecycle, ["start", "stop", "join"])
        self.assertEqual(self.saved(), "")

    def test_background_runs_without_standard_streams_and_omits_input_and_account(self):
        secret = "SYNTHETIC_PRIVATE_KEY_INPUT_83"
        self.subject.RECORD_ID = "SYNTHETIC_WINDOWS_ACCOUNT_26"
        factory = ListenerFactory(secret, alive_checks=0)
        log_path = Path(self.directory.name) / "logs" / "keylogger.log"
        real_handler_factory = self.subject.DiagnosticFileHandler
        created_handlers = []

        def capture_handler(*args, **kwargs):
            handler = real_handler_factory(*args, **kwargs)
            created_handlers.append(handler)
            return handler

        with mock.patch.object(self.subject.keyboard, "Listener", factory):
            with mock.patch.object(self.subject, "DiagnosticFileHandler", side_effect=capture_handler):
                with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
                    result = self.subject.run_background(log_path)
        self.assertEqual(result, 0)
        self.assertEqual(self.saved(), secret)
        self.assertEqual(factory.instance.lifecycle, ["start", "stop", "join"])
        content = log_path.read_text(encoding="utf-8")
        self.assertTrue(content.strip())
        self.assertNotIn(secret, content)
        self.assertNotIn(self.subject.RECORD_ID, content)
        self.assertEqual(len(created_handlers), 1)
        self.assertIsNone(created_handlers[0].stream)
        self.assertNotIn(created_handlers[0], self.subject.LOGGER.handlers)
        self.assertFalse(self.subject.LOGGER.propagate)

    def test_background_final_save_failure_without_streams_returns_one_and_redacts_error(self):
        secret_input = "SYNTHETIC_UNSAVED_INPUT_64"
        secret_error = "SYNTHETIC_DB_EXCEPTION_DETAILS_17"
        self.subject.RECORD_ID = "SYNTHETIC_WINDOWS_ACCOUNT_91"
        factory = ListenerFactory(secret_input, alive_checks=0)
        log_path = Path(self.directory.name) / "keylogger.log"
        real_connect = sqlite3.connect
        opened = []

        def connect_temp_only(path, *args, **kwargs):
            self.assertEqual(Path(path).resolve(), self.db_path.resolve())
            connection = ControlledConnection(
                real_connect(path, *args, **kwargs),
                failures=[True],
                failure_message=secret_error,
            )
            opened.append(connection)
            return connection

        with mock.patch.object(self.subject.sqlite3, "connect", side_effect=connect_temp_only):
            with mock.patch.object(self.subject.keyboard, "Listener", factory):
                with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
                    result = self.subject.run_background(log_path)
        self.assertEqual(result, 1)
        self.assertEqual(self.saved(), "")
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].closed)
        self.assertEqual(opened[0].write_attempts, 1)
        content = log_path.read_text(encoding="utf-8")
        self.assertIn("OperationalError", content)
        for private_value in (secret_input, secret_error, self.subject.RECORD_ID):
            self.assertNotIn(private_value, content)

    def test_background_database_startup_failure_is_sanitized_without_streams(self):
        private_details = "SYNTHETIC_DB_STARTUP_DETAILS_73"
        log_path = Path(self.directory.name) / "keylogger.log"
        factory = ListenerFactory(alive_checks=0)
        with mock.patch.object(
            self.subject.sqlite3, "connect", side_effect=sqlite3.OperationalError(private_details)
        ):
            with mock.patch.object(self.subject.keyboard, "Listener", factory):
                with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
                    result = self.subject.run_background(log_path)
        self.assertEqual(result, 1)
        self.assertIsNone(factory.instance)
        content = log_path.read_text(encoding="utf-8")
        self.assertIn("OperationalError", content)
        self.assertNotIn(private_details, content)

    def test_background_logging_configuration_failure_does_not_start_main(self):
        blocking_file = Path(self.directory.name) / "not-a-directory"
        blocking_file.write_text("synthetic", encoding="utf-8")
        with mock.patch.object(self.subject, "main") as main:
            with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
                result = self.subject.run_background(blocking_file / "keylogger.log")
        self.assertEqual(result, 1)
        main.assert_not_called()

    def test_background_unexpected_error_logs_only_type_and_closes_handler(self):
        private_details = "SYNTHETIC_UNEXPECTED_EXCEPTION_DETAILS_58"
        log_path = Path(self.directory.name) / "keylogger.log"
        real_handler_factory = self.subject.DiagnosticFileHandler
        handlers = []

        def capture_handler(*args, **kwargs):
            handler = real_handler_factory(*args, **kwargs)
            handlers.append(handler)
            return handler

        with mock.patch.object(self.subject, "main", side_effect=RuntimeError(private_details)) as main:
            with mock.patch.object(self.subject, "DiagnosticFileHandler", side_effect=capture_handler):
                with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
                    result = self.subject.run_background(log_path)
        self.assertEqual(result, 1)
        main.assert_called_once_with(log_state=mock.ANY)
        content = log_path.read_text(encoding="utf-8")
        self.assertIn("RuntimeError", content)
        self.assertNotIn(private_details, content)
        self.assertNotIn("Traceback", content)
        self.assertEqual(len(handlers), 1)
        self.assertIsNone(handlers[0].stream)
        self.assertNotIn(handlers[0], self.subject.LOGGER.handlers)

    def test_background_preserves_main_exit_codes_and_logger_configuration(self):
        self.subject.LOGGER.setLevel(logging.WARNING)
        previous_handlers = list(self.subject.LOGGER.handlers)
        for exit_code in (0, 1, 7):
            with self.subTest(exit_code=exit_code):
                path = Path(self.directory.name) / f"status-{exit_code}.log"
                with mock.patch.object(self.subject, "main", return_value=exit_code) as main:
                    self.assertEqual(self.subject.run_background(path), exit_code)
                main.assert_called_once_with(log_state=mock.ANY)
                self.assertEqual(self.subject.LOGGER.level, logging.WARNING)
                self.assertEqual(self.subject.LOGGER.handlers, previous_handlers)

    def test_background_rotates_at_256_kib_with_only_one_backup(self):
        log_path = Path(self.directory.name) / "keylogger.log"

        def emit_synthetic_statuses(**kwargs):
            for index in range(700):
                self.subject.LOGGER.info("synthetic-status-%04d %s", index, "x" * 1000)
            return 0

        with mock.patch.object(self.subject, "main", side_effect=emit_synthetic_statuses):
            self.assertEqual(self.subject.run_background(log_path), 0)
        files = sorted(log_path.parent.glob("keylogger.log*"))
        self.assertEqual([path.name for path in files], ["keylogger.log", "keylogger.log.1"])
        for path in files:
            self.assertGreater(path.stat().st_size, 0)
            self.assertLessEqual(path.stat().st_size, 256 * 1024)
            path.read_text(encoding="utf-8")
        self.assertIn("synthetic-status-0699", log_path.read_text(encoding="utf-8"))

    def test_background_default_log_location_uses_temporary_localappdata(self):
        local_data = Path(self.directory.name) / "local-app-data"
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local_data)}):
            with mock.patch.object(self.subject, "main", return_value=0):
                self.assertEqual(self.subject.run_background(), 0)
        expected = local_data / "OneClickKeylogger" / "keylogger.log"
        self.assertTrue(expected.is_file())
        self.assertTrue(expected.read_text(encoding="utf-8").strip())

    def assert_runtime_log_failure_stops_collection(self, operation):
        log_path = Path(self.directory.name) / "keylogger.log"
        handlers = []
        real_handler_factory = self.subject.DiagnosticFileHandler
        real_connect = sqlite3.connect
        connections = []
        factory = ListenerFactory("synthetic-pending", alive_checks=100)
        errors = io.StringIO()

        def capture_handler(*args, **kwargs):
            handler = real_handler_factory(*args, **kwargs)
            handlers.append(handler)
            return handler

        def fail_runtime_log():
            if connections[0].write_attempts != 1:
                return
            handler = handlers[0]
            if operation == "rotation":
                # A directory at the backup path makes actual rollover fail.
                backup = Path(str(log_path) + ".1")
                backup.mkdir()
                (backup / "keep.txt").write_text("synthetic", encoding="utf-8")
                handler.maxBytes = 1
            else:
                handler.stream = FailingLogStream(handler.stream, operation)

        def connect_temp_only(path, *args, **kwargs):
            self.assertEqual(Path(path).resolve(), self.db_path.resolve())
            connection = ControlledConnection(
                real_connect(path, *args, **kwargs), failures=[True, False],
                before_write=fail_runtime_log,
            )
            connections.append(connection)
            return connection

        with mock.patch.object(self.subject, "DiagnosticFileHandler", side_effect=capture_handler):
            with mock.patch.object(self.subject.sqlite3, "connect", side_effect=connect_temp_only):
                with mock.patch.object(self.subject.keyboard, "Listener", factory):
                    with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", errors):
                        result = self.subject.run_background(log_path)

        self.assertEqual(result, 1)
        self.assertTrue(handlers[0].log_state.failed.is_set())
        self.assertTrue(handlers[0].log_state.stop_event.is_set())
        self.assertEqual(factory.instance.lifecycle, ["start", "stop", "join"])
        self.assertIs(factory.instance.on_press(FakeKeyCode("after-stop")), False)
        self.assertEqual(connections[0].write_attempts, 2)
        self.assertTrue(connections[0].closed)
        self.assertEqual(self.saved(), "synthetic-pending")
        self.assertIsNone(handlers[0].stream)
        self.assertNotIn(handlers[0], self.subject.LOGGER.handlers)
        self.assertEqual(errors.getvalue(), "")

    def test_runtime_log_write_failure_stops_and_final_saves_once(self):
        self.assert_runtime_log_failure_stops_collection("write")

    def test_runtime_log_flush_failure_stops_and_final_saves_once(self):
        self.assert_runtime_log_failure_stops_collection("flush")

    def test_runtime_log_rotation_failure_stops_and_final_saves_once(self):
        self.assert_runtime_log_failure_stops_collection("rotation")

    def test_first_log_write_failure_prevents_listener_start_without_streams(self):
        log_path = Path(self.directory.name) / "keylogger.log"
        factory = ListenerFactory("must-not-collect", alive_checks=100)
        real_handler_factory = self.subject.DiagnosticFileHandler
        handlers = []

        def failing_handler(*args, **kwargs):
            handler = real_handler_factory(*args, **kwargs)
            handler.stream = FailingLogStream(handler.stream, "write")
            handlers.append(handler)
            return handler

        with mock.patch.object(self.subject, "DiagnosticFileHandler", side_effect=failing_handler):
            with mock.patch.object(self.subject.keyboard, "Listener", factory):
                with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
                    result = self.subject.run_background(log_path)
        self.assertEqual(result, 1)
        self.assertEqual(factory.instance.lifecycle, [])
        self.assertEqual(self.saved(), "")
        self.assertIsNone(handlers[0].stream)

    def test_log_failure_wakes_wait_and_rejects_callbacks_before_cleanup(self):
        state = self.subject.DiagnosticLogState()
        logger = self.logger(log_state=state)
        self.type_text(logger, "before-failure")
        state.fail()
        self.assertTrue(logger.stop_event.wait(0))
        self.assertIs(logger.on_press(FakeKeyCode("after-failure")), False)
        self.assertTrue(logger.save_pending())
        self.assertEqual(self.saved(), "before-failure")

    def test_log_failure_cannot_overtake_callback_between_check_and_enqueue(self):
        state = self.subject.DiagnosticLogState()
        logger = self.logger(log_state=state)
        at_enqueue = threading.Event()
        release_callback = threading.Event()
        failure_started = threading.Event()
        failure_finished = threading.Event()
        outcomes = {}
        original_put = logger.events.put_nowait

        def paused_put(value):
            at_enqueue.set()
            if not release_callback.wait(3):
                raise AssertionError("Test failed to release the synthetic callback")
            outcomes["failure_when_enqueued"] = state.failed.is_set()
            original_put(value)

        def callback():
            try:
                outcomes["callback"] = logger.on_press(FakeKeyCode("before"))
            except BaseException as exc:
                outcomes["callback_error"] = exc

        def fail():
            failure_started.set()
            state.fail()
            failure_finished.set()

        incoming = threading.Thread(target=callback, daemon=True)
        failing = threading.Thread(target=fail, daemon=True)
        with mock.patch.object(logger.events, "put_nowait", side_effect=paused_put):
            incoming.start()
            try:
                self.assertTrue(at_enqueue.wait(1), "Callback did not reach enqueue")
                failing.start()
                self.assertTrue(failure_started.wait(1))
                # The in-progress acceptance must finish before failure commits.
                self.assertFalse(failure_finished.wait(0.1))
            finally:
                release_callback.set()
                incoming.join(2)
                if failing.ident is not None:
                    failing.join(2)
        self.assertFalse(incoming.is_alive())
        self.assertFalse(failing.is_alive())
        self.assertNotIn("callback_error", outcomes)
        self.assertIsNone(outcomes["callback"])
        self.assertFalse(outcomes["failure_when_enqueued"])
        self.assertTrue(failure_finished.is_set())
        self.assertIs(logger.on_press(FakeKeyCode("after")), False)
        self.assertEqual(logger.buffered_events, 1)
        self.assertTrue(logger.save_pending())
        self.assertEqual(self.saved(), "before")

    def test_log_failure_on_final_status_cannot_report_success(self):
        log_path = Path(self.directory.name) / "keylogger.log"
        real_handler_factory = self.subject.DiagnosticFileHandler
        handlers = []

        def capture_handler(*args, **kwargs):
            handler = real_handler_factory(*args, **kwargs)
            handlers.append(handler)
            return handler

        def finish_successfully(**kwargs):
            handlers[0].stream = FailingLogStream(handlers[0].stream, "write")
            return 0

        with mock.patch.object(self.subject, "DiagnosticFileHandler", side_effect=capture_handler):
            with mock.patch.object(self.subject, "main", side_effect=finish_successfully):
                with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
                    self.assertEqual(self.subject.run_background(log_path), 1)
        self.assertIsNone(handlers[0].stream)

    def test_log_close_failure_returns_failure_and_preserves_nonzero_exit(self):
        real_handler_factory = self.subject.DiagnosticFileHandler
        previous_handlers = list(self.subject.LOGGER.handlers)
        for main_code, expected in ((0, 1), (7, 7)):
            with self.subTest(main_code=main_code):
                handlers = []

                def failing_close_handler(*args, **kwargs):
                    handler = real_handler_factory(*args, **kwargs)
                    handler.stream = FailingLogStream(handler.stream, "close")
                    handlers.append(handler)
                    return handler

                with mock.patch.object(self.subject, "DiagnosticFileHandler", side_effect=failing_close_handler):
                    with mock.patch.object(self.subject, "main", return_value=main_code):
                        with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
                            result = self.subject.run_background(Path(self.directory.name) / f"close-{main_code}.log")
                self.assertEqual(result, expected)
                self.assertTrue(handlers[0].log_state.failed.is_set())
                self.assertIsNone(handlers[0].stream)
                self.assertEqual(self.subject.LOGGER.handlers, previous_handlers)

    def test_failed_handler_does_not_retry_or_emit_stderr(self):
        state = self.subject.DiagnosticLogState()
        handler = self.subject.DiagnosticFileHandler(
            Path(self.directory.name) / "keylogger.log", log_state=state,
        )
        self.addCleanup(handler.close)
        errors = io.StringIO()
        record = logging.LogRecord("synthetic", logging.ERROR, __file__, 1, "private-synthetic", (), None)
        with mock.patch.object(handler.stream, "write", side_effect=OSError("private-error")) as write:
            with mock.patch.object(sys, "stderr", errors):
                handler.emit(record)
                handler.emit(record)
                handler.emit(record)
            write.assert_called_once()
        self.assertTrue(state.failed.is_set())
        self.assertEqual(errors.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
