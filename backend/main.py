"""ONECLICK's single-VM coordination API.

The API owns leases and results. Only the separate, authenticated host agent
may operate VMware; this process never accepts a VM path from a browser.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse


COOKIE_NAME = "oneclick_browser"
VM_ID = "demo-01"
SCENARIO = "incident-response"
SESSION_PRUNE_BATCH = 250
SESSION_PRUNE_INTERVAL_SECONDS = 60


def utc(value: int | None = None) -> str:
    return datetime.fromtimestamp(value if value is not None else int(time.time()), timezone.utc).isoformat(
        timespec="seconds"
    ).replace("+00:00", "Z")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class Settings:
    public_origin: str
    database_path: Path
    host_agent_base_url: str = ""
    host_agent_token: str = ""
    vnc_host: str = ""
    vnc_port: int = 5901
    vnc_password: str = ""
    websockify_bin: str = "websockify"
    websockify_bind: str = "127.0.0.1"
    websockify_port: int = 6080
    internal_auth_token: str = ""
    session_duration_seconds: int = 1200
    reconnect_grace_seconds: int = 60
    browser_session_seconds: int = 3600
    prepare_timeout_seconds: int = 60
    reset_timeout_seconds: int = 180
    reconcile_interval_seconds: float = 1.0

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            public_origin=os.getenv("PUBLIC_ORIGIN", "http://127.0.0.1:8000").rstrip("/"),
            database_path=Path(os.getenv("DATABASE_PATH", "./var/oneclick.sqlite3")),
            host_agent_base_url=os.getenv("HOST_AGENT_BASE_URL", "").rstrip("/"),
            host_agent_token=os.getenv("HOST_AGENT_TOKEN", ""),
            vnc_host=os.getenv("VNC_HOST", ""),
            vnc_port=int(os.getenv("VNC_PORT", "5901")),
            vnc_password=os.getenv("VNC_PASSWORD", ""),
            websockify_bin=os.getenv("WEBSOCKIFY_BIN", "websockify"),
            websockify_bind=os.getenv("WEBSOCKIFY_BIND", "127.0.0.1"),
            websockify_port=int(os.getenv("WEBSOCKIFY_PORT", "6080")),
            internal_auth_token=os.getenv("INTERNAL_AUTH_TOKEN", ""),
            session_duration_seconds=int(os.getenv("SESSION_DURATION_SECONDS", "1200")),
            reconnect_grace_seconds=int(os.getenv("RECONNECT_GRACE_SECONDS", "60")),
        )

    def __post_init__(self) -> None:
        url = urlsplit(self.public_origin)
        if not url.hostname or url.scheme not in {"http", "https"} or url.path or url.query:
            raise ValueError("PUBLIC_ORIGIN must be an HTTP(S) origin without a path")
        if url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1", "testserver"}:
            raise ValueError("Public origins must use HTTPS")
        if self.session_duration_seconds <= 0 or self.browser_session_seconds <= 0:
            raise ValueError("Session durations must be positive")
        if not 1 <= self.vnc_port <= 65535:
            raise ValueError("VNC_PORT must be a valid port")
        if self.websockify_bind != "127.0.0.1" or not 1 <= self.websockify_port <= 65535:
            raise ValueError("websockify must bind to a valid 127.0.0.1 port")

    @property
    def configured(self) -> bool:
        return all(
            (
                self.host_agent_base_url,
                self.host_agent_token,
                self.vnc_host,
                self.vnc_password,
                self.internal_auth_token,
                self.websockify_bin,
            )
        )

    @property
    def websocket_origin(self) -> str:
        return ("wss" if self.public_origin.startswith("https:") else "ws") + self.public_origin[self.public_origin.index(":") :]


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    @contextmanager
    def transaction(self, *, write: bool = False):
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(descriptor)
            self.path.chmod(0o600)
            for suffix in ("-wal", "-shm", "-journal"):
                sidecar = Path(f"{self.path}{suffix}")
                if sidecar.exists():
                    sidecar.chmod(0o600)
        connection = self.connect()
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS browser_sessions (
                    token_hash TEXT PRIMARY KEY,
                    csrf_token TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS browser_sessions_expiry_idx
                    ON browser_sessions (expires_at);
                CREATE TABLE IF NOT EXISTS vm_slot (
                    id TEXT PRIMARY KEY CHECK (id = 'demo-01'),
                    status TEXT NOT NULL,
                    lease_id TEXT,
                    browser_hash TEXT,
                    operation_id TEXT,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS experiences (
                    session_id TEXT PRIMARY KEY,
                    lease_id TEXT NOT NULL UNIQUE,
                    browser_hash TEXT NOT NULL,
                    scenario TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    started_at INTEGER,
                    expires_at INTEGER,
                    ended_at INTEGER,
                    result_json TEXT
                );
                CREATE INDEX IF NOT EXISTS experiences_browser_idx
                    ON experiences (browser_hash, created_at DESC);
                CREATE TABLE IF NOT EXISTS idempotency_keys (
                    browser_hash TEXT NOT NULL,
                    route TEXT NOT NULL,
                    key TEXT NOT NULL,
                    request_hash TEXT NOT NULL,
                    status_code INTEGER NOT NULL,
                    response_json TEXT NOT NULL,
                    PRIMARY KEY (browser_hash, route, key)
                );
                CREATE TABLE IF NOT EXISTS reset_operations (
                    operation_id TEXT PRIMARY KEY,
                    lease_id TEXT,
                    status TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                """
            )
        finally:
            connection.close()
        with self.transaction(write=True) as connection:
            connection.execute(
                "INSERT OR IGNORE INTO vm_slot (id, status, updated_at) VALUES (?, 'ERROR', ?)",
                (VM_ID, int(time.time())),
            )

    @staticmethod
    def prune_expired_sessions(connection: sqlite3.Connection, now: int) -> int:
        """Remove a bounded batch of expired cookies and their replay keys."""
        rows = connection.execute(
            """SELECT token_hash FROM browser_sessions AS session
               WHERE expires_at <= ?
                 AND NOT EXISTS (
                   SELECT 1 FROM experiences AS experience
                   WHERE experience.browser_hash = session.token_hash
                     AND experience.status IN ('PREPARING', 'ACTIVE', 'RESETTING')
                 )
                 AND NOT EXISTS (
                   SELECT 1 FROM vm_slot AS slot
                   WHERE slot.browser_hash = session.token_hash
                     AND slot.status IN ('PREPARING', 'ACTIVE', 'RESETTING')
                 )
               ORDER BY expires_at LIMIT ?""",
            (now, SESSION_PRUNE_BATCH),
        ).fetchall()
        hashes = [row["token_hash"] for row in rows]
        if not hashes:
            return 0
        placeholders = ",".join("?" for _ in hashes)
        connection.execute(
            f"DELETE FROM idempotency_keys WHERE browser_hash IN ({placeholders})", hashes
        )
        connection.execute(
            f"DELETE FROM browser_sessions WHERE token_hash IN ({placeholders})", hashes
        )
        return len(hashes)


