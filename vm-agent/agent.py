"""Private, fixed-target VMware Workstation host agent.

The caller can request a reset operation, but cannot supply a VM path, snapshot,
command, or readiness target. Those values come only from the host environment.
"""

from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent.parent
OPERATION_ID = re.compile(r"[A-Za-z0-9_-]{8,128}\Z")
OPERATION_PATH = re.compile(r"/internal/operations/([A-Za-z0-9_-]{8,128})\Z")


class AgentError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class StepError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Config:
    vmrun_path: Path
    vmx_path: Path
    snapshot_name: str
    token: str
    bind: str
    port: int
    db_path: Path
    vnc_port: int
    ready_url: str
    command_timeout: float = 60.0
    ready_timeout: float = 120.0
    poll_interval: float = 2.0
    encryption_password: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> Config:
        def required(name: str) -> str:
            value = os.environ.get(name, "").strip()
            if not value:
                raise ValueError(f"{name} must be set")
            return value

        token = required("HOST_AGENT_TOKEN")
        if len(token) < 24:
            raise ValueError("HOST_AGENT_TOKEN must have at least 24 characters")
        bind = os.environ.get("HOST_AGENT_BIND", "127.0.0.1").strip()
        try:
            address = ipaddress.ip_address(bind)
        except ValueError as exc:
            raise ValueError("HOST_AGENT_BIND must be an IP address") from exc
        if address.is_unspecified or address.is_global:
            raise ValueError("HOST_AGENT_BIND must be a private or loopback IP")
        if address.version != 4:
            raise ValueError("HOST_AGENT_BIND must be an IPv4 address")

        vmrun_path = Path(required("VMRUN_PATH"))
        vmx_path = Path(required("VMX_PATH"))
        if not vmrun_path.is_absolute() or not vmrun_path.is_file():
            raise ValueError("VMRUN_PATH must name an existing absolute file")
        if not vmx_path.is_absolute() or not vmx_path.is_file() or vmx_path.suffix.lower() != ".vmx":
            raise ValueError("VMX_PATH must name an existing absolute .vmx file")
        snapshot = required("VM_SNAPSHOT_NAME")
        if len(snapshot) > 128 or any(ord(c) < 32 for c in snapshot):
            raise ValueError("VM_SNAPSHOT_NAME is invalid")

        ready_url = required("VM_READY_URL")
        parsed = urlsplit(ready_url)
        if parsed.scheme != "http" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("VM_READY_URL must be a fixed internal HTTP URL")

        db_path = Path(os.environ.get("HOST_AGENT_DB_PATH", str(ROOT / "var" / "host-agent.sqlite3")))
        config = cls(
            vmrun_path=vmrun_path,
            vmx_path=vmx_path,
            snapshot_name=snapshot,
            token=token,
            bind=bind,
            port=int(os.environ.get("HOST_AGENT_PORT", "9000")),
            db_path=db_path,
            vnc_port=int(os.environ.get("VNC_PORT", "5903")),
            ready_url=ready_url,
            command_timeout=float(os.environ.get("VMRUN_TIMEOUT_SECONDS", "60")),
            ready_timeout=float(os.environ.get("VM_READY_TIMEOUT_SECONDS", "120")),
            poll_interval=float(os.environ.get("VM_READY_POLL_SECONDS", "2")),
            encryption_password=os.environ.get("VM_ENCRYPTION_PASSWORD") or None,
        )
        if not 1 <= config.port <= 65535 or not 1 <= config.vnc_port <= 65535:
            raise ValueError("HOST_AGENT_PORT and VNC_PORT must be valid ports")
        if min(config.command_timeout, config.ready_timeout, config.poll_interval) <= 0:
            raise ValueError("agent timeouts must be positive")
        return config


