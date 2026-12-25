"""Exercise the WSL secret handoff with disposable values and paths only."""

from __future__ import annotations

import io
import importlib.util
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import local_secrets  # noqa: E402


@unittest.skipUnless(os.name == "posix", "WSL/Linux file permissions required")
class LocalSecretsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "one-click"
        (self.root / "var").mkdir(parents=True)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_native_root_allows_only_named_wsl_home_copies(self) -> None:
        home = Path(self.temporary.name)
        with mock.patch.object(local_secrets.Path, "home", return_value=home):
            local_secrets.validate_native_root(home / "cosmohack" / "one-click")
            local_secrets.validate_native_root(home / "cosmohack" / "one-click-iamgyun")
            with self.assertRaises(ValueError):
                local_secrets.validate_native_root(home / "cosmohack" / "other-repository")
            with self.assertRaises(ValueError):
                local_secrets.validate_native_root(Path("/mnt/c/one-click-iamgyun"))

    def test_disposable_round_trip_is_private_and_silent(self) -> None:
        vnc = b"Abcdef23"
        token = b"a" * 64
        output = io.StringIO()
        with redirect_stdout(output):
            local_secrets.store_secret(self.root, "vnc", vnc)
            local_secrets.store_secret(self.root, "host-token", token)
            self.assertEqual(local_secrets.read_secret(self.root, "vnc"), vnc.decode("ascii"))
            self.assertEqual(local_secrets.read_secret(self.root, "host-token"), token.decode("ascii"))
        self.assertEqual(output.getvalue(), "")
        directory = self.root / "var" / "local-secrets"
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        for name in ("vnc-password", "host-agent.token"):
            self.assertEqual(stat.S_IMODE((directory / name).stat().st_mode), 0o600)

    def test_invalid_value_and_linked_destination_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            local_secrets.store_secret(self.root, "vnc", b"too-long-password")
        local_secrets.store_secret(self.root, "vnc", b"Abcdef23")
        destination = self.root / "var" / "local-secrets" / "host-agent.token"
        destination.symlink_to(self.root / "var" / "local-secrets" / "vnc-password")
        with self.assertRaises(ValueError):
            local_secrets.store_secret(self.root, "host-token", b"b" * 64)

    def test_reader_rejects_wide_permissions(self) -> None:
        local_secrets.store_secret(self.root, "vnc", b"Abcdef23")
        target = self.root / "var" / "local-secrets" / "vnc-password"
        target.chmod(0o644)
        with self.assertRaises(ValueError):
            local_secrets.read_secret(self.root, "vnc")

    def test_local_api_loads_separate_files_without_printing_values(self) -> None:
        local_secrets.store_secret(self.root, "vnc", b"Abcdef23")
        local_secrets.store_secret(self.root, "host-token", b"c" * 64)
        nginx = self.root / "var" / "local-nginx"
        nginx.mkdir()
        (nginx / "internal-auth.token").write_text("nginx-only-token", encoding="ascii")
        executable = self.root / ".venv" / "bin" / "uvicorn"
        executable.parent.mkdir(parents=True)
        executable.touch()

        path = Path(__file__).resolve().parents[1] / "scripts" / "run-local-api.py"
        spec = importlib.util.spec_from_file_location("run_local_api_test", path)
        assert spec and spec.loader
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        captured = {}

        def capture_exec(_binary: str, _args: list[str], environment: dict[str, str]) -> None:
            captured.update(environment)
            raise RuntimeError("exec intercepted")

        output = io.StringIO()
        with (
            redirect_stdout(output),
            mock.patch.object(runner, "ROOT", self.root),
            mock.patch.object(runner, "validate_native_root"),
            mock.patch.object(runner.sys, "argv", ["run-local-api.py"]),
            mock.patch.object(runner.os, "chdir"),
            mock.patch.object(runner.os, "execve", side_effect=capture_exec),
        ):
            with self.assertRaisesRegex(RuntimeError, "exec intercepted"):
                runner.main()

        self.assertEqual(output.getvalue(), "")
        self.assertEqual(captured["VNC_PASSWORD"], "Abcdef23")
        self.assertEqual(captured["HOST_AGENT_TOKEN"], "c" * 64)
        self.assertEqual(captured["INTERNAL_AUTH_TOKEN"], "nginx-only-token")
        self.assertEqual(captured["VNC_PORT"], "5903")

        captured.clear()
        with (
            mock.patch.object(runner, "ROOT", self.root),
            mock.patch.object(runner, "validate_native_root"),
            mock.patch.object(runner, "read_secret", side_effect=AssertionError("preview read a VM secret")),
            mock.patch.object(runner.sys, "argv", ["run-local-api.py", "--preview"]),
            mock.patch.object(runner.os, "chdir"),
            mock.patch.object(runner.os, "execve", side_effect=capture_exec),
            mock.patch.dict(runner.os.environ, {
                "HOST_AGENT_TOKEN": "inherited",
                "VNC_PASSWORD": "inherited",
                "HOST_AGENT_BASE_URL": "http://inherited",
                "VNC_HOST": "inherited",
            }),
        ):
            with self.assertRaisesRegex(RuntimeError, "exec intercepted"):
                runner.main()
        for name in ("HOST_AGENT_TOKEN", "VNC_PASSWORD", "HOST_AGENT_BASE_URL", "VNC_HOST"):
            self.assertNotIn(name, captured)


if __name__ == "__main__":
    unittest.main()