class HostAgentClient:
    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.host_agent_base_url
        self.token = settings.host_agent_token

    def _request(self, method: str, path: str, *, body: dict | None = None) -> dict:
        with httpx.Client(timeout=4) as client:
            response = client.request(
                method,
                self.base_url + path,
                headers={"Authorization": f"Bearer {self.token}"},
                json=body,
            )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid host-agent response")
        return data

    def health(self) -> bool:
        data = self._request("GET", "/internal/health")
        return data.get("ok") is True and data.get("vm_ready") is True

    def reset(self, operation_id: str) -> dict:
        return self._request("POST", "/internal/vm/reset", body={"operation_id": operation_id})

    def operation(self, operation_id: str) -> dict:
        return self._request("GET", f"/internal/operations/{operation_id}")


class WebsockifyBridge:
    """Own and drain the VNC WebSocket proxy as one process group."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.process: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def _listening(self) -> bool:
        try:
            with socket.create_connection(
                (self.settings.websockify_bind, self.settings.websockify_port), timeout=0.2
            ):
                return True
        except OSError:
            return False

    def _vnc_reachable(self) -> bool:
        """Check the server-to-host path without sending a VNC password."""
        try:
            with socket.create_connection(
                (self.settings.vnc_host, self.settings.vnc_port), timeout=1
            ) as connection:
                connection.settimeout(1)
                banner = b""
                while len(banner) < 12:
                    chunk = connection.recv(12 - len(banner))
                    if not chunk:
                        break
                    banner += chunk
            return re.fullmatch(rb"RFB [0-9]{3}\.[0-9]{3}\n", banner) is not None
        except OSError:
            return False

    def healthy(self) -> bool:
        with self.lock:
            return (
                self.process is not None
                and self.process.poll() is None
                and self._listening()
                and self._vnc_reachable()
            )

    def drain(self) -> bool:
        with self.lock:
            process = self.process
            if process is not None and process.poll() is not None:
                # The parent vanished without our shutdown; child sockets cannot be proven closed.
                self.process = None
                return False
            if process is not None:
                try:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGTERM)
                    else:
                        process.terminate()
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait(timeout=5)
                except ProcessLookupError:
                    pass
            self.process = None
            # An unknown listener after a restart must never be treated as drained.
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if not self._listening():
                    return True
                time.sleep(0.1)
            return False

    def open(self) -> bool:
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                return self._listening()
            if self._listening() or not self._vnc_reachable():
                return False
            try:
                command = [
                    self.settings.websockify_bin,
                    f"{self.settings.websockify_bind}:{self.settings.websockify_port}",
                    f"{self.settings.vnc_host}:{self.settings.vnc_port}",
                ]
                if sys.platform.startswith("linux"):
                    executable = shutil.which(self.settings.websockify_bin)
                    if executable is None:
                        return False
                    # The WSL launcher can be killed without FastAPI's shutdown
                    # hook running. Tie the proxy's lifetime to this API PID.
                    command = [
                        sys.executable,
                        str(Path(__file__).with_name("websockify_child.py")),
                        str(os.getpid()),
                        os.path.abspath(executable),
                        *command[1:],
                    ]
                self.process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=(os.name == "posix"),
                )
            except OSError:
                self.process = None
                return False
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    self.process = None
                    return False
                if self._listening():
                    return True
                time.sleep(0.1)
            if os.name == "posix":
                os.killpg(self.process.pid, signal.SIGTERM)
            else:
                self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    os.killpg(self.process.pid, signal.SIGKILL)
                else:
                    self.process.kill()
                self.process.wait(timeout=2)
            self.process = None
            return False


class Coordinator:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        agent: Any | None,
        bridge: Any | None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.db = db
        self.settings = settings
        self.agent = agent
        self.bridge = bridge
        self.clock = clock
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.agent_healthy = False
        self.agent_health_failures = 0
        self.pending_retry_id: str | None = None
        self.pending_retry_failures = 0
        self.pending_retry_at = 0
        self.next_session_prune_at = 0

    def now(self) -> int:
        return int(self.clock())

    def boot(self, *, worker: bool = True) -> None:
        """A restart always invalidates old control before requesting a reset."""
        now = self.now()
        self.agent_healthy = False
        self.agent_health_failures = 0
        self.pending_retry_id = None
        self.pending_retry_failures = 0
        self.pending_retry_at = 0
        with self.db.transaction(write=True) as connection:
            connection.execute(
                """UPDATE experiences SET status = 'ENDED', ended_at = COALESCE(ended_at, ?),
                   result_json = COALESCE(result_json, ?)
                   WHERE status IN ('PREPARING', 'ACTIVE', 'RESETTING')""",
                (now, json.dumps({"status": "interrupted", "score": None})),
            )
            removed = self.db.prune_expired_sessions(connection, now)
            if not self.settings.configured or self.agent is None or self.bridge is None:
                connection.execute(
                    """UPDATE vm_slot SET status = 'ERROR', lease_id = NULL,
                       browser_hash = NULL, operation_id = NULL, updated_at = ? WHERE id = ?""",
                    (now, VM_ID),
                )
            else:
                self._schedule_reset(connection, lease_id=None, now=now)
        self.next_session_prune_at = now + (5 if removed == SESSION_PRUNE_BATCH else SESSION_PRUNE_INTERVAL_SECONDS)
        if worker:
            self.thread = threading.Thread(target=self._run, name="vm-reconciler", daemon=True)
            self.thread.start()

    def close(self) -> None:
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=10)
        if self.bridge is not None:
            self.bridge.drain()

    def _run(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception:
                # Stay fail-closed. A later tick may recover a transient agent error.
                pass
            self.stop_event.wait(self.settings.reconcile_interval_seconds)

    def _schedule_reset(self, connection: sqlite3.Connection, lease_id: str | None, now: int) -> str:
        operation_id = secrets.token_urlsafe(18)
        connection.execute(
            """INSERT INTO reset_operations
               (operation_id, lease_id, status, created_at, updated_at)
               VALUES (?, ?, 'PENDING', ?, ?)""",
            (operation_id, lease_id, now, now),
        )
        connection.execute(
            """UPDATE vm_slot SET status = 'RESETTING', lease_id = ?,
               browser_hash = NULL, operation_id = ?, updated_at = ? WHERE id = ?""",
            (lease_id, operation_id, now, VM_ID),
        )
        if lease_id is not None:
            connection.execute(
                """UPDATE experiences SET status = 'RESETTING',
                   ended_at = COALESCE(ended_at, ?),
                   result_json = COALESCE(result_json, ?)
                   WHERE lease_id = ? AND status IN ('PREPARING', 'ACTIVE')""",
                (now, json.dumps({"status": "pending", "score": None}), lease_id),
            )
        return operation_id

    def _finish_reset(self, operation_id: str, *, success: bool) -> None:
        now = self.now()
        with self.db.transaction(write=True) as connection:
            slot = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
            if slot["status"] != "RESETTING" or slot["operation_id"] != operation_id:
                return
            connection.execute(
                "UPDATE reset_operations SET status = ?, updated_at = ? WHERE operation_id = ?",
                ("SUCCEEDED" if success else "FAILED", now, operation_id),
            )
            if success:
                if slot["lease_id"] is not None:
                    connection.execute(
                        "UPDATE experiences SET status = 'ENDED' WHERE lease_id = ?",
                        (slot["lease_id"],),
                    )
                connection.execute(
                    """UPDATE vm_slot SET status = 'READY', lease_id = NULL,
                       browser_hash = NULL, operation_id = NULL, updated_at = ? WHERE id = ?""",
                    (now, VM_ID),
                )
            else:
                if slot["lease_id"] is not None:
                    connection.execute(
                        """UPDATE experiences SET status = 'ENDED', result_json = ?
                           WHERE lease_id = ?""",
                        (json.dumps({"status": "reset_failed", "score": None}), slot["lease_id"]),
                    )
                connection.execute(
                    "UPDATE vm_slot SET status = 'ERROR', updated_at = ? WHERE id = ?",
                    (now, VM_ID),
                )
        self.agent_healthy = success
        self.agent_health_failures = 0

    def _check_live_health(self) -> bool:
        """Return true only after a persistent host failure or any bridge failure."""
        if self.bridge is None or not self.bridge.healthy():
            self.agent_healthy = False
            return True
        try:
            self.agent_healthy = self.agent is not None and self.agent.health()
        except Exception:
            self.agent_healthy = False
        if self.agent_healthy:
            self.agent_health_failures = 0
            return False
        self.agent_health_failures += 1
        return self.agent_health_failures >= 3

    def _defer_pending_reset(self, operation_id: str, now: int) -> None:
        # Retry the same operation ID: the host agent journals it, so an HTTP
        # timeout after acceptance cannot start a second VMware reset.
        if self.pending_retry_id != operation_id:
            self.pending_retry_id = operation_id
            self.pending_retry_failures = 0
        self.pending_retry_failures += 1
        delay = min(1 << min(self.pending_retry_failures - 1, 5), 30)
        self.pending_retry_at = now + delay

    def tick(self) -> None:
        now = self.now()
        if now >= self.next_session_prune_at:
            with self.db.transaction(write=True) as connection:
                removed = self.db.prune_expired_sessions(connection, now)
            self.next_session_prune_at = now + (5 if removed == SESSION_PRUNE_BATCH else SESSION_PRUNE_INTERVAL_SECONDS)
        with self.db.transaction() as connection:
            slot = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
            operation = None
            if slot["operation_id"]:
                operation = connection.execute(
                    "SELECT * FROM reset_operations WHERE operation_id = ?",
                    (slot["operation_id"],),
                ).fetchone()
        if slot["status"] == "READY":
            if self._check_live_health():
                with self.db.transaction(write=True) as connection:
                    current = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
                    if current["status"] == "READY":
                        connection.execute(
                            "UPDATE vm_slot SET status = 'ERROR', updated_at = ? WHERE id = ?",
                            (now, VM_ID),
                        )
        elif slot["status"] == "PREPARING":
            with self.db.transaction() as connection:
                experience = connection.execute(
                    "SELECT * FROM experiences WHERE lease_id = ?", (slot["lease_id"],)
                ).fetchone()
            if experience is None:
                return
            try:
                ready = self.agent is not None and self.agent.health()
            except Exception:
                ready = False
            if ready:
                with self.db.transaction(write=True) as connection:
                    current = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
                    if current["status"] == "PREPARING" and current["lease_id"] == slot["lease_id"]:
                        expires_at = now + self.settings.session_duration_seconds
                        connection.execute(
                            "UPDATE experiences SET status = 'ACTIVE', started_at = ?, expires_at = ? WHERE lease_id = ?",
                            (now, expires_at, slot["lease_id"]),
                        )
                        connection.execute(
                            "UPDATE vm_slot SET status = 'ACTIVE', updated_at = ? WHERE id = ?",
                            (now, VM_ID),
                        )
            elif now - experience["created_at"] >= self.settings.prepare_timeout_seconds:
                with self.db.transaction(write=True) as connection:
                    current = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
                    if current["status"] == "PREPARING" and current["lease_id"] == slot["lease_id"]:
                        self._schedule_reset(connection, slot["lease_id"], now)
        elif slot["status"] == "ACTIVE":
            if self._check_live_health():
                with self.db.transaction(write=True) as connection:
                    current = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
                    if current["status"] == "ACTIVE" and current["lease_id"] == slot["lease_id"]:
                        self._schedule_reset(connection, slot["lease_id"], now)
                return
            with self.db.transaction() as connection:
                experience = connection.execute(
                    "SELECT expires_at FROM experiences WHERE lease_id = ?", (slot["lease_id"],)
                ).fetchone()
            if experience is not None and experience["expires_at"] <= now:
                with self.db.transaction(write=True) as connection:
                    current = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
                    if current["status"] == "ACTIVE" and current["lease_id"] == slot["lease_id"]:
                        self._schedule_reset(connection, slot["lease_id"], now)
        elif slot["status"] == "RESETTING" and operation is not None:
            startup_pending = operation["lease_id"] is None and operation["status"] == "PENDING"
            timeout_origin = (
                operation["updated_at"]
                if operation["lease_id"] is None and operation["status"] == "RUNNING"
                else operation["created_at"]
            )
            if self.agent is None or self.bridge is None or (
                not startup_pending and now - timeout_origin >= self.settings.reset_timeout_seconds
            ):
                self._finish_reset(operation["operation_id"], success=False)
                return
            if startup_pending and self.pending_retry_id == operation["operation_id"] and now < self.pending_retry_at:
                return
            try:
                if operation["status"] == "PENDING":
                    if not self.bridge.drain():
                        self._finish_reset(operation["operation_id"], success=False)
                        return
                    data = self.agent.reset(operation["operation_id"])
                else:
                    data = self.agent.operation(operation["operation_id"])
            except Exception:
                if startup_pending:
                    self._defer_pending_reset(operation["operation_id"], now)
                return
            if not isinstance(data, dict):
                self._finish_reset(operation["operation_id"], success=False)
                return
            status = data.get("status")
            if data.get("operation_id") != operation["operation_id"]:
                self._finish_reset(operation["operation_id"], success=False)
                return
            if startup_pending:
                self.pending_retry_id = None
                self.pending_retry_failures = 0
                self.pending_retry_at = 0
            if status == "SUCCEEDED":
                ready = data.get("ready") is True
                if ready:
                    try:
                        ready = self.bridge.open()
                    except Exception:
                        ready = False
                if not ready:
                    self.bridge.drain()
                self._finish_reset(operation["operation_id"], success=ready)
            elif status == "FAILED":
                self._finish_reset(operation["operation_id"], success=False)
            elif status in {"PENDING", "RUNNING"}:
                with self.db.transaction(write=True) as connection:
                    connection.execute(
                        """UPDATE reset_operations SET status = 'RUNNING', updated_at = ?
                           WHERE operation_id = ? AND status = 'PENDING'""",
                        (now, operation["operation_id"]),
                    )
            else:
                self._finish_reset(operation["operation_id"], success=False)


def session_view(row: sqlite3.Row) -> dict:
    return {
        "session_id": row["session_id"],
        "lease_id": row["lease_id"],
        "status": row["status"],
        "scenario": row["scenario"],
        "expires_at": utc(row["expires_at"]) if row["expires_at"] is not None else None,
    }


def create_app(
    settings: Settings | None = None,
    *,
    agent: Any | None = None,
    bridge: Any | None = None,
    clock: Callable[[], float] = time.time,
    background_worker: bool = True,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if os.name == "posix":
        previous_umask = os.umask(0o077)
        os.umask(previous_umask | 0o077)
    db = Database(settings.database_path)
    db.initialize()
    if agent is None and settings.host_agent_base_url and settings.host_agent_token:
        agent = HostAgentClient(settings)
    if bridge is None:
        bridge = WebsockifyBridge(settings)
    coordinator = Coordinator(db, settings, agent, bridge, clock)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        coordinator.boot(worker=background_worker)
        try:
            yield
        finally:
            coordinator.close()

    app = FastAPI(title="ONECLICK API", lifespan=lifespan)
    app.state.db = db
    app.state.coordinator = coordinator

    @app.exception_handler(ApiError)
    async def api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status,
            content={"error": {"code": exc.code, "message": exc.message}},
            headers={"Cache-Control": "no-store"},
        )

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(("/api/", "/internal/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    def require_origin(request: Request) -> None:
        if request.headers.get("origin") != settings.public_origin:
            raise ApiError(403, "ORIGIN_DENIED", "허용되지 않은 접속 출처입니다.")

    def browser(request: Request, *, csrf: bool = False) -> sqlite3.Row:
        token = request.cookies.get(COOKIE_NAME)
        if not token:
            raise ApiError(401, "SESSION_REQUIRED", "브라우저 세션이 필요합니다.")
        with db.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM browser_sessions WHERE token_hash = ?", (digest(token),)
            ).fetchone()
        if row is None or row["expires_at"] <= coordinator.now():
            raise ApiError(401, "SESSION_REQUIRED", "브라우저 세션이 만료됐습니다.")
        if csrf:
            require_origin(request)
            given = request.headers.get("X-CSRF-Token", "")
            if not hmac.compare_digest(given, row["csrf_token"]):
                raise ApiError(403, "CSRF_DENIED", "CSRF 토큰이 필요합니다.")
        return row

    def idempotency_key(request: Request) -> str:
        key = request.headers.get("Idempotency-Key", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", key):
            raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "유효한 Idempotency-Key가 필요합니다.")
        return key

    def replay(
        connection: sqlite3.Connection, user_hash: str, route: str, key: str, request_hash: str
    ) -> tuple[int, dict] | None:
        row = connection.execute(
            """SELECT request_hash, status_code, response_json FROM idempotency_keys
               WHERE browser_hash = ? AND route = ? AND key = ?""",
            (user_hash, route, key),
        ).fetchone()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "같은 키에 다른 요청을 사용할 수 없습니다.")
        return row["status_code"], json.loads(row["response_json"])

    def remember(
        connection: sqlite3.Connection,
        user_hash: str,
        route: str,
        key: str,
        request_hash: str,
        status_code: int,
        body: dict,
    ) -> None:
        connection.execute(
            """INSERT INTO idempotency_keys
               (browser_hash, route, key, request_hash, status_code, response_json)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user_hash, route, key, request_hash, status_code, json.dumps(body)),
        )

    @app.get("/health")
    def health() -> dict:
        with db.transaction() as connection:
            connection.execute("SELECT 1").fetchone()
        return {"ok": True}

    @app.post("/api/browser-session")
    def browser_session(request: Request) -> JSONResponse:
        require_origin(request)
        now = coordinator.now()
        token = request.cookies.get(COOKIE_NAME)
        row = None
        if token:
            with db.transaction() as connection:
                row = connection.execute(
                    "SELECT * FROM browser_sessions WHERE token_hash = ?", (digest(token),)
                ).fetchone()
        if row is None or row["expires_at"] <= now:
            token = secrets.token_urlsafe(32)
            csrf_token = secrets.token_urlsafe(32)
            with db.transaction(write=True) as connection:
                connection.execute(
                    """INSERT INTO browser_sessions
                       (token_hash, csrf_token, created_at, expires_at) VALUES (?, ?, ?, ?)""",
                    (digest(token), csrf_token, now, now + settings.browser_session_seconds),
                )
        else:
            csrf_token = row["csrf_token"]
        response = JSONResponse({"csrf_token": csrf_token, "server_time": utc(now)})
        response.set_cookie(
            COOKIE_NAME,
            token,
            max_age=settings.browser_session_seconds,
            httponly=True,
            secure=settings.public_origin.startswith("https:"),
            samesite="lax",
            path="/",
        )
        return response

    @app.get("/api/availability")
    def availability() -> dict:
        with db.transaction() as connection:
            slot = connection.execute("SELECT status FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
        return {
            "vm_status": slot["status"],
            "available": slot["status"] == "READY" and bridge.healthy() and coordinator.agent_healthy,
            "server_time": utc(coordinator.now()),
        }

    @app.post("/api/session/start")
    async def start(request: Request) -> JSONResponse:
        user = browser(request, csrf=True)
        key = idempotency_key(request)
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "BAD_JSON", "JSON 객체가 필요합니다.")
        if not isinstance(body, dict) or body.get("scenario") != SCENARIO:
            raise ApiError(400, "BAD_SCENARIO", "지원하지 않는 시나리오입니다.")
        if not settings.configured or agent is None:
            raise ApiError(503, "VM_UNAVAILABLE", "체험 VM 연결이 준비되지 않았습니다.")
        if not bridge.healthy():
            raise ApiError(503, "VM_UNAVAILABLE", "체험 화면 연결이 준비되지 않았습니다.")
        try:
            agent_ready = agent.health()
        except Exception:
            agent_ready = False
        coordinator.agent_healthy = agent_ready
        if not agent_ready:
            raise ApiError(503, "VM_UNAVAILABLE", "체험 VM 연결이 준비되지 않았습니다.")
        request_hash = digest(json.dumps({"scenario": SCENARIO}, sort_keys=True))
        now = coordinator.now()
        with db.transaction(write=True) as connection:
            old = replay(connection, user["token_hash"], "start", key, request_hash)
            if old is not None:
                return JSONResponse(old[1], status_code=old[0])
            existing = connection.execute(
                """SELECT * FROM experiences WHERE browser_hash = ?
                   AND status IN ('PREPARING', 'ACTIVE') ORDER BY rowid DESC LIMIT 1""",
                (user["token_hash"],),
            ).fetchone()
            if existing is not None:
                result = {"session": session_view(existing), "server_time": utc(now)}
                remember(connection, user["token_hash"], "start", key, request_hash, 200, result)
                return JSONResponse(result, status_code=200)
            slot = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
            if slot["status"] != "READY":
                raise ApiError(409, "VM_BUSY", "체험 VM을 지금 사용할 수 없습니다.")
            session_id = secrets.token_urlsafe(18)
            lease_id = secrets.token_urlsafe(18)
            connection.execute(
                """INSERT INTO experiences
                   (session_id, lease_id, browser_hash, scenario, status, created_at)
                   VALUES (?, ?, ?, ?, 'PREPARING', ?)""",
                (session_id, lease_id, user["token_hash"], SCENARIO, now),
            )
            connection.execute(
                """UPDATE vm_slot SET status = 'PREPARING', lease_id = ?,
                   browser_hash = ?, operation_id = NULL, updated_at = ? WHERE id = ?""",
                (lease_id, user["token_hash"], now, VM_ID),
            )
            experience = connection.execute(
                "SELECT * FROM experiences WHERE session_id = ?", (session_id,)
            ).fetchone()
            result = {"session": session_view(experience), "server_time": utc(now)}
            remember(connection, user["token_hash"], "start", key, request_hash, 202, result)
        return JSONResponse(result, status_code=202)

    @app.get("/api/session/current")
    def current(request: Request) -> dict:
        user = browser(request)
        with db.transaction() as connection:
            experience = connection.execute(
                """SELECT * FROM experiences WHERE browser_hash = ?
                   AND status IN ('PREPARING', 'ACTIVE', 'RESETTING')
                   ORDER BY rowid DESC LIMIT 1""",
                (user["token_hash"],),
            ).fetchone()
        return {
            "session": session_view(experience) if experience is not None else None,
            "server_time": utc(coordinator.now()),
        }

    @app.post("/api/session/desktop-access")
    async def desktop_access(request: Request) -> dict:
        user = browser(request, csrf=True)
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "BAD_JSON", "JSON 객체가 필요합니다.")
        lease_id = body.get("lease_id") if isinstance(body, dict) else None
        if not isinstance(lease_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,40}", lease_id):
            raise ApiError(400, "LEASE_REQUIRED", "유효한 lease_id가 필요합니다.")
        now = coordinator.now()
        with db.transaction() as connection:
            slot = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
            experience = connection.execute(
                "SELECT * FROM experiences WHERE lease_id = ? AND browser_hash = ?",
                (lease_id, user["token_hash"]),
            ).fetchone()
        if (
            slot["status"] != "ACTIVE"
            or slot["lease_id"] != lease_id
            or experience is None
            or experience["status"] != "ACTIVE"
            or experience["expires_at"] is None
            or experience["expires_at"] <= now
            or not settings.configured
        ):
            raise ApiError(409, "DESKTOP_UNAVAILABLE", "체험 화면이 준비되지 않았습니다.")
        return {
            "websocket_url": f"{settings.websocket_origin}/ws/desktop?lease_id={experience['lease_id']}",
            "vnc_credentials": {"password": settings.vnc_password},
        }

    @app.post("/api/session/end")
    async def end(request: Request) -> JSONResponse:
        user = browser(request, csrf=True)
        key = idempotency_key(request)
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "BAD_JSON", "JSON 객체가 필요합니다.")
        lease_id = body.get("lease_id") if isinstance(body, dict) else None
        if not isinstance(lease_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,40}", lease_id):
            raise ApiError(400, "LEASE_REQUIRED", "유효한 lease_id가 필요합니다.")
        request_hash = digest(json.dumps({"lease_id": lease_id}, sort_keys=True))
        now = coordinator.now()
        with db.transaction(write=True) as connection:
            old = replay(connection, user["token_hash"], "end", key, request_hash)
            if old is not None:
                return JSONResponse(old[1], status_code=old[0])
            experience = connection.execute(
                "SELECT * FROM experiences WHERE lease_id = ? AND browser_hash = ?",
                (lease_id, user["token_hash"]),
            ).fetchone()
            if experience is None:
                raise ApiError(403, "LEASE_DENIED", "이 사용권에 접근할 수 없습니다.")
            if experience["status"] in {"RESETTING", "ENDED"}:
                result = {"session": session_view(experience), "server_time": utc(now)}
                remember(connection, user["token_hash"], "end", key, request_hash, 200, result)
                return JSONResponse(result, status_code=200)
            slot = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
            if slot["lease_id"] != lease_id or slot["status"] not in {"ACTIVE", "PREPARING"}:
                raise ApiError(409, "STALE_LEASE", "이전 체험의 사용권입니다.")
            coordinator._schedule_reset(connection, lease_id, now)
            experience = connection.execute(
                "SELECT * FROM experiences WHERE lease_id = ?", (lease_id,)
            ).fetchone()
            result = {"session": session_view(experience), "server_time": utc(now)}
            remember(connection, user["token_hash"], "end", key, request_hash, 202, result)
        return JSONResponse(result, status_code=202)

    @app.get("/api/session/result")
    def result(request: Request) -> dict:
        user = browser(request)
        with db.transaction() as connection:
            experience = connection.execute(
                """SELECT * FROM experiences WHERE browser_hash = ?
                   ORDER BY rowid DESC LIMIT 1""",
                (user["token_hash"],),
            ).fetchone()
        if experience is None:
            return {"result": None, "server_time": utc(coordinator.now())}
        if experience["status"] != "ENDED":
            raise ApiError(409, "RESULT_PENDING", "결과를 준비 중입니다.")
        return {
            "result": {
                "session_id": experience["session_id"],
                **json.loads(experience["result_json"] or '{"status":"pending","score":null}'),
            },
            "server_time": utc(coordinator.now()),
        }

    @app.get("/internal/desktop-auth")
    def desktop_auth(request: Request) -> Response:
        expected = settings.internal_auth_token
        if not expected or not hmac.compare_digest(request.headers.get("X-Internal-Auth", ""), expected):
            raise ApiError(403, "INTERNAL_DENIED", "내부 인증에 실패했습니다.")
        user = browser(request)
        require_origin(request)
        original = urlsplit(request.headers.get("X-Original-URI", ""))
        values = parse_qs(original.query).get("lease_id", [])
        if original.path != "/ws/desktop" or len(values) != 1:
            raise ApiError(403, "LEASE_DENIED", "유효한 화면 사용권이 아닙니다.")
        with db.transaction() as connection:
            slot = connection.execute("SELECT * FROM vm_slot WHERE id = ?", (VM_ID,)).fetchone()
            experience = connection.execute(
                "SELECT * FROM experiences WHERE lease_id = ? AND browser_hash = ?",
                (values[0], user["token_hash"]),
            ).fetchone()
        if (
            slot["status"] != "ACTIVE"
            or slot["lease_id"] != values[0]
            or experience is None
            or experience["status"] != "ACTIVE"
            or experience["expires_at"] is None
            or experience["expires_at"] <= coordinator.now()
        ):
            raise ApiError(403, "LEASE_DENIED", "이 화면에 접근할 수 없습니다.")
        return Response(status_code=204)

    return app


app = create_app()