class Vmrun:
    def __init__(self, config: Config):
        self.config = config

    def _call(self, *arguments: str) -> str:
        command = [str(self.config.vmrun_path), "-T", "ws"]
        if self.config.encryption_password:
            command.extend(["-vp", self.config.encryption_password])
        command.extend(arguments)
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.config.command_timeout,
                check=False,
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise StepError("VMRUN_TIMEOUT") from exc
        except OSError as exc:
            raise StepError("VMRUN_UNAVAILABLE") from exc
        if result.returncode != 0:
            # vmrun output may contain local paths or credentials, so it is not
            # returned to browsers or recorded in the operation journal.
            raise StepError("VMRUN_FAILED")
        return result.stdout

    def is_running(self) -> bool:
        target = os.path.normcase(os.path.normpath(str(self.config.vmx_path)))
        for line in self._call("list").splitlines():
            if os.path.normcase(os.path.normpath(line.strip().strip('"'))) == target:
                return True
        return False

    def has_fixed_snapshot(self) -> bool:
        # listSnapshots opens the encrypted fixed VM without changing its state.
        # Match a complete line so a similarly named snapshot cannot pass.
        names = self._call("listSnapshots", str(self.config.vmx_path)).splitlines()
        return sum(line.strip() == self.config.snapshot_name for line in names) == 1

    def stop(self) -> None:
        self._call("stop", str(self.config.vmx_path), "hard")

    def revert(self) -> None:
        self._call("revertToSnapshot", str(self.config.vmx_path), self.config.snapshot_name)

    def start(self) -> None:
        self._call("start", str(self.config.vmx_path), "nogui")


class Readiness:
    def __init__(self, config: Config, vmrun: Vmrun, vnc_probe: VncClientDrain | None = None):
        self.config = config
        self.vmrun = vmrun
        self.vnc_probe = vnc_probe or VncClientDrain(config.vnc_port, config.vmx_path)

    def observe(self) -> dict:
        try:
            running = self.vmrun.is_running()
        except StepError:
            return {"ok": False, "vm_running": False, "vnc_ready": False, "app_ready": False, "vm_ready": False}
        vnc = self._vnc_ready() if running else False
        app = self._app_ready() if running and vnc else False
        return {"ok": True, "vm_running": running, "vnc_ready": vnc, "app_ready": app, "vm_ready": running and vnc and app}

    def _vnc_ready(self) -> bool:
        return self.vnc_probe.listening()

    def _app_ready(self) -> bool:
        try:
            request = Request(self.config.ready_url, method="GET", headers={"Accept": "application/json"})
            with urlopen(request, timeout=2) as response:
                if response.status != 200:
                    return False
                return json.loads(response.read(512)).get("ready") is True
        except (OSError, URLError, ValueError, AttributeError):
            return False


class VncClientDrain:
    """Read Windows TCP state without consuming a VMware VNC connection."""

    def __init__(self, port: int, vmx_path: Path):
        self.port = port
        self.vmx_path = vmx_path

    def _connections(self) -> list[tuple[str, str, int]] | None:
        try:
            result = subprocess.run(
                ["netstat", "-ano", "-p", "TCP"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return None
        connections: list[tuple[str, str, int]] = []
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) < 2 or parts[0].upper() != "TCP":
                continue
            address, separator, port = parts[1].rpartition(":")
            if not separator or port != str(self.port):
                continue
            if len(parts) != 5 or not address or not parts[4].isdigit():
                return None
            state, pid = parts[3].upper(), int(parts[4])
            # Windows reports PID 0 for stale TIME_WAIT rows after a socket closes.
            if pid <= 0 and state != "TIME_WAIT":
                return None
            connections.append((address, state, pid))
        return connections

    def _owner_is_fixed_vmx(self, pid: int) -> bool:
        """Ask Windows to verify the PID without returning its command line."""
        encoded_path = base64.b64encode(str(self.vmx_path).encode("utf-16le")).decode("ascii")
        owner_script = Path(__file__).with_name("Test-CosmoVncOwner.ps1")
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(owner_script),
                 "-ProcessId", str(pid), "-VmxPathBase64", encoded_path],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0 and result.stdout.strip() == "1"

    def _owned_listener(self, connections: list[tuple[str, str, int]]) -> bool:
        listeners = [(address, pid) for address, state, pid in connections if state == "LISTENING"]
        if len(listeners) != 1 or listeners[0][0] != "127.0.0.1":
            return False
        listener_pid = listeners[0][1]
        if any(pid != listener_pid for _, state, pid in connections if state != "TIME_WAIT"):
            return False
        return self._owner_is_fixed_vmx(listener_pid)

    def listening(self) -> bool:
        connections = self._connections()
        return connections is not None and self._owned_listener(connections)

    def drained(self) -> bool:
        connections = self._connections()
        if connections is None:
            return False
        if any(state not in {"LISTENING", "TIME_WAIT"} for _, state, _ in connections):
            return False
        if any(state == "LISTENING" for _, state, _ in connections):
            return self._owned_listener(connections)
        # No listener and no live client is expected when the fixed VM is off.
        return True


