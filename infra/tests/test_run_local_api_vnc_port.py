"""Keep the WSL VNC choice limited to VMware or its fixed relay."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("run_local_api", SCRIPTS / "run-local-api.py")
assert spec and spec.loader


class RunLocalApiVncPortTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import sys

        sys.path.insert(0, str(SCRIPTS))
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def test_only_direct_and_fixed_relay_ports_are_allowed(self) -> None:
        self.assertEqual(self.module.parse_args([]).vnc_port, 5903)
        self.assertEqual(self.module.parse_args(["--vnc-port", "5905"]).vnc_port, 5905)
        with self.assertRaises(SystemExit):
            self.module.parse_args(["--vnc-port", "5904"])

    def test_selected_port_reaches_backend_environment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            token_file = root / "var" / "local-nginx" / "internal-auth.token"
            token_file.parent.mkdir(parents=True)
            token_file.write_text("test-only-internal-token", encoding="ascii")
            executable = root / ".venv" / "bin" / "uvicorn"
            executable.parent.mkdir(parents=True)
            executable.touch()
            captured: dict[str, object] = {}

            def fake_execve(path: str, argv: list[str], environment: dict[str, str]) -> None:
                captured.update(path=path, argv=argv, environment=environment)

            with mock.patch.object(self.module, "ROOT", root), mock.patch.object(
                self.module, "validate_native_root"
            ), mock.patch.object(self.module.os, "chdir"), mock.patch.object(
                self.module.os, "execve", side_effect=fake_execve
            ), mock.patch.object(self.module.sys, "argv", ["run-local-api.py", "--preview", "--vnc-port", "5905"]):
                self.module.main()

            environment = captured["environment"]
            self.assertEqual(environment["VNC_PORT"], "5905")
            self.assertNotIn("VNC_PASSWORD", environment)
            self.assertNotIn("HOST_AGENT_TOKEN", environment)


if __name__ == "__main__":
    unittest.main()
