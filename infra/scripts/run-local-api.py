"""Run the WSL backend behind the loopback-only local Nginx proxy.

Host-agent and VNC tokens are read from private WSL files and never printed.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from funnel_origin import funnel_host, public_https_origin
from local_secrets import read_secret, validate_native_root


ROOT = Path(__file__).resolve().parents[2]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the loopback-only ONE CLICK API")
    parser.add_argument("--preview", action="store_true", help="Start without VM secrets")
    parser.add_argument("--funnel-origin", metavar="HTTPS_ORIGIN", help="Prepare for this device's Funnel URL")
    parser.add_argument("--public-origin", metavar="HTTPS_ORIGIN", help="Pages URL in front of the Funnel")
    parser.add_argument(
        "--vnc-port", type=int, choices=(5903, 5905), default=5903,
        help="Use direct VMware VNC (5903) or the fixed Windows loopback relay (5905)",
    )
    return parser.parse_args(sys.argv[1:] if argv is None else argv)


def main() -> None:
    options = parse_args()
    preview = options.preview
    if options.public_origin and not options.funnel_origin:
        raise SystemExit("--public-origin requires --funnel-origin")
    if options.funnel_origin:
        try:
            funnel_host(options.funnel_origin)
        except ValueError:
            raise SystemExit("Use a canonical https://machine.tailnet.ts.net Funnel origin") from None
    if options.public_origin:
        try:
            public_https_origin(options.public_origin)
        except ValueError:
            raise SystemExit("Use a canonical HTTPS public origin") from None
    try:
        validate_native_root(ROOT)
        if not preview:
            host_token = read_secret(ROOT, "host-token")
            vnc_password = read_secret(ROOT, "vnc")
    except (OSError, ValueError):
        raise SystemExit("Transfer COSMOHACK local secrets to WSL before starting the API") from None
    token_file = ROOT / "var" / "local-nginx" / "internal-auth.token"
    if not token_file.is_file():
        raise SystemExit("Run python3 infra/scripts/prepare-local-nginx.py first")
    if options.funnel_origin:
        funnel_dir = ROOT / "var" / "funnel-nginx"
        prepared_origin = funnel_dir / "origin.txt"
        if not prepared_origin.is_file() or prepared_origin.read_text(encoding="ascii").strip() != options.funnel_origin:
            raise SystemExit("Prepare matching Funnel Nginx config before starting the API")
        prepared_public_origin = funnel_dir / "public-origin.txt"
        if options.public_origin:
            if not prepared_public_origin.is_file() or prepared_public_origin.read_text(encoding="ascii").strip() != options.public_origin:
                raise SystemExit("Prepare matching Pages public origin before starting the API")
            if not (funnel_dir / "edge-secret.token").is_file():
                raise SystemExit("Prepare a Pages edge secret before starting the API")
        elif prepared_public_origin.is_file():
            raise SystemExit("This Funnel is prepared for Pages; pass its --public-origin")
    executable = ROOT / ".venv" / "bin" / "uvicorn"
    if not executable.is_file():
        raise SystemExit("Create .venv and install backend/requirements.txt first")

    environment = os.environ.copy()
    environment["PUBLIC_ORIGIN"] = options.public_origin or options.funnel_origin or "http://127.0.0.1:8080"
    environment["INTERNAL_AUTH_TOKEN"] = token_file.read_text(encoding="utf-8").strip()
    if preview:
        for name in ("HOST_AGENT_TOKEN", "VNC_PASSWORD", "HOST_AGENT_BASE_URL", "VNC_HOST"):
            environment.pop(name, None)
    else:
        environment["HOST_AGENT_TOKEN"] = host_token
        environment["VNC_PASSWORD"] = vnc_password
        environment["HOST_AGENT_BASE_URL"] = "http://127.0.0.1:9000"
        environment["VNC_HOST"] = "127.0.0.1"
    environment["VNC_PORT"] = str(options.vnc_port)
    environment["DATABASE_PATH"] = str(ROOT / "var" / "oneclick.sqlite3")
    environment["WEBSOCKIFY_BIN"] = str(ROOT / ".venv" / "bin" / "websockify")
    os.chdir(ROOT)
    os.execve(
        str(executable),
        [str(executable), "backend.main:app", "--host", "127.0.0.1", "--port", "8000", "--workers", "1", "--no-access-log"],
        environment,
    )


if __name__ == "__main__":
    main()
