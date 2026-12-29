"""Host-agent tests use fakes; they never call VMware or touch a real VM."""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

MODULE_PATH = Path(__file__).resolve().parents[1] / "agent.py"
SPEC = importlib.util.spec_from_file_location("oneclick_host_agent", MODULE_PATH)
assert SPEC and SPEC.loader
agent_module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = agent_module
SPEC.loader.exec_module(agent_module)


class FakeVmrun:
    def __init__(self):
        self.running = False
        self.snapshot_running = False
        self.calls: list[str] = []

    def is_running(self, *, timeout: float | None = None) -> bool:
        self.calls.append("list")
        return self.running

    def stop(self) -> None:
        self.calls.append("stop")
        self.running = False

    def revert(self) -> None:
        self.calls.append("revert")
        self.running = self.snapshot_running

    def start(self) -> None:
        self.calls.append("start")
        self.running = True


class FakeReadiness:
    def __init__(self, vmrun: FakeVmrun):
        self.vmrun = vmrun
        self.allow_ready = threading.Event()

    def observe(self, *, deadline: float | None = None) -> dict:
        ready = self.vmrun.running and self.allow_ready.is_set()
        return {
            "ok": True,
            "vm_running": self.vmrun.running,
            "vnc_ready": ready,
            "app_ready": ready,
            "vm_ready": ready,
        }


class FakeDrain:
    def __init__(self):
        self.allowed = True
        self.lease_ready = True

    def drained(self) -> bool:
        return self.allowed

    def preflight_blocker(self) -> str | None:
        return None if self.allowed else "VNC_CLIENTS_ACTIVE"

    def ready_for_lease(self, *, deadline: float | None = None) -> bool:
        return self.allowed and self.lease_ready

    def lease_blocker(self, *, deadline: float | None = None) -> str | None:
        return None if self.ready_for_lease(deadline=deadline) else "READY_TIMEOUT"

    def listening(self, *, deadline: float | None = None) -> bool:
        return self.allowed


class AgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        vmrun_path = root / "vmrun.exe"
        vmx_path = root / "demo.vmx"
        vmrun_path.touch()
        vmx_path.touch()
        self.config = agent_module.Config(
            vmrun_path=vmrun_path,
            vmx_path=vmx_path,
            snapshot_name="clean",
            token="a-long-private-test-token-123456789",
            bind="127.0.0.1",
            port=0,
            db_path=root / "operations.sqlite3",
            vnc_port=5901,
            ready_url="http://127.0.0.1:9999/ready",
            command_timeout=0.5,
            ready_timeout=1.0,
            poll_interval=0.01,
        )
        self.vmrun = FakeVmrun()
        self.readiness = FakeReadiness(self.vmrun)
        self.drain = FakeDrain()
        self.agent = agent_module.Agent(
            self.config, self.vmrun, self.readiness, self.drain
        )
        self.addCleanup(self.agent.close)

    def test_environment_accepts_only_private_fixed_targets_and_secret_token(
        self,
    ) -> None:
        settings = {
            "VMRUN_PATH": str(self.config.vmrun_path),
            "VMX_PATH": str(self.config.vmx_path),
            "VM_SNAPSHOT_NAME": "clean",
            "HOST_AGENT_TOKEN": self.config.token,
            "HOST_AGENT_BIND": "127.0.0.1",
            "VM_READY_URL": "http://192.168.91.131:8765/ready",
        }
        with mock.patch.dict(os.environ, settings, clear=True):
            loaded = agent_module.Config.from_env()
        self.assertEqual(loaded.snapshot_name, "clean")
        self.assertEqual(loaded.ready_url, settings["VM_READY_URL"])
        self.assertNotIn(self.config.token, repr(loaded))
        self.assertNotIn(
            "test-only-secret",
            repr(replace(loaded, encryption_password="test-only-secret")),
        )
        with mock.patch.dict(
            os.environ, {**settings, "HOST_AGENT_BIND": "100.118.246.98"}, clear=True
        ):
            self.assertEqual(agent_module.Config.from_env().bind, "100.118.246.98")
        for name, value in (
            ("VM_SNAPSHOT_NAME", "claen"),
            ("HOST_AGENT_TOKEN", "x" * 31),
            ("HOST_AGENT_TOKEN", "x" * 31 + " "),
            ("HOST_AGENT_BIND", "0.0.0.0"),
            ("VM_READY_URL", "http://203.0.113.8/ready"),
            ("VM_READY_URL", "http://169.254.169.254/ready"),
            ("VM_READY_URL", "http://100.118.246.98/ready"),
            ("VM_READY_URL", "http://192.168.91.131/ready?next=http://public.example"),
            ("VMRUN_TIMEOUT_SECONDS", "nan"),
            ("VMRUN_TIMEOUT_SECONDS", "inf"),
            ("VM_READY_TIMEOUT_SECONDS", "-inf"),
            ("VM_READY_POLL_SECONDS", "nan"),
            ("VM_READY_POLL_SECONDS", "0"),
            ("HOST_AGENT_DB_PATH", "D:state\\host-agent.sqlite3"),
            ("HOST_AGENT_DB_PATH", "\\state\\host-agent.sqlite3"),
        ):
            with (
                self.subTest(name=name, value=value),
                mock.patch.dict(os.environ, {**settings, name: value}, clear=True),
                self.assertRaises(ValueError),
            ):
                agent_module.Config.from_env()

    def _wait(self, operation_id: str, status: str) -> dict:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            operation = self.agent.operation(operation_id)
            if operation["status"] == status:
                return operation
            time.sleep(0.01)
        self.fail(f"operation did not reach {status}")

    def test_relative_journal_path_keeps_operation_id_across_cwd_change(self) -> None:
        root = Path(self.temp.name)
        other_cwd = root / "other-cwd"
        other_cwd.mkdir()
        settings = {
            "VMRUN_PATH": str(self.config.vmrun_path),
            "VMX_PATH": str(self.config.vmx_path),
            "HOST_AGENT_TOKEN": self.config.token,
            "VM_READY_URL": self.config.ready_url,
            "HOST_AGENT_DB_PATH": "state/host-agent.sqlite3",
        }
        original_cwd = Path.cwd()
        try:
            with (
                mock.patch.object(agent_module, "ROOT", root),
                mock.patch.dict(os.environ, settings, clear=True),
            ):
                os.chdir(root)
                first_config = agent_module.Config.from_env()
                os.chdir(other_cwd)
                second_config = agent_module.Config.from_env()
        finally:
            os.chdir(original_cwd)
        self.assertEqual(
            first_config.db_path, (root / "state" / "host-agent.sqlite3").resolve()
        )
        self.assertEqual(second_config.db_path, first_config.db_path)

        vmrun = FakeVmrun()
        readiness = FakeReadiness(vmrun)
        readiness.allow_ready.set()
        drain = FakeDrain()
        first = agent_module.Agent(first_config, vmrun, readiness, drain)
        self.addCleanup(first.close)
        first.reset("reset_cwd_0001")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if first.operation("reset_cwd_0001")["status"] == "SUCCEEDED":
                break
            time.sleep(0.01)
        else:
            self.fail("initial operation did not succeed")
        first.close()
        second = agent_module.Agent(second_config, vmrun, readiness, drain)
        self.addCleanup(second.close)
        duplicate, status = second.reset("reset_cwd_0001")
        self.assertEqual(status, 200)
        self.assertEqual(duplicate["status"], "SUCCEEDED")
        self.assertEqual(vmrun.calls.count("revert"), 1)

    def test_reset_is_fixed_target_and_idempotent(self) -> None:
        first, code = self.agent.reset("reset_0001")
        self.assertEqual(code, 202)
        self.assertEqual(first["status"], "PENDING")
        self._wait("reset_0001", "RUNNING")

        duplicate, code = self.agent.reset("reset_0001")
        self.assertEqual(code, 200)
        self.assertEqual(duplicate["status"], "RUNNING")
        with self.assertRaises(agent_module.AgentError) as conflict:
            self.agent.reset("reset_0002")
        self.assertEqual(conflict.exception.status, 409)

        self.readiness.allow_ready.set()
        done = self._wait("reset_0001", "SUCCEEDED")
        self.assertTrue(done["ready"])
        self.assertEqual(self.vmrun.calls.count("revert"), 1)
        self.assertEqual(self.vmrun.calls.count("start"), 1)
        again, code = self.agent.reset("reset_0001")
        self.assertEqual(code, 200)
        self.assertEqual(again["status"], "SUCCEEDED")
        self.assertEqual(self.vmrun.calls.count("revert"), 1)

    def test_restarted_agent_does_not_repeat_interrupted_reset(self) -> None:
        self.agent.journal.create_or_get("reset_0003")
        self.agent.close()
        restarted = agent_module.Agent(
            self.config, self.vmrun, self.readiness, self.drain
        )
        self.addCleanup(restarted.close)
        status, code = restarted.reset("reset_0003")
        self.assertEqual(code, 200)
        self.assertEqual(status["status"], "FAILED")
        self.assertEqual(status["error"], "AGENT_RESTARTED")
        self.assertEqual(self.vmrun.calls, [])

    def test_second_agent_cannot_reset_same_vm_concurrently(self) -> None:
        with self.assertRaises(RuntimeError):
            agent_module.Agent(self.config, self.vmrun, self.readiness, self.drain)

    def test_close_waits_for_worker_before_releasing_journal_lock(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        errors: list[Exception] = []

        def blocked_is_running() -> bool:
            entered.set()
            if not release.wait(3):
                raise RuntimeError("test worker was not released")
            return False

        self.vmrun.is_running = blocked_is_running  # type: ignore[method-assign]
        self.agent.reset("reset_0010")
        self.assertTrue(entered.wait(2))

        def close_agent() -> None:
            try:
                self.agent.close()
            except Exception as exc:  # noqa: BLE001 - assert any close failure in the test thread
                errors.append(exc)
            finally:
                finished.set()

        closer = threading.Thread(target=close_agent)
        closer.start()
        try:
            self.assertFalse(
                finished.wait(0.05), "close returned while vmrun was still active"
            )
            with self.assertRaises(RuntimeError):
                agent_module.Agent(self.config, self.vmrun, self.readiness, self.drain)
        finally:
            release.set()
            closer.join(3)
        self.assertFalse(closer.is_alive())
        self.assertEqual(errors, [])
        restarted = agent_module.Agent(
            self.config, self.vmrun, self.readiness, self.drain
        )
        self.addCleanup(restarted.close)
        old, code = restarted.reset("reset_0010")
        self.assertEqual(code, 200)
        self.assertEqual(old["status"], "FAILED")
        self.assertEqual(old["error"], "AGENT_STOPPED")
        self.assertEqual(self.vmrun.calls, [])

    def test_close_timeout_keeps_journal_lock_until_worker_finishes(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def blocked_is_running() -> bool:
            entered.set()
            if not release.wait(3):
                raise RuntimeError("test worker was not released")
            return False

        self.vmrun.is_running = blocked_is_running  # type: ignore[method-assign]
        self.agent.reset("reset_0011")
        self.assertTrue(entered.wait(2))
        self.agent.config = replace(self.config, command_timeout=0.05)
        try:
            with (
                mock.patch.object(agent_module, "SHUTDOWN_GRACE_SECONDS", 0),
                self.assertRaises(RuntimeError),
            ):
                self.agent.close()
            with self.assertRaises(RuntimeError):
                agent_module.Agent(self.config, self.vmrun, self.readiness, self.drain)
        finally:
            release.set()
            self.agent.config = self.config
            self.agent.close()

    def test_readiness_timeout_keeps_operation_failed(self) -> None:
        self.agent.reset("reset_0005")
        failed = self._wait("reset_0005", "FAILED")
        self.assertEqual(failed["error"], "READY_TIMEOUT")
        self.assertFalse(failed["ready"])

    def test_final_lease_listener_must_survive_readiness_check(self) -> None:
        self.readiness.allow_ready.set()
        self.drain.lease_ready = False
        self.agent.config = replace(self.config, ready_timeout=0.08)
        self.agent.reset("reset_0012")
        missing = self._wait("reset_0012", "FAILED")
        self.assertEqual(missing["error"], "READY_TIMEOUT")
        self.assertFalse(missing["ready"])
        self.drain.lease_ready = True
        self.agent.reset("reset_0013")
        restored = self._wait("reset_0013", "SUCCEEDED")
        self.assertTrue(restored["ready"])

    def test_slow_observation_and_final_probe_cannot_succeed_past_deadline(
        self,
    ) -> None:
        self.agent.config = replace(self.config, ready_timeout=0.05)
        self.readiness.allow_ready.set()
        original_observe = self.readiness.observe

        def slow_observe(*, deadline: float | None = None) -> dict:
            time.sleep(0.12)
            return original_observe(deadline=deadline)

        with mock.patch.object(self.readiness, "observe", side_effect=slow_observe):
            self.agent.reset("reset_0014")
            failed = self._wait("reset_0014", "FAILED")
        self.assertEqual(failed["error"], "READY_TIMEOUT")

        def slow_final_probe(*, deadline: float | None = None) -> None:
            time.sleep(0.12)

        with mock.patch.object(
            self.drain, "lease_blocker", side_effect=slow_final_probe
        ):
            self.agent.reset("reset_0015")
            failed = self._wait("reset_0015", "FAILED")
        self.assertEqual(failed["error"], "READY_TIMEOUT")

    def test_repeated_vmrun_probe_errors_keep_their_code(self) -> None:
        for index, code in enumerate(("VMRUN_FAILED", "VMRUN_TIMEOUT"), start=1):
            with self.subTest(code=code):
                self.vmrun.calls.clear()
                self.vmrun.running = False
                self.agent.config = replace(self.config, ready_timeout=0.07)
                self.agent.readiness = agent_module.Readiness(
                    self.config, self.vmrun, self.drain
                )
                original_is_running = self.vmrun.is_running

                def failing_probe(
                    *,
                    timeout: float | None = None,
                    failure_code: str = code,
                    original_probe=original_is_running,
                ) -> bool:
                    if "start" in self.vmrun.calls:
                        raise agent_module.StepError(failure_code)
                    return original_probe(timeout=timeout)

                with mock.patch.object(
                    self.vmrun, "is_running", side_effect=failing_probe
                ):
                    operation_id = f"reset_err_{index:04d}"
                    self.agent.reset(operation_id)
                    failed = self._wait(operation_id, "FAILED")
                self.assertEqual(failed["error"], code)
                self.assertFalse(failed["ready"])

    def test_expired_noop_probe_keeps_prior_vmrun_error(self) -> None:
        self.agent.config = replace(self.config, ready_timeout=0.06)
        polls = 0

        def probe(*, deadline: float | None = None) -> dict:
            nonlocal polls
            polls += 1
            if polls == 1:
                return {"ok": False, "vm_ready": False, "error": "VMRUN_TIMEOUT"}
            time.sleep(0.08)
            return {"ok": False, "vm_ready": False}

        with mock.patch.object(self.readiness, "observe", side_effect=probe):
            self.agent.reset("reset_0020")
            failed = self._wait("reset_0020", "FAILED")
        self.assertGreaterEqual(polls, 2)
        self.assertEqual(failed["error"], "VMRUN_TIMEOUT")

    def test_terminal_journal_write_retries_without_repeating_vm_reset(self) -> None:
        self.readiness.allow_ready.set()
        original = self.agent.journal.set_status
        attempts = 0

        def temporarily_locked(*args: object, **kwargs: object) -> None:
            nonlocal attempts
            if args[1] == "SUCCEEDED" and attempts < 2:
                attempts += 1
                raise sqlite3.OperationalError("database is locked")
            original(*args, **kwargs)

        with mock.patch.object(
            self.agent.journal, "set_status", side_effect=temporarily_locked
        ):
            self.agent.reset("reset_0016")
            done = self._wait("reset_0016", "SUCCEEDED")
        self.assertEqual(attempts, 2)
        self.assertTrue(done["ready"])
        self.assertEqual(self.vmrun.calls.count("revert"), 1)

    def test_permanent_journal_lock_fails_closed_then_repairs_orphan(self) -> None:
        self.readiness.allow_ready.set()
        original = self.agent.journal.set_status

        def terminal_locked(*args: object, **kwargs: object) -> None:
            if args[1] in {"SUCCEEDED", "FAILED"}:
                raise sqlite3.OperationalError("database is locked")
            original(*args, **kwargs)

        with mock.patch.object(
            self.agent.journal, "set_status", side_effect=terminal_locked
        ):
            self.agent.reset("reset_0017")
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                with self.agent._lifecycle_lock:
                    if not self.agent._workers:
                        break
                time.sleep(0.01)
            else:
                self.fail("worker did not finish its bounded journal retries")
        self.assertEqual(self.vmrun.calls.count("revert"), 1)
        with mock.patch.object(
            self.agent.journal,
            "recover_orphans",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with self.assertRaises(agent_module.AgentError) as unavailable:
                self.agent.operation("reset_0017")
            self.assertEqual(unavailable.exception.status, 503)
            self.assertEqual(unavailable.exception.code, "JOURNAL_UNAVAILABLE")
            with self.assertRaises(agent_module.AgentError) as refused:
                self.agent.reset("reset_0018")
            self.assertEqual(refused.exception.code, "JOURNAL_UNAVAILABLE")
        repaired = self.agent.operation("reset_0017")
        self.assertEqual(repaired["status"], "FAILED")
        self.assertEqual(repaired["error"], "JOURNAL_WRITE_FAILED")
        self.assertFalse(repaired["ready"])
        self.agent.reset("reset_0018")
        done = self._wait("reset_0018", "SUCCEEDED")
        self.assertTrue(done["ready"])
        self.assertEqual(self.vmrun.calls.count("revert"), 2)

    def test_sqlite_read_lock_releases_into_orphan_repair(self) -> None:
        self.agent.reset("reset_0019")
        self._wait("reset_0019", "RUNNING")
        deadline = time.monotonic() + 2
        while "start" not in self.vmrun.calls and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIn("start", self.vmrun.calls)
        reader = sqlite3.connect(self.config.db_path)
        try:
            reader.execute("BEGIN")
            reader.execute("SELECT status FROM operations").fetchall()
            self.readiness.allow_ready.set()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with self.agent._lifecycle_lock:
                    if not self.agent._workers:
                        break
                time.sleep(0.01)
            else:
                self.fail("worker did not stop after SQLite terminal-write retries")
            with self.assertRaises(agent_module.AgentError) as unavailable:
                self.agent.operation("reset_0019")
            self.assertEqual(unavailable.exception.status, 503)
            self.assertEqual(unavailable.exception.code, "JOURNAL_UNAVAILABLE")
        finally:
            reader.rollback()
            reader.close()
        repaired = self.agent.operation("reset_0019")
        self.assertEqual(repaired["status"], "FAILED")
        self.assertEqual(repaired["error"], "JOURNAL_WRITE_FAILED")
        self.assertEqual(self.vmrun.calls.count("revert"), 1)

    def test_powered_on_snapshot_skips_vmrun_start(self) -> None:
        self.vmrun.running = True
        self.vmrun.snapshot_running = True
        self.readiness.allow_ready.set()
        self.agent.reset("reset_0007")
        done = self._wait("reset_0007", "SUCCEEDED")
        self.assertTrue(done["ready"])
        self.assertEqual(self.vmrun.calls.count("stop"), 1)
        self.assertEqual(self.vmrun.calls.count("revert"), 1)
        self.assertEqual(self.vmrun.calls.count("start"), 0)

    def test_active_vnc_client_blocks_reset_before_vmrun(self) -> None:
        self.drain.allowed = False
        self.agent.reset("reset_0006")
        failed = self._wait("reset_0006", "FAILED")
        self.assertEqual(failed["error"], "VNC_CLIENTS_ACTIVE")
        self.assertEqual(self.vmrun.calls, [])

    def test_preflight_vnc_errors_are_specific_and_fail_closed(self) -> None:
        for index, code in enumerate(
            ("VNC_CLIENTS_ACTIVE", "VNC_PROBE_UNAVAILABLE", "VNC_OWNER_UNVERIFIED"),
            start=1,
        ):
            with (
                self.subTest(code=code),
                mock.patch.object(self.drain, "preflight_blocker", return_value=code),
            ):
                operation_id = f"reset_vnc_{index:04d}"
                self.agent.reset(operation_id)
                failed = self._wait(operation_id, "FAILED")
                self.assertEqual(failed["error"], code)
                self.assertFalse(failed["ready"])
                self.assertEqual(self.vmrun.calls, [])

    def test_later_app_unready_replaces_earlier_client_blocker(self) -> None:
        self.agent.config = replace(self.config, ready_timeout=0.08)
        self.readiness.allow_ready.set()
        calls = 0

        def first_client_then_app_unready(*, deadline: float | None = None) -> str:
            nonlocal calls
            calls += 1
            self.readiness.allow_ready.clear()
            return "VNC_CLIENTS_ACTIVE"

        with mock.patch.object(
            self.drain, "lease_blocker", side_effect=first_client_then_app_unready
        ):
            self.agent.reset("reset_vnc_0004")
            failed = self._wait("reset_vnc_0004", "FAILED")
        self.assertEqual(calls, 1)
        self.assertEqual(failed["error"], "READY_TIMEOUT")

    def test_vnc_preflight_probe_classifies_client_probe_and_owner(self) -> None:
        probe = agent_module.VncClientDrain(5901, self.config.vmx_path)
        listener = "TCP    127.0.0.1:5901    0.0.0.0:0    LISTENING    1234\n"
        active = listener + (
            "TCP    127.0.0.1:5901    127.0.0.1:40000    ESTABLISHED    1234\n"
        )
        cases = (
            (active, 0, True, "VNC_CLIENTS_ACTIVE"),
            (listener, 1, True, "VNC_PROBE_UNAVAILABLE"),
            (listener, 0, False, "VNC_OWNER_UNVERIFIED"),
            ("", 0, True, None),
        )
        for output, returncode, owner, expected in cases:
            with (
                self.subTest(expected=expected),
                mock.patch.object(
                    agent_module.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(
                        [], returncode, stdout=output
                    ),
                ),
                mock.patch.object(probe, "_owner_is_fixed_vmx", return_value=owner),
            ):
                self.assertEqual(probe.preflight_blocker(), expected)

    def test_netstat_probe_detects_active_client(self) -> None:
        probe = agent_module.VncClientDrain(5901, self.config.vmx_path)
        output = (
            "TCP    127.0.0.1:5901    0.0.0.0:0    LISTENING    1234\n"
            "TCP    127.0.0.1:5901    127.0.0.1:40000    ESTABLISHED    1234\n"
        )
        with (
            mock.patch.object(
                agent_module.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0, stdout=output),
            ),
            mock.patch.object(probe, "_owner_is_fixed_vmx", return_value=True) as owner,
        ):
            self.assertTrue(probe.listening())
            self.assertFalse(probe.drained())
            self.assertFalse(probe.ready_for_lease())
            self.assertEqual(probe.lease_blocker(), "VNC_CLIENTS_ACTIVE")
        owner.assert_called_once_with(1234)

    def test_final_vnc_probe_uses_one_snapshot_and_requires_listener(self) -> None:
        probe = agent_module.VncClientDrain(5901, self.config.vmx_path)
        listener = "TCP    127.0.0.1:5901    0.0.0.0:0    LISTENING    1234\n"
        stale = "TCP    127.0.0.1:5901    127.0.0.1:40000    TIME_WAIT    0\n"
        for output, expected in ((listener, True), (stale, False), ("", False)):
            with (
                self.subTest(output=output),
                mock.patch.object(
                    agent_module.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], 0, stdout=output),
                ) as run,
                mock.patch.object(probe, "_owner_is_fixed_vmx", return_value=True),
            ):
                self.assertIs(probe.ready_for_lease(), expected)
                run.assert_called_once()

    def test_vnc_probe_rejects_wrong_listener_and_owner(self) -> None:
        probe = agent_module.VncClientDrain(5901, self.config.vmx_path)
        cases = (
            "TCP    0.0.0.0:5901    0.0.0.0:0    LISTENING    1234\n",
            "TCP    [::]:5901    [::]:0    LISTENING    1234\n",
            "TCP    [::1]:5901    [::]:0    LISTENING    1234\n",
            (
                "TCP    127.0.0.1:5901    0.0.0.0:0    LISTENING    1234\n"
                "TCP    [::]:5901    [::]:0    LISTENING    5678\n"
            ),
            "TCP    127.0.0.1:5901    0.0.0.0:0    LISTENING    unknown\n",
        )
        with mock.patch.object(probe, "_owner_is_fixed_vmx", return_value=True):
            for output in cases:
                with (
                    self.subTest(output=output),
                    mock.patch.object(
                        agent_module.subprocess,
                        "run",
                        return_value=subprocess.CompletedProcess([], 0, stdout=output),
                    ),
                ):
                    self.assertFalse(probe.listening())
                    self.assertFalse(probe.drained())
        good = "TCP    127.0.0.1:5901    0.0.0.0:0    LISTENING    1234\n"
        with (
            mock.patch.object(
                agent_module.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0, stdout=good),
            ),
            mock.patch.object(probe, "_owner_is_fixed_vmx", return_value=False),
        ):
            self.assertFalse(probe.listening())
            self.assertFalse(probe.drained())

    def test_vnc_probe_no_listener_or_unknown_state(self) -> None:
        probe = agent_module.VncClientDrain(5901, self.config.vmx_path)
        with mock.patch.object(
            agent_module.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, stdout=""),
        ):
            self.assertFalse(probe.listening())
            self.assertTrue(probe.drained())
        stale = "TCP    127.0.0.1:5901    127.0.0.1:40000    TIME_WAIT    0\n"
        with mock.patch.object(
            agent_module.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, stdout=stale),
        ):
            self.assertFalse(probe.listening())
            self.assertTrue(probe.drained())
        active = "TCP    127.0.0.1:5901    127.0.0.1:40000    CLOSE_WAIT    1234\n"
        with mock.patch.object(
            agent_module.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, stdout=active),
        ):
            self.assertFalse(probe.listening())
            self.assertFalse(probe.drained())
        with mock.patch.object(
            agent_module.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 1, stdout=""),
        ):
            self.assertFalse(probe.listening())
            self.assertFalse(probe.drained())

    def test_process_owner_check_fails_closed(self) -> None:
        probe = agent_module.VncClientDrain(5901, self.config.vmx_path)
        for result, expected in (
            (subprocess.CompletedProcess([], 0, stdout="1\n"), True),
            (subprocess.CompletedProcess([], 0, stdout="0\n"), False),
            (subprocess.CompletedProcess([], 1, stdout="1\n"), False),
        ):
            with (
                self.subTest(result=result),
                mock.patch.object(
                    agent_module.subprocess, "run", return_value=result
                ) as run,
            ):
                self.assertIs(probe._owner_is_fixed_vmx(1234), expected)
                command = run.call_args.args[0]
                self.assertEqual(
                    command[:4],
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-File"],
                )
                self.assertTrue(command[4].endswith("Test-CosmoVncOwner.ps1"))
                self.assertEqual(command[5:7], ["-ProcessId", "1234"])
                self.assertEqual(command[7], "-VmxPathBase64")
                self.assertNotIn(str(self.config.vmx_path), command[8])

    @unittest.skipUnless(
        sys.platform == "win32", "PowerShell process fixture requires Windows"
    )
    def test_owner_helper_log_fallback_rejects_stale_pid_and_other_vmx(self) -> None:
        """Exercise the CIM-denied path without reading or changing a real VM."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target_dir = root / "target"
            other_dir = root / "other"
            target_dir.mkdir()
            other_dir.mkdir()
            (target_dir / "demo.vmx").touch()
            (other_dir / "demo.vmx").touch()
            env = dict(os.environ)
            env["ONECLICK_OWNER_TEST_TARGET"] = str(target_dir / "demo.vmx")
            env["ONECLICK_OWNER_TEST_OTHER"] = str(other_dir / "demo.vmx")
            env["ONECLICK_OWNER_TEST_SCRIPT"] = str(
                MODULE_PATH.parent / "Test-CosmoVncOwner.ps1"
            )
            fixture = r"""
