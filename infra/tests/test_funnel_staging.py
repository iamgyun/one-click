"""Prepare-only Funnel mode must keep the local default and secrets isolated."""

from __future__ import annotations

import importlib.util
import io
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from unittest import mock


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from funnel_origin import funnel_host, public_https_origin  # noqa: E402


def load_script(name: str):
    path = SCRIPTS / name
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FunnelOriginTests(unittest.TestCase):
    def test_accepts_only_canonical_ts_net_https_origin(self) -> None:
        origin = "https://cosmo.example-tailnet.ts.net"
        self.assertEqual(funnel_host(origin), "cosmo.example-tailnet.ts.net")
        for invalid in (
            "http://cosmo.example-tailnet.ts.net",
            "https://cosmo.example-tailnet.ts.net/",
            "https://cosmo.example-tailnet.ts.net:443",
            "https://cosmo.example-tailnet.ts.net/path",
            "https://cosmo.example-tailnet.ts.net?x=1",
            "https://user@cosmo.example-tailnet.ts.net",
            "https://cosmo.example.com",
            "https://example-tailnet.ts.net",
            "https://COSMO.example-tailnet.ts.net",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                funnel_host(invalid)

    def test_accepts_only_canonical_public_https_origin(self) -> None:
        self.assertEqual(public_https_origin("https://one-click-lcf.pages.dev"), "https://one-click-lcf.pages.dev")
        self.assertEqual(public_https_origin("https://play.example.com"), "https://play.example.com")
        for invalid in (
            "http://one-click-lcf.pages.dev",
            "https://one-click-lcf.pages.dev/",
            "https://one-click-lcf.pages.dev:443",
            "https://one-click-lcf.pages.dev/path",
            "https://user@one-click-lcf.pages.dev",
            "https://LOCALHOST",
            "https://ONE-CLICK-LCF.pages.dev",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                public_https_origin(invalid)


class FunnelPreparationTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/usr/sbin/nginx").is_file(),
                         "Linux Nginx is needed for config validation")
    def test_pages_proxy_requires_edge_secret_at_funnel(self) -> None:
        prepare = load_script("prepare-local-nginx.py")
        funnel_origin = "https://cosmo.example-tailnet.ts.net"
        pages_origin = "https://one-click-lcf.pages.dev"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "one-click"
            dist = root / "frontend" / "dist"
            dist.mkdir(parents=True)
            (dist / "index.html").write_text("demo", encoding="utf-8")
            templates = root / "infra" / "nginx"
            templates.mkdir(parents=True)
            source = Path(__file__).resolve().parents[1] / "nginx" / "oneclick.funnel.conf.template"
            (templates / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            with (
                mock.patch.object(prepare, "ROOT", root),
                mock.patch.object(prepare.sys, "argv", [
                    "prepare-local-nginx.py", "--funnel-origin", funnel_origin,
                    "--public-origin", pages_origin,
                ]),
                redirect_stdout(io.StringIO()),
            ):
                prepare.main()
            funnel = root / "var" / "funnel-nginx"
            secret = (funnel / "edge-secret.token").read_text(encoding="utf-8").strip()
            site = (funnel / "site.conf").read_text(encoding="utf-8")
            self.assertGreaterEqual(len(secret), 24)
            self.assertIn(f'if ($http_x_edge_secret != "{secret}") {{ return 403; }}', site)
            self.assertNotIn("__EDGE_GUARD__", site)
            self.assertEqual((funnel / "public-origin.txt").read_text(encoding="utf-8").strip(), pages_origin)
            self.assertEqual((funnel / "edge-secret.token").stat().st_mode & 0o777, 0o600)
            with (
                mock.patch.object(prepare, "ROOT", root),
                mock.patch.object(prepare.sys, "argv", ["prepare-local-nginx.py", "--funnel-origin", funnel_origin]),
                self.assertRaisesRegex(SystemExit, "pass --public-origin"),
            ):
                prepare.main()

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/usr/sbin/nginx").is_file(),
                         "Linux Nginx is needed for the edge guard check")
    def test_pages_edge_guard_blocks_direct_funnel_request(self) -> None:
        prepare = load_script("prepare-local-nginx.py")
        funnel_origin = "https://cosmo.example-tailnet.ts.net"
        pages_origin = "https://one-click-lcf.pages.dev"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "one-click"
            dist = root / "frontend" / "dist"
            dist.mkdir(parents=True)
            (dist / "index.html").write_text("pages edge test", encoding="utf-8")
            templates = root / "infra" / "nginx"
            templates.mkdir(parents=True)
            source = Path(__file__).resolve().parents[1] / "nginx" / "oneclick.funnel.conf.template"
            (templates / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            with (
                mock.patch.object(prepare, "ROOT", root),
                mock.patch.object(prepare.sys, "argv", [
                    "prepare-local-nginx.py", "--funnel-origin", funnel_origin,
                    "--public-origin", pages_origin,
                ]),
                redirect_stdout(io.StringIO()),
            ):
                prepare.main()
            funnel = root / "var" / "funnel-nginx"
            secret = (funnel / "edge-secret.token").read_text(encoding="utf-8").strip()
            site_file = funnel / "site.conf"
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            site_file.write_text(
                site_file.read_text(encoding="utf-8").replace("listen 127.0.0.1:8081;", f"listen 127.0.0.1:{port};"),
                encoding="utf-8",
            )
            process = subprocess.Popen(
                [prepare.NGINX, "-c", str(funnel / "nginx.conf"), "-g", "daemon off;"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            try:
                url = f"http://127.0.0.1:{port}/"
                for _ in range(40):
                    try:
                        with urlopen(Request(url), timeout=0.25):
                            pass
                    except HTTPError as error:
                        if error.code == 403:
                            error.close()
                            break
                        raise
                    except URLError:
                        if process.poll() is not None:
                            raise AssertionError(process.stderr.read().decode("utf-8", "replace"))
                        time.sleep(0.05)
                else:
                    self.fail("Nginx edge guard did not become available")
                with self.assertRaises(HTTPError) as direct:
                    urlopen(Request(url), timeout=1)
                self.assertEqual(direct.exception.code, 403)
                direct.exception.close()
                with urlopen(Request(url, headers={"X-Edge-Secret": secret}), timeout=1) as through_pages:
                    self.assertEqual(through_pages.status, 200)
                    self.assertEqual(through_pages.read(), b"pages edge test")
            finally:
                process.terminate()
                process.wait(timeout=5)
                process.stderr.close()

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/usr/sbin/nginx").is_file(),
                         "Linux Nginx is needed for config validation")
    def test_funnel_nginx_config_is_separate_and_loopback_only(self) -> None:
        prepare = load_script("prepare-local-nginx.py")
        origin = "https://cosmo.example-tailnet.ts.net"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "one-click"
            (root / "var").mkdir(parents=True)
            dist = root / "frontend" / "dist"
            dist.mkdir(parents=True)
            (dist / "index.html").write_text("demo", encoding="utf-8")
            templates = root / "infra" / "nginx"
            templates.mkdir(parents=True)
            source = Path(__file__).resolve().parents[1] / "nginx" / "oneclick.funnel.conf.template"
            (templates / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            with (
                mock.patch.object(prepare, "ROOT", root),
                mock.patch.object(prepare.sys, "argv", ["prepare-local-nginx.py", "--funnel-origin", origin]),
                redirect_stdout(io.StringIO()),
            ):
                prepare.main()
            local = root / "var" / "local-nginx"
            funnel = root / "var" / "funnel-nginx"
            self.assertTrue((local / "internal-auth.token").is_file())
            self.assertFalse((local / "site.conf").exists())
            self.assertEqual((funnel / "origin.txt").read_text(encoding="utf-8").strip(), origin)
            site = (funnel / "site.conf").read_text(encoding="utf-8")
            self.assertIn("listen 127.0.0.1:8081;", site)
            self.assertNotIn("listen 127.0.0.1:8080;", site)
            self.assertIn("server_name cosmo.example-tailnet.ts.net;", site)
            self.assertIn("limit_req_status 429;", site)
            self.assertIn("auth_request /_desktop_auth;", site)
            self.assertIn("location ^~ /internal/ { return 404; }", site)
            self.assertIn("access_log off;", site)
            self.assertNotIn("__FUNNEL_HOST__", site)

    @unittest.skipUnless(os.name == "posix", "WSL/Linux file permissions required")
    def test_runner_uses_staged_origin_without_loading_vm_secrets_in_preview(self) -> None:
        runner = load_script("run-local-api.py")
        origin = "https://cosmo.example-tailnet.ts.net"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "one-click"
            (root / "var" / "local-nginx").mkdir(parents=True)
            (root / "var" / "funnel-nginx").mkdir(parents=True)
            (root / "var" / "local-nginx" / "internal-auth.token").write_text("test-internal-token")
            (root / "var" / "funnel-nginx" / "origin.txt").write_text(origin + "\n")
            executable = root / ".venv" / "bin" / "uvicorn"
            executable.parent.mkdir(parents=True)
            executable.touch()
            captured = {}

            def capture_exec(_binary, _args, environment):
                captured.update(environment)
                raise RuntimeError("exec intercepted")

            with (
                mock.patch.object(runner, "ROOT", root),
                mock.patch.object(runner, "validate_native_root"),
                mock.patch.object(runner, "read_secret", side_effect=AssertionError("preview read a secret")),
                mock.patch.object(runner.sys, "argv", ["run-local-api.py", "--preview", "--funnel-origin", origin]),
                mock.patch.object(runner.os, "chdir"),
                mock.patch.object(runner.os, "execve", side_effect=capture_exec),
            ):
                with self.assertRaisesRegex(RuntimeError, "exec intercepted"):
                    runner.main()
            self.assertEqual(captured["PUBLIC_ORIGIN"], origin)
            self.assertEqual(captured["INTERNAL_AUTH_TOKEN"], "test-internal-token")
            self.assertNotIn("VNC_PASSWORD", captured)
            self.assertNotIn("HOST_AGENT_TOKEN", captured)

    @unittest.skipUnless(os.name == "posix", "WSL/Linux file permissions required")
    def test_runner_uses_pages_origin_for_browser_and_websocket(self) -> None:
        runner = load_script("run-local-api.py")
        funnel_origin = "https://cosmo.example-tailnet.ts.net"
        pages_origin = "https://one-click-lcf.pages.dev"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "one-click"
            local = root / "var" / "local-nginx"
            funnel = root / "var" / "funnel-nginx"
            local.mkdir(parents=True)
            funnel.mkdir(parents=True)
            (local / "internal-auth.token").write_text("test-internal-token")
            (funnel / "origin.txt").write_text(funnel_origin + "\n")
            (funnel / "public-origin.txt").write_text(pages_origin + "\n")
            (funnel / "edge-secret.token").write_text("test-edge-secret")
            executable = root / ".venv" / "bin" / "uvicorn"
            executable.parent.mkdir(parents=True)
            executable.touch()
            captured = {}

            def capture_exec(_binary, _args, environment):
                captured.update(environment)
                raise RuntimeError("exec intercepted")

            with (
                mock.patch.object(runner, "ROOT", root),
                mock.patch.object(runner, "validate_native_root"),
                mock.patch.object(runner, "read_secret", side_effect=AssertionError("preview read a secret")),
                mock.patch.object(runner.sys, "argv", [
                    "run-local-api.py", "--preview", "--funnel-origin", funnel_origin,
                    "--public-origin", pages_origin,
                ]),
                mock.patch.object(runner.os, "chdir"),
                mock.patch.object(runner.os, "execve", side_effect=capture_exec),
            ):
                with self.assertRaisesRegex(RuntimeError, "exec intercepted"):
                    runner.main()
            self.assertEqual(captured["PUBLIC_ORIGIN"], pages_origin)
            self.assertNotIn("VNC_PASSWORD", captured)
            self.assertNotIn("HOST_AGENT_TOKEN", captured)


if __name__ == "__main__":
    unittest.main()