class Journal:
    """Small durable record so retrying an operation ID never repeats a reset."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._lock_file = open(str(path) + ".lock", "a+b")
        try:
            self._acquire_instance_lock()
            with closing(self._connect()) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS operations (
                    operation_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    ready INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    updated_at TEXT NOT NULL
                )""")
                db.execute("""UPDATE operations SET status='FAILED', ready=0,
                    error='AGENT_RESTARTED', updated_at=?
                    WHERE status IN ('PENDING','RUNNING')""", (self._now(),))
        except Exception:
            self._lock_file.close()
            raise

    def _acquire_instance_lock(self) -> None:
        if os.name == "nt":
            import msvcrt

            if self._lock_file.seek(0, os.SEEK_END) == 0:
                self._lock_file.write(b"0")
                self._lock_file.flush()
            self._lock_file.seek(0)
            try:
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("another host agent owns the operation journal") from exc
        else:
            import fcntl

            try:
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("another host agent owns the operation journal") from exc

    def close(self) -> None:
        self._lock_file.close()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _snapshot(row: sqlite3.Row) -> dict:
        result = {"operation_id": row["operation_id"], "status": row["status"], "ready": bool(row["ready"])}
        if row["error"]:
            result["error"] = row["error"]
        return result

    def get(self, operation_id: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
        return self._snapshot(row) if row else None

    def create_or_get(self, operation_id: str) -> tuple[dict, bool]:
        with self._lock, closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
            if existing:
                return self._snapshot(existing), False
            busy = db.execute("SELECT 1 FROM operations WHERE status IN ('PENDING','RUNNING') LIMIT 1").fetchone()
            if busy:
                raise AgentError(409, "RESET_BUSY", "다른 초기화 작업이 진행 중입니다.")
            db.execute("INSERT INTO operations(operation_id,status,ready,updated_at) VALUES(?, 'PENDING', 0, ?)", (operation_id, self._now()))
        return {"operation_id": operation_id, "status": "PENDING", "ready": False}, True

    def set_status(self, operation_id: str, status: str, ready: bool = False, error: str | None = None) -> None:
        with self._lock, closing(self._connect()) as db, db:
            db.execute("UPDATE operations SET status=?,ready=?,error=?,updated_at=? WHERE operation_id=?", (status, int(ready), error, self._now(), operation_id))


class Agent:
    def __init__(self, config: Config, vmrun: Vmrun | None = None, readiness: Readiness | None = None, drain: VncClientDrain | None = None):
        self.config = config
        self.vmrun = vmrun or Vmrun(config)
        self.drain = drain or VncClientDrain(config.vnc_port, config.vmx_path)
        self.readiness = readiness or Readiness(config, self.vmrun, self.drain)
        self.journal = Journal(config.db_path)

    def close(self) -> None:
        self.journal.close()

    def health(self) -> dict:
        return self.readiness.observe()

    def reset(self, operation_id: str) -> tuple[dict, int]:
        if not OPERATION_ID.fullmatch(operation_id):
            raise AgentError(400, "INVALID_OPERATION_ID", "operation_id 형식이 올바르지 않습니다.")
        result, created = self.journal.create_or_get(operation_id)
        if created:
            try:
                threading.Thread(target=self._reset_worker, args=(operation_id,), daemon=True).start()
            except RuntimeError:
                self.journal.set_status(operation_id, "FAILED", error="WORKER_UNAVAILABLE")
                raise AgentError(500, "WORKER_UNAVAILABLE", "초기화 작업을 시작할 수 없습니다.")
        return result, 202 if created else 200

    def _reset_worker(self, operation_id: str) -> None:
        self.journal.set_status(operation_id, "RUNNING")
        try:
            if not self.drain.drained():
                raise StepError("VNC_CLIENTS_ACTIVE")
            if self.vmrun.is_running():
                self.vmrun.stop()
            self.vmrun.revert()
            # Reverting a powered-on memory snapshot may already resume the VM.
            # Starting it again would fail and wrongly block the next lease.
            if not self.vmrun.is_running():
                self.vmrun.start()
            deadline = time.monotonic() + self.config.ready_timeout
            last_error = "READY_TIMEOUT"
            while time.monotonic() < deadline:
                if self.readiness.observe()["vm_ready"]:
                    if self.drain.drained():
                        self.journal.set_status(operation_id, "SUCCEEDED", ready=True)
                        return
                    last_error = "VNC_CLIENTS_ACTIVE"
                time.sleep(self.config.poll_interval)
            raise StepError(last_error)
        except StepError as exc:
            self.journal.set_status(operation_id, "FAILED", error=exc.code)
        except Exception:
            self.journal.set_status(operation_id, "FAILED", error="RESET_FAILED")

    def operation(self, operation_id: str) -> dict:
        result = self.journal.get(operation_id)
        if result is None:
            raise AgentError(404, "OPERATION_NOT_FOUND", "작업을 찾을 수 없습니다.")
        return result


def make_server(address: tuple[str, int], agent: Agent) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = "ONECLICK-Host-Agent/0.1"
        protocol_version = "HTTP/1.0"

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def log_message(self, _format: str, *_args: object) -> None:
            # Never write credentials or request content to the host console.
            pass

        def _dispatch(self, method: str) -> None:
            try:
                self._authorize()
                path = urlsplit(self.path).path
                if method == "GET" and path == "/internal/health":
                    self._json(200, agent.health())
                    return
                if method == "POST" and path == "/internal/vm/reset":
                    body = self._body()
                    if set(body) != {"operation_id"} or not isinstance(body["operation_id"], str):
                        raise AgentError(400, "INVALID_REQUEST", "operation_id 문자열만 필요합니다.")
                    result, status = agent.reset(body["operation_id"])
                    self._json(status, result)
                    return
                match = OPERATION_PATH.fullmatch(path)
                if method == "GET" and match:
                    self._json(200, agent.operation(match.group(1)))
                    return
                raise AgentError(404, "NOT_FOUND", "요청한 경로를 찾을 수 없습니다.")
            except AgentError as exc:
                self._json(exc.status, {"error": {"code": exc.code, "message": exc.message}})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                self._json(500, {"error": {"code": "INTERNAL_ERROR", "message": "내부 오류가 발생했습니다."}})

        def _authorize(self) -> None:
            value = self.headers.get("Authorization", "")
            prefix = "Bearer "
            supplied = value[len(prefix):] if value.startswith(prefix) else ""
            if not hmac.compare_digest(supplied, agent.config.token):
                raise AgentError(401, "UNAUTHORIZED", "인증이 필요합니다.")

        def _body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError as exc:
                raise AgentError(400, "INVALID_REQUEST", "요청 길이가 올바르지 않습니다.") from exc
            if length < 1 or length > 2048:
                raise AgentError(413, "INVALID_REQUEST", "요청 본문 크기가 올바르지 않습니다.")
            try:
                body = json.loads(self.rfile.read(length))
            except (ValueError, UnicodeDecodeError) as exc:
                raise AgentError(400, "INVALID_REQUEST", "JSON 형식이 올바르지 않습니다.") from exc
            if not isinstance(body, dict):
                raise AgentError(400, "INVALID_REQUEST", "JSON 객체가 필요합니다.")
            return body

        def _json(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(address, Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    config = Config.from_env()
    vmrun = Vmrun(config)
    try:
        if not vmrun.has_fixed_snapshot():
            raise StepError("VM_SNAPSHOT_MISSING")
    except Exception:
        # vmrun failures, including a timeout, may carry argv with the VM
        # encryption password in their exception context. Never print them.
        raise SystemExit("HOST_AGENT_PREFLIGHT_FAILED: Check the fixed VM password and clean snapshot.") from None
    agent = Agent(config, vmrun=vmrun)
    server = make_server((config.bind, config.port), agent)
    print(f"ONECLICK host agent listening on {config.bind}:{config.port}", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        agent.close()


if __name__ == "__main__":
    main()
