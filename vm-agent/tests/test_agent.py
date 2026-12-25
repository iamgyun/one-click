"""Host-agent tests use fakes; they never call VMware or touch a real VM."""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).resolve().parents[1] / "agent.py"
SPEC = importlib.util.spec_from_file_location("oneclick_host_agent", MODULE_PATH)
assert SPEC and SPEC.loader
agent_module = importlib.util.module_from_spec(SPEC)
import sys
from dataclasses import replace

sys.modules[SPEC.name] = agent_module
SPEC.loader.exec_module(agent_module)


class FakeVmrun:
    def __init__(self):
        self.running = False
        self.snapshot_running = False
        self.calls: list[str] = []

    def is_running(self) -> bool:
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

    def observe(self) -> dict:
        ready = self.vmrun.running and self.allow_ready.is_set()
        return {"ok": True, "vm_running": self.vmrun.running, "vnc_ready": ready, "app_ready": ready, "vm_ready": ready}


class FakeDrain:
    def __init__(self):
        self.allowed = True

    def drained(self) -> bool:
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
        self.agent = agent_module.Agent(self.config, self.vmrun, self.readiness, self.drain)
        self.addCleanup(self.agent.close)

    def _wait(self, operation_id: str, status: str) -> dict:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            operation = self.agent.operation(operation_id)
            if operation["status"] == status:
                return operation
            time.sleep(0.01)
        self.fail(f"operation did not reach {status}")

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

    def test_restarted_agent_does_not_repeat_interrupted_reset(self) -> None:
        self.agent.journal.create_or_get("reset_0003")
        self.agent.close()
        restarted = agent_module.Agent(self.config, self.vmrun, self.readiness, self.drain)
        self.addCleanup(restarted.close)
        status, code = restarted.reset("reset_0003")
        self.assertEqual(code, 200)
        self.assertEqual(status["status"], "FAILED")
        self.assertEqual(status["error"], "AGENT_RESTARTED")
        self.assertEqual(self.vmrun.calls, [])

    def test_second_agent_cannot_reset_same_vm_concurrently(self) -> None:
        with self.assertRaises(RuntimeError):
            agent_module.Agent(self.config, self.vmrun, self.readiness, self.drain)

    def test_readiness_timeout_keeps_operation_failed(self) -> None:
        self.agent.reset("reset_0005")
        failed = self._wait("reset_0005", "FAILED")
        self.assertEqual(failed["error"], "READY_TIMEOUT")
        self.assertFalse(failed["ready"])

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

    def test_netstat_probe_detects_active_client(self) -> None:
        probe = agent_module.VncClientDrain(5901, self.config.vmx_path)
        output = ("TCP    127.0.0.1:5901    0.0.0.0:0    LISTENING    1234\n"
                  "TCP    127.0.0.1:5901    127.0.0.1:40000    ESTABLISHED    1234\n")
        with (
            mock.patch.object(agent_module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=output)),
            mock.patch.object(probe, "_owner_is_fixed_vmx", return_value=True) as owner,
        ):
            self.assertTrue(probe.listening())
            self.assertFalse(probe.drained())
        owner.assert_called_once_with(1234)

    def test_vnc_probe_rejects_wrong_listener_and_owner(self) -> None:
        probe = agent_module.VncClientDrain(5901, self.config.vmx_path)
        cases = (
            "TCP    0.0.0.0:5901    0.0.0.0:0    LISTENING    1234\n",
            "TCP    [::]:5901    [::]:0    LISTENING    1234\n",
            "TCP    [::1]:5901    [::]:0    LISTENING    1234\n",
            "TCP    127.0.0.1:5901    0.0.0.0:0    LISTENING    1234\n"
            "TCP    [::]:5901    [::]:0    LISTENING    5678\n",
            "TCP    127.0.0.1:5901    0.0.0.0:0    LISTENING    unknown\n",
        )
        with mock.patch.object(probe, "_owner_is_fixed_vmx", return_value=True):
            for output in cases:
                with self.subTest(output=output), mock.patch.object(
                    agent_module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=output)
                ):
                    self.assertFalse(probe.listening())
                    self.assertFalse(probe.drained())
        good = "TCP    127.0.0.1:5901    0.0.0.0:0    LISTENING    1234\n"
        with (
            mock.patch.object(agent_module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=good)),
            mock.patch.object(probe, "_owner_is_fixed_vmx", return_value=False),
        ):
            self.assertFalse(probe.listening())
            self.assertFalse(probe.drained())

    def test_vnc_probe_no_listener_or_unknown_state(self) -> None:
        probe = agent_module.VncClientDrain(5901, self.config.vmx_path)
        with mock.patch.object(agent_module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout="")):
            self.assertFalse(probe.listening())
            self.assertTrue(probe.drained())
        stale = "TCP    127.0.0.1:5901    127.0.0.1:40000    TIME_WAIT    0\n"
        with mock.patch.object(agent_module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=stale)):
            self.assertFalse(probe.listening())
            self.assertTrue(probe.drained())
        active = "TCP    127.0.0.1:5901    127.0.0.1:40000    CLOSE_WAIT    1234\n"
        with mock.patch.object(agent_module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=active)):
            self.assertFalse(probe.listening())
            self.assertFalse(probe.drained())
        with mock.patch.object(agent_module.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, stdout="")):
            self.assertFalse(probe.listening())
            self.assertFalse(probe.drained())

    def test_process_owner_check_fails_closed(self) -> None:
        probe = agent_module.VncClientDrain(5901, self.config.vmx_path)
        for result, expected in (
            (subprocess.CompletedProcess([], 0, stdout="1\n"), True),
            (subprocess.CompletedProcess([], 0, stdout="0\n"), False),
            (subprocess.CompletedProcess([], 1, stdout="1\n"), False),
        ):
            with self.subTest(result=result), mock.patch.object(agent_module.subprocess, "run", return_value=result) as run:
                self.assertIs(probe._owner_is_fixed_vmx(1234), expected)
                command = run.call_args.args[0]
                self.assertEqual(command[:4], ["powershell.exe", "-NoProfile", "-NonInteractive", "-File"])
                self.assertTrue(command[4].endswith("Test-CosmoVncOwner.ps1"))
                self.assertEqual(command[5:7], ["-ProcessId", "1234"])
                self.assertEqual(command[7], "-VmxPathBase64")
                self.assertNotIn(str(self.config.vmx_path), command[8])

    @unittest.skipUnless(sys.platform == "win32", "PowerShell process fixture requires Windows")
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
            env["ONECLICK_OWNER_TEST_SCRIPT"] = str(MODULE_PATH.parent / "Test-CosmoVncOwner.ps1")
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
"valid=$(Invoke-Owner $target)"
Set-Content -LiteralPath $log -Value '2026-01-01T00:02:00.000Z -INFO vmware-vmx.exe 4242 [ws@4413 threadName="vmx"] Log for VMware Workstation pid=4242 version=25.0.1 build=1 option=Release'
"stale=$(Invoke-Owner $target)"
Set-Content -LiteralPath $log -Value '2026-01-01T00:00:01.000Z -INFO vmware-vmx.exe 4243 [ws@4413 threadName="vmx"] Log for VMware Workstation pid=4243 version=25.0.1 build=1 option=Release'
"wrong_pid=$(Invoke-Owner $target)"
"other_vmx=$(Invoke-Owner $other)"
"""
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", fixture],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, env=env, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), ["valid=1", "stale=0", "wrong_pid=0", "other_vmx=0"])

    def test_health_reads_vnc_listener_without_tcp_connect(self) -> None:
        self.vmrun.running = True
        probe = mock.Mock()
        probe.listening.return_value = True
        readiness = agent_module.Readiness(self.config, self.vmrun, probe)
        with mock.patch.object(readiness, "_app_ready", return_value=False):
            health = readiness.observe()
        self.assertTrue(health["vnc_ready"])
        probe.listening.assert_called_once_with()

    def test_http_requires_bearer_and_rejects_request_targets(self) -> None:
        server = agent_module.make_server(("127.0.0.1", 0), self.agent)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host, port = server.server_address

        def request(method: str, path: str, body: dict | None = None, token: bool = True) -> tuple[int, dict]:
            conn = http.client.HTTPConnection(host, port, timeout=2)
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = f"Bearer {self.config.token}"
            conn.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=headers)
            response = conn.getresponse()
            result = response.status, json.loads(response.read())
            conn.close()
            return result

        status, _ = request("GET", "/internal/health", token=False)
        self.assertEqual(status, 401)
        status, health = request("GET", "/internal/health")
        self.assertEqual(status, 200)
        self.assertFalse(health["vm_ready"])
        status, error = request("POST", "/internal/vm/reset", {"operation_id": "reset_0004", "vmx_path": "other.vmx"})
        self.assertEqual(status, 400)
        self.assertEqual(error["error"]["code"], "INVALID_REQUEST")
        self.assertEqual(self.vmrun.calls, [])

    def test_vmrun_uses_argument_array_without_shell(self) -> None:
        runner = agent_module.Vmrun(self.config)
        output = f"Total running VMs: 1\n{self.config.vmx_path}\n"
        with mock.patch.object(agent_module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=output)) as run:
            self.assertTrue(runner.is_running())
        args, kwargs = run.call_args
        self.assertEqual(args[0][:3], [str(self.config.vmrun_path), "-T", "ws"])
        self.assertEqual(args[0][3], "list")
        self.assertIs(kwargs["shell"], False)

    def test_encrypted_vm_password_is_only_passed_to_vmrun(self) -> None:
        password = "test-only-encrypted-vm-secret"
        config = replace(self.config, encryption_password=password)
        runner = agent_module.Vmrun(config)
        with mock.patch.object(agent_module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout="Total running VMs: 0\n")) as run:
            runner.is_running()
        command = run.call_args.args[0]
        self.assertEqual(command[3], "-vp")
        self.assertTrue(agent_module.hmac.compare_digest(command[4], password))
        self.assertEqual(command[5], "list")
        self.assertNotIn(password, repr(config))

    def test_snapshot_preflight_reads_only_fixed_vmx_and_matches_exact_name(self) -> None:
        runner = agent_module.Vmrun(self.config)
        for output, expected in (
            ("Total snapshots: 1\nclean\n", True),
            ("Total snapshots: 1\nclean-copy\n", False),
            ("Total snapshots: 2\nclean\n  clean\n", False),
            ("Total snapshots: 0\n", False),
        ):
            with self.subTest(output=output), mock.patch.object(
                agent_module.subprocess, "run",
                return_value=subprocess.CompletedProcess([], 0, stdout=output),
            ) as run:
                self.assertIs(runner.has_fixed_snapshot(), expected)
                self.assertEqual(run.call_args.args[0][3:], ["listSnapshots", str(self.config.vmx_path)])
                self.assertIs(run.call_args.kwargs["shell"], False)

    def test_startup_refuses_to_bind_if_snapshot_is_missing_or_vmrun_fails(self) -> None:
        password = "test-only-encrypted-vm-secret"
        config = replace(self.config, encryption_password=password)
        failures = (
            subprocess.CompletedProcess([], 0, stdout="Total snapshots: 1\nclean-copy\n"),
            subprocess.CompletedProcess([], 1, stdout=password, stderr=password),
            subprocess.TimeoutExpired(["vmrun", "-vp", password], 0.5),
        )
        for result in failures:
            with (
                self.subTest(result=type(result).__name__),
                mock.patch.object(agent_module.Config, "from_env", return_value=config),
                mock.patch.object(agent_module.subprocess, "run", side_effect=result if isinstance(result, Exception) else None,
                                  return_value=result if not isinstance(result, Exception) else None),
                mock.patch.object(agent_module, "Agent") as agent,
                mock.patch.object(agent_module, "make_server") as make_server,
                self.assertRaises(SystemExit) as stopped,
            ):
                agent_module.main()
            self.assertEqual(str(stopped.exception),
                             "HOST_AGENT_PREFLIGHT_FAILED: Check the fixed VM password and clean snapshot.")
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
            mock.patch.object(agent_module.Config, "from_env", return_value=self.config),
            mock.patch.object(agent_module, "Vmrun", return_value=fake_vmrun),
            mock.patch.object(agent_module, "Agent", return_value=fake_agent) as agent,
            mock.patch.object(agent_module, "make_server", return_value=fake_server) as make_server,
        ):
            agent_module.main()
        fake_vmrun.has_fixed_snapshot.assert_called_once_with()
        agent.assert_called_once_with(self.config, vmrun=fake_vmrun)
        make_server.assert_called_once_with((self.config.bind, self.config.port), fake_agent)
        fake_server.server_close.assert_called_once_with()
        fake_agent.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
