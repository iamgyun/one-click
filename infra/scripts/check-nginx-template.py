"""Syntax-check both Nginx templates with temporary local-only test inputs.

Run on Ubuntu after installing nginx-core and openssl. No service is started.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path


INFRA = Path(__file__).resolve().parent.parent


def main() -> None:
    nginx = shutil.which("nginx") or "/usr/sbin/nginx"
    openssl = shutil.which("openssl")
    if openssl is None:
        raise SystemExit("openssl is required for this check")

    version = subprocess.run([nginx, "-V"], capture_output=True, text=True, check=True)
    flags = version.stderr + version.stdout
    if "--with-http_auth_request_module" not in flags or "--with-http_ssl_module" not in flags:
        raise SystemExit("Nginx needs auth_request and ssl modules")
    if "--without-http_limit_conn_module" in flags:
        raise SystemExit("Nginx needs the limit_conn module; install nginx-core")
    if "--without-http_limit_req_module" in flags:
        raise SystemExit("Nginx needs the limit_req module; install nginx-core")

    with tempfile.TemporaryDirectory(prefix="oneclick-nginx-") as directory:
        root = Path(directory)
        cert = root / "test.crt"
        key = root / "test.key"
        subprocess.run(
            [
                openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-keyout", str(key), "-out", str(cert), "-subj", "/CN=play.example.test",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        auth = root / "auth.conf"
        auth.write_text('proxy_set_header X-Internal-Auth "template-check-only";\n', encoding="utf-8")

        for name in ("oneclick.bootstrap.conf.template", "oneclick.conf.template"):
            site = (INFRA / "nginx" / name).read_text(encoding="utf-8")
            site = site.replace("/etc/letsencrypt/live/__DOMAIN__/fullchain.pem", str(cert))
            site = site.replace("/etc/letsencrypt/live/__DOMAIN__/privkey.pem", str(key))
            site = site.replace("/etc/nginx/oneclick-internal-auth.conf", str(auth))
            site = site.replace("__DOMAIN__", "play.example.test")
            site = site.replace("listen 80;", "listen 18080;")
            site = site.replace("listen 443 ssl;", "listen 18443 ssl;")
            if "__DOMAIN__" in site:
                raise SystemExit(f"unreplaced placeholder in {name}")
            site_path = root / "site.conf"
            site_path.write_text(site, encoding="utf-8")
            config = root / "nginx.conf"
            config.write_text(
                f"pid {root / 'nginx.pid'};\n"
                f"error_log {root / 'error.log'} notice;\n"
                "events { worker_connections 32; }\n"
                "http {\n"
                f"access_log {root / 'access.log'};\n"
                f"client_body_temp_path {root / 'body'};\n"
                f"proxy_temp_path {root / 'proxy'};\n"
                f"include /etc/nginx/mime.types; include {site_path};\n"
                "}\n",
                encoding="utf-8",
            )
            result = subprocess.run([nginx, "-t", "-c", str(config)], capture_output=True, text=True)
            if result.returncode:
                raise SystemExit(f"{name}: {result.stderr or result.stdout}")
            print(f"{name}: syntax OK")


if __name__ == "__main__":
    main()
