"""Safety regressions using synthetic keys, mock listeners, and temporary DBs only."""

import importlib.util
import io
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

    def __init__(self, connection, *, failures=(), before_write=None):
        self.connection = connection
        self.failures = list(failures)
        self.before_write = before_write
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
                raise sqlite3.OperationalError("synthetic write failure")
        return self.connection.execute(sql, parameters)

    def close(self):
        self.closed = True
        self.connection.close()


class KeyLoggerSafetyTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        output_patch = mock.patch("sys.stdout", self.output)
        output_patch.start()
        self.addCleanup(output_patch.stop)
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


if __name__ == "__main__":
    unittest.main()