$ErrorActionPreference = 'Stop'
function Get-CimInstance { [CmdletBinding()]param($ClassName, $Filter) throw 'Fixture: CIM access denied' }
function Get-Process {
    [CmdletBinding()]param([int]$Id)
    if ($Id -ne 4242) { throw 'Fixture: wrong process' }
    [pscustomobject]@{ ProcessName='vmware-vmx'; StartTime=[datetime]'2026-01-01T00:00:00Z' }
}
$target = $env:ONECLICK_OWNER_TEST_TARGET
$other = $env:ONECLICK_OWNER_TEST_OTHER
$log = Join-Path (Split-Path -Parent $target) 'vmware.log'
function Invoke-Owner([string]$Path) {
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($Path))
    & $env:ONECLICK_OWNER_TEST_SCRIPT -ProcessId 4242 -VmxPathBase64 $encoded
}
Set-Content -LiteralPath $log -Value '2026-01-01T00:00:01.000Z -INFO vmware-vmx.exe 4242 [ws@4413 threadName="vmx"] Log for VMware Workstation pid=4242 version=25.0.1 build=1 option=Release'
Add-Content -LiteralPath $log -Value ('2026-01-01T00:00:01.000Z -INFO vmware-vmx.exe 4242 [ws@4413 threadName="vmx"] Config file: ' + $target)
"valid=$(Invoke-Owner $target)"
Set-Content -LiteralPath $log -Value '2026-01-01T00:02:00.000Z -INFO vmware-vmx.exe 4242 [ws@4413 threadName="vmx"] Log for VMware Workstation pid=4242 version=25.0.1 build=1 option=Release'
Add-Content -LiteralPath $log -Value ('2026-01-01T00:02:00.000Z -INFO vmware-vmx.exe 4242 [ws@4413 threadName="vmx"] Config file: ' + $target)
"stale=$(Invoke-Owner $target)"
Set-Content -LiteralPath $log -Value '2026-01-01T00:00:01.000Z -INFO vmware-vmx.exe 4243 [ws@4413 threadName="vmx"] Log for VMware Workstation pid=4243 version=25.0.1 build=1 option=Release'
Add-Content -LiteralPath $log -Value ('2026-01-01T00:00:01.000Z -INFO vmware-vmx.exe 4243 [ws@4413 threadName="vmx"] Config file: ' + $target)
"wrong_pid=$(Invoke-Owner $target)"
"other_vmx=$(Invoke-Owner $other)"
"""
            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    fixture,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                env=env,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.splitlines(),
                ["valid=1", "stale=0", "wrong_pid=0", "other_vmx=0"],
            )

    def test_health_reads_vnc_listener_without_tcp_connect(self) -> None:
        self.vmrun.running = True
        probe = mock.Mock()
        probe.listening.return_value = True
        readiness = agent_module.Readiness(self.config, self.vmrun, probe)
        with mock.patch.object(readiness, "_app_ready", return_value=False):
            health = readiness.observe()
        self.assertTrue(health["vnc_ready"])
        probe.listening.assert_called_once_with()

    def test_ready_endpoint_does_not_follow_redirect(self) -> None:
        destination_hits = []

        class Destination(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                destination_hits.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ready":true}')

            def log_message(self, *_args: object) -> None:
                pass

        destination = ThreadingHTTPServer(("127.0.0.1", 0), Destination)
        destination_thread = threading.Thread(
            target=destination.serve_forever, daemon=True
        )
        destination_thread.start()
        self.addCleanup(destination.server_close)
        self.addCleanup(destination_thread.join, 2)
        self.addCleanup(destination.shutdown)

        class Redirect(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(302)
                self.send_header(
                    "Location",
                    f"http://127.0.0.1:{destination.server_address[1]}/ready",
                )
                self.end_headers()

            def log_message(self, *_args: object) -> None:
                pass

        redirect = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
        redirect_thread = threading.Thread(target=redirect.serve_forever, daemon=True)
        redirect_thread.start()
        self.addCleanup(redirect.server_close)
        self.addCleanup(redirect_thread.join, 2)
        self.addCleanup(redirect.shutdown)
        config = replace(
            self.config,
            ready_url=f"http://127.0.0.1:{redirect.server_address[1]}/ready",
        )
        readiness = agent_module.Readiness(config, self.vmrun, self.drain)
        self.assertFalse(readiness._app_ready())
        self.assertEqual(destination_hits, [])

    def test_interrupted_chunked_read_is_retried_until_guest_is_ready(self) -> None:
        hits = 0

        class FlakyReady(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                nonlocal hits
                hits += 1
                self.send_response(200)
                if hits == 1:
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    self.wfile.write(b'20\r\n{"ready":')
                    self.wfile.flush()
                    self.close_connection = True
                else:
                    body = b'{"ready":true}'
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), FlakyReady)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        config = replace(
            self.config, ready_url=f"http://127.0.0.1:{server.server_address[1]}/ready"
        )
        self.agent.readiness = agent_module.Readiness(config, self.vmrun, self.drain)
        self.agent.reset("reset_http_001")
        done = self._wait("reset_http_001", "SUCCEEDED")
        self.assertTrue(done["ready"])
        self.assertGreaterEqual(hits, 2)

    def test_short_declared_body_is_retried_until_complete(self) -> None:
        hits = 0
        body = b'{"ready":true}'

        class PartialReady(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                nonlocal hits
                hits += 1
                self.send_response(200)
                self.send_header(
                    "Content-Length", str(len(body) + (2 if hits == 1 else 0))
                )
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                self.close_connection = True

            def log_message(self, *_args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), PartialReady)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        config = replace(
            self.config, ready_url=f"http://127.0.0.1:{server.server_address[1]}/ready"
        )
        self.agent.readiness = agent_module.Readiness(config, self.vmrun, self.drain)
        self.agent.reset("reset_http_003")
        done = self._wait("reset_http_003", "SUCCEEDED")
        self.assertTrue(done["ready"])
        self.assertGreaterEqual(hits, 2)

    def test_persistently_short_declared_body_never_marks_ready(self) -> None:
        hits = 0
        body = b'{"ready":true}'

        class PartialReady(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                nonlocal hits
                hits += 1
                self.send_response(200)
                self.send_header("Content-Length", str(len(body) + 2))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                self.close_connection = True

            def log_message(self, *_args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), PartialReady)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        config = replace(
            self.config,
            ready_url=f"http://127.0.0.1:{server.server_address[1]}/ready",
            ready_timeout=0.15,
        )
        self.agent.config = config
        self.agent.readiness = agent_module.Readiness(config, self.vmrun, self.drain)
        self.agent.reset("reset_http_004")
        failed = self._wait("reset_http_004", "FAILED")
        self.assertEqual(failed["error"], "READY_TIMEOUT")
        self.assertFalse(failed["ready"])
        self.assertGreaterEqual(hits, 1)

    def test_trickling_ready_response_stops_at_absolute_deadline(self) -> None:
        class TricklingReady(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    for byte in b'{"ready":true}':
                        self.wfile.write(b"1\r\n" + bytes([byte]) + b"\r\n")
                        self.wfile.flush()
                        time.sleep(0.08)
                    self.wfile.write(b"0\r\n\r\n")
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

            def log_message(self, *_args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), TricklingReady)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        config = replace(
            self.config,
            ready_url=f"http://127.0.0.1:{server.server_address[1]}/ready",
            ready_timeout=0.18,
        )
        self.agent.config = config
        self.agent.readiness = agent_module.Readiness(config, self.vmrun, self.drain)
        started = time.monotonic()
        self.agent.reset("reset_http_002")
        failed = self._wait("reset_http_002", "FAILED")
        elapsed = time.monotonic() - started
        self.assertEqual(failed["error"], "READY_TIMEOUT")
        self.assertFalse(failed["ready"])
        self.assertLess(elapsed, 0.7)

    def test_http_requires_bearer_and_rejects_request_targets(self) -> None:
        server = agent_module.make_server(("127.0.0.1", 0), self.agent)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host, port = server.server_address

        def request(
            method: str, path: str, body: dict | None = None, token: bool = True
        ) -> tuple[int, dict]:
            conn = http.client.HTTPConnection(host, port, timeout=2)
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = f"Bearer {self.config.token}"
            conn.request(
                method,
                path,
                body=json.dumps(body).encode() if body is not None else None,
                headers=headers,
            )
            response = conn.getresponse()
            result = response.status, json.loads(response.read())
            conn.close()
            return result

        status, _ = request("GET", "/internal/health", token=False)
        self.assertEqual(status, 401)
        status, health = request("GET", "/internal/health")
        self.assertEqual(status, 200)
        self.assertFalse(health["vm_ready"])
        status, error = request("GET", "/internal/operations/tiny")
        self.assertEqual(status, 400)
        self.assertEqual(error["error"]["code"], "INVALID_OPERATION_ID")
        status, error = request("POST", "/internal/vm/reset")
        self.assertEqual(status, 400)
        self.assertEqual(error["error"]["code"], "INVALID_REQUEST")
        status, error = request(
            "POST", "/internal/vm/reset", {"operation_id": "x" * 2050}
        )
        self.assertEqual(status, 413)
        self.assertEqual(error["error"]["code"], "INVALID_REQUEST")
        status, error = request(
            "POST",
            "/internal/vm/reset",
            {"operation_id": "reset_0004", "vmx_path": "other.vmx"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(error["error"]["code"], "INVALID_REQUEST")
        self.assertEqual(self.vmrun.calls, [])

        with socket.create_connection((host, port), timeout=2) as duplicate:
            duplicate.sendall(
                (
                    "GET /internal/health HTTP/1.0\r\n"
                    "Host: 127.0.0.1\r\n"
                    f"Authorization: Bearer {self.config.token}\r\n"
                    f"Authorization: Bearer {self.config.token}\r\n\r\n"
                ).encode("ascii")
            )
            self.assertIn(b"401", duplicate.recv(1024).split(b"\r\n", 1)[0])

    def test_http_partial_body_has_bounded_read_time(self) -> None:
        with mock.patch.object(agent_module, "REQUEST_TIMEOUT_SECONDS", 0.2):
            server = agent_module.make_server(("127.0.0.1", 0), self.agent)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            host, port = server.server_address
            with socket.create_connection((host, port), timeout=2) as slow:
                slow.settimeout(2)
                slow.sendall(
                    (
                        "POST /internal/vm/reset HTTP/1.0\r\n"
                        f"Host: {host}\r\n"
                        f"Authorization: Bearer {self.config.token}\r\n"
                        "Content-Type: application/json\r\n"
                        "Content-Length: 100\r\n\r\n{}"
                    ).encode("ascii")
                )
                started = time.monotonic()
                try:
                    remaining = slow.recv(1024)
                except ConnectionResetError:
                    remaining = b""
                self.assertEqual(remaining, b"")
                self.assertLess(time.monotonic() - started, 1.5)

    def test_vmrun_uses_argument_array_without_shell(self) -> None:
        runner = agent_module.Vmrun(self.config)
        output = f"Total running VMs: 1\n{self.config.vmx_path}\n"
        with mock.patch.object(
            agent_module.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, stdout=output),
        ) as run:
            self.assertTrue(runner.is_running())
        args, kwargs = run.call_args
        self.assertEqual(args[0][:3], [str(self.config.vmrun_path), "-T", "ws"])
        self.assertEqual(args[0][3], "list")
        self.assertIs(kwargs["shell"], False)

    def test_encrypted_vm_password_is_only_passed_to_vmrun(self) -> None:
        password = "test-only-encrypted-vm-secret"
        config = replace(self.config, encryption_password=password)
        runner = agent_module.Vmrun(config)
        with mock.patch.object(
            agent_module.subprocess,
            "run",
            return_value=subprocess.CompletedProcess(
                [], 0, stdout="Total running VMs: 0\n"
            ),
        ) as run:
            runner.is_running()
        command = run.call_args.args[0]
        self.assertEqual(command[3], "-vp")
        self.assertTrue(agent_module.hmac.compare_digest(command[4], password))
        self.assertEqual(command[5], "list")
        self.assertNotIn(password, repr(config))

    def test_snapshot_preflight_reads_only_fixed_vmx_and_matches_exact_name(
        self,
    ) -> None:
        runner = agent_module.Vmrun(self.config)
        for output, expected in (
            ("Total snapshots: 1\nclean\n", True),
            ("Total snapshots: 1\nclean-copy\n", False),
            ("Total snapshots: 2\nclean\n  clean\n", False),
            ("Total snapshots: 0\n", False),
        ):
            with (
                self.subTest(output=output),
                mock.patch.object(
                    agent_module.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], 0, stdout=output),
                ) as run,
            ):
                self.assertIs(runner.has_fixed_snapshot(), expected)
                self.assertEqual(
                    run.call_args.args[0][3:],
                    ["listSnapshots", str(self.config.vmx_path)],
                )
                self.assertIs(run.call_args.kwargs["shell"], False)

    def test_startup_refuses_to_bind_if_snapshot_is_missing_or_vmrun_fails(
        self,
    ) -> None:
        password = "test-only-encrypted-vm-secret"
        config = replace(self.config, encryption_password=password)
        failures = (
            subprocess.CompletedProcess(
                [], 0, stdout="Total snapshots: 1\nclean-copy\n"
            ),
            subprocess.CompletedProcess([], 1, stdout=password, stderr=password),
            subprocess.TimeoutExpired(["vmrun", "-vp", password], 0.5),
        )
        for result in failures:
            with (
                self.subTest(result=type(result).__name__),
                mock.patch.object(agent_module.Config, "from_env", return_value=config),
                mock.patch.object(
                    agent_module.subprocess,
                    "run",
                    side_effect=result if isinstance(result, Exception) else None,
                    return_value=result if not isinstance(result, Exception) else None,
                ),
                mock.patch.object(agent_module, "Agent") as agent,
                mock.patch.object(agent_module, "make_server") as make_server,
                self.assertRaises(SystemExit) as stopped,
            ):
                agent_module.main()
            self.assertEqual(
                str(stopped.exception),
                "HOST_AGENT_PREFLIGHT_FAILED: Check the fixed VM password and clean snapshot.",
            )
            self.assertTrue(stopped.exception.__suppress_context__)
            self.assertNotIn(password, str(stopped.exception))
            agent.assert_not_called()
            make_server.assert_not_called()

    def test_startup_binds_after_valid_snapshot_preflight(self) -> None:
        fake_vmrun = mock.Mock()
        fake_vmrun.has_fixed_snapshot.return_value = True
        fake_agent = mock.Mock()
        fake_server = mock.Mock()
        fake_server.serve_forever.side_effect = KeyboardInterrupt
        with (
            mock.patch.object(
                agent_module.Config, "from_env", return_value=self.config
            ),
            mock.patch.object(agent_module, "Vmrun", return_value=fake_vmrun),
            mock.patch.object(agent_module, "Agent", return_value=fake_agent) as agent,
            mock.patch.object(
                agent_module, "make_server", return_value=fake_server
            ) as make_server,
        ):
            agent_module.main()
        fake_vmrun.has_fixed_snapshot.assert_called_once_with()
        agent.assert_called_once_with(self.config, vmrun=fake_vmrun)
        make_server.assert_called_once_with(
            (self.config.bind, self.config.port), fake_agent
        )
        fake_server.server_close.assert_called_once_with()
        fake_agent.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
