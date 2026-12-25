"""Prepare a loopback-only WSL Nginx config for the built frontend.

The generated token and configuration stay in gitignored var/local-nginx.
Run from the Linux copy of the repository, not from /mnt/c.
"""

from __future__ import annotations

import argparse
import os
import secrets
import subprocess
import sys
from pathlib import Path

from funnel_origin import funnel_host, public_https_origin


ROOT = Path(__file__).resolve().parents[2]
NGINX = "/usr/sbin/nginx"


def quoted(path: Path) -> str:
    value = str(path.resolve())
    if "\n" in value or "\r" in value:
        raise ValueError("Nginx path contains a line break")
    return value.replace("\\", "\\\\").replace('"', '\\"')


def private_write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare loopback-only ONE CLICK Nginx")
    parser.add_argument("--funnel-origin", metavar="HTTPS_ORIGIN", help="Prepare separate Funnel staging config")
    parser.add_argument("--public-origin", metavar="HTTPS_ORIGIN", help="Pages URL in front of the Funnel")
    options = parser.parse_args(sys.argv[1:])
    if options.public_origin and not options.funnel_origin:
        raise SystemExit("--public-origin requires --funnel-origin")
    funnel_name = None
    if options.funnel_origin:
        try:
            funnel_name = funnel_host(options.funnel_origin)
        except ValueError:
            raise SystemExit("Use a canonical https://machine.tailnet.ts.net Funnel origin") from None
    if options.public_origin:
        try:
            public_https_origin(options.public_origin)
        except ValueError:
            raise SystemExit("Use a canonical HTTPS public origin") from None
    if os.name != "posix":
        raise SystemExit("Run this helper in WSL Ubuntu")
    if ROOT.resolve().is_relative_to(Path("/mnt")):
        raise SystemExit("Copy the repository to WSL's native ~/cosmohack/one-click first")
    frontend_dist = ROOT / "frontend" / "dist"
    if not (frontend_dist / "index.html").is_file():
        raise SystemExit("Build frontend first: cd frontend && npm ci && npm run build")
    if not Path(NGINX).is_file():
        raise SystemExit("Install Ubuntu nginx-core first")

    secret_directory = ROOT / "var" / "local-nginx"
    secret_directory.mkdir(parents=True, exist_ok=True)
    secret_directory.chmod(0o700)
    token_file = secret_directory / "internal-auth.token"
    if token_file.exists():
        token = token_file.read_text(encoding="utf-8").strip()
    else:
        token = secrets.token_urlsafe(32)
        private_write(token_file, token + "\n")
    if len(token) < 24 or not token.isascii() or not token.replace("-", "").replace("_", "").isalnum():
        raise SystemExit("Invalid local internal-auth token")

    auth_file = secret_directory / "internal-auth.conf"
    private_write(auth_file, f'proxy_set_header X-Internal-Auth "{token}";\n')
    directory = ROOT / "var" / ("funnel-nginx" if funnel_name else "local-nginx")
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
    template = "oneclick.funnel.conf.template" if funnel_name else "oneclick.local.conf.template"
    site = (ROOT / "infra" / "nginx" / template).read_text(encoding="utf-8")
    site = site.replace("__FRONTEND_DIST__", quoted(frontend_dist))
    site = site.replace("__AUTH_INCLUDE__", quoted(auth_file))
    if funnel_name:
        site = site.replace("__FUNNEL_HOST__", funnel_name)
        edge_token_file = directory / "edge-secret.token"
        if options.public_origin:
            if edge_token_file.exists():
                edge_token = edge_token_file.read_text(encoding="utf-8").strip()
            else:
                edge_token = secrets.token_urlsafe(32)
                private_write(edge_token_file, edge_token + "\n")
            if len(edge_token) < 24 or not edge_token.isascii() or not edge_token.replace("-", "").replace("_", "").isalnum():
                raise SystemExit("Invalid Funnel edge secret")
            site = site.replace("__EDGE_GUARD__", f'if ($http_x_edge_secret != "{edge_token}") {{ return 403; }}')
            private_write(directory / "public-origin.txt", options.public_origin + "\n")
        else:
            if edge_token_file.exists():
                raise SystemExit("This Funnel was prepared for Pages; pass --public-origin to keep its edge guard")
            site = site.replace("__EDGE_GUARD__", "")
        private_write(directory / "origin.txt", options.funnel_origin + "\n")
    site_file = directory / "site.conf"
    private_write(site_file, site)

    nginx_config = directory / "nginx.conf"
    private_write(
        nginx_config,
        f'pid "{quoted(directory / "nginx.pid")}";\n'
        f'error_log "{quoted(directory / "error.log")}" notice;\n'
        "events { worker_connections 128; }\n"
        "http {\n"
        f'  access_log "{quoted(directory / "access.log")}";\n'
        f'  client_body_temp_path "{quoted(directory / "body")}";\n'
        f'  proxy_temp_path "{quoted(directory / "proxy")}";\n'
        '  include "/etc/nginx/mime.types";\n'
        f'  include "{quoted(site_file)}";\n'
        "}\n",
    )
    result = subprocess.run([NGINX, "-t", "-c", str(nginx_config)], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(result.stderr or result.stdout)
    print("Funnel staging Nginx syntax OK" if funnel_name else "Local Nginx syntax OK")
    print(f"Config: {nginx_config}")
    print(f"Internal auth token file: {token_file}")
    if options.public_origin:
        print(f"Pages edge secret token file: {edge_token_file}")


if __name__ == "__main__":
    main()
