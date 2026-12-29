"""Bounded requests to one configured private VMware host agent."""

import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit
from uuid import UUID

MAX_RESPONSE_BYTES = 64 * 1024
PRIVATE_NETWORKS = tuple(
    ipaddress.IPv4Network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "100.64.0.0/10")
)
STATUSES = {"PENDING", "RUNNING", "SUCCEEDED", "FAILED"}
HEALTH_FIELDS = ("ok", "vm_running", "vnc_ready", "app_ready", "vm_ready")


class AgentUnavailable(Exception):
    def __init__(self) -> None:
        super().__init__("Host agent is unavailable.")


def validate_agent_url(value: str) -> str:
    """Require a fixed canonical IPv4 origin; never resolve browser-controlled hosts."""
    message = "Host agent URL must be a private HTTP(S) IPv4 origin."
    if not isinstance(value, str) or not re.fullmatch(r"https?://[0-9.]+(?::[0-9]{1,5})?", value):
        raise ValueError(message)
    try:
        parsed = urlsplit(value)
        address = ipaddress.IPv4Address(parsed.hostname)
        if str(address) != parsed.hostname or not any(address in net for net in PRIVATE_NETWORKS):
            raise ValueError
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError
    except ValueError, TypeError:
        raise ValueError(message) from None
    return value


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


class HostAgentClient:
    def __init__(self, settings) -> None:
        self._origin = urlsplit(validate_agent_url(settings.host_agent_base_url))
        self._token = settings.host_agent_token.get_secret_value()
        if len(self._token) < 32 or any(not 33 <= ord(char) <= 126 for char in self._token):
            raise ValueError("Host agent token must contain at least 32 visible ASCII characters.")
        self._timeout = float(settings.host_agent_timeout_seconds)
        if not 0 < self._timeout <= 60:
            raise ValueError("Host agent request timeout must be between zero and 60 seconds.")

    @staticmethod
    def _operation_id(value: str) -> str:
        try:
            if not isinstance(value, str) or str(UUID(value)) != value:
                raise ValueError
        except ValueError, AttributeError:
            raise AgentUnavailable() from None
        return value

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        deadline = time.monotonic() + self._timeout
        port = self._origin.port or (443 if self._origin.scheme == "https" else 80)
        connection = http.client.HTTPConnection(self._origin.hostname, port, timeout=self._timeout)
        timer = None
        try:
            # Connect explicitly so the deadline watchdog retains the socket even
            # when HTTPConnection relinquishes it for a Connection: close response.
            peer = socket.create_connection((self._origin.hostname, port), timeout=self._timeout)
            connection.sock = peer
            remaining = deadline - time.monotonic()
            if peer is None or remaining <= 0:
                raise AgentUnavailable()
            peer.settimeout(remaining)

            def stop_at_deadline() -> None:
                try:
                    peer.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                peer.close()

            timer = threading.Timer(remaining, stop_at_deadline)
            timer.name = "agent-deadline-watchdog"
            timer.daemon = True
            timer.start()
            if self._origin.scheme == "https":
                # Socket creation and TLS share the same deadline, and the watchdog
                # always closes the current socket after wrapping transfers its fd.
                peer = ssl.create_default_context().wrap_socket(
                    peer, server_hostname=self._origin.hostname, do_handshake_on_connect=False
                )
                connection.sock = peer
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AgentUnavailable()
                peer.settimeout(remaining)
                peer.do_handshake()
            payload = json.dumps(body).encode("utf-8") if body is not None else None
            headers = {
                "Authorization": "Bearer " + self._token,
                "Accept": "application/json",
                "Connection": "close",
            }
            if payload is not None:
                headers["Content-Type"] = "application/json"
            connection.request(method, path, body=payload, headers=headers)
            with connection.getresponse() as response:
                accepted = {200, 202} if method == "POST" else {200}
                if response.status not in accepted:
                    raise AgentUnavailable()
                if (
                    response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                    != "application/json"
                ):
                    raise AgentUnavailable()
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise AgentUnavailable()
                size = response.getheader("Content-Length")
                if size is not None and (not size.isdecimal() or int(size) > MAX_RESPONSE_BYTES):
                    raise AgentUnavailable()
                transfer_encoding = response.getheader("Transfer-Encoding")
                if transfer_encoding is not None and (
                    size is not None or transfer_encoding.strip().lower() != "chunked"
                ):
                    raise AgentUnavailable()
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            # Bounded read(amt) can return a short body on EOF without raising
            # IncompleteRead, even when Content-Length promised more bytes.
            if (
                len(raw) > MAX_RESPONSE_BYTES
                or (size is not None and len(raw) != int(size))
                or time.monotonic() >= deadline
            ):
                raise AgentUnavailable()
            result = json.loads(raw, object_pairs_hook=_unique_object)
            if not isinstance(result, dict):
                raise AgentUnavailable()
            return result
        except OSError, http.client.HTTPException, ValueError, UnicodeError, AgentUnavailable:
            raise AgentUnavailable() from None
        finally:
            if timer is not None:
                timer.cancel()
                timer.join()
            connection.close()

    def health(self) -> dict:
        result = self._request("GET", "/internal/health")
        if any(type(result.get(name)) is not bool for name in HEALTH_FIELDS):
            raise AgentUnavailable()
        if (
            (result["vnc_ready"] and not result["vm_running"])
            or (result["app_ready"] and not result["vnc_ready"])
            or result["vm_ready"] is not all(result[name] for name in HEALTH_FIELDS[:-1])
        ):
            raise AgentUnavailable()
        return {name: result[name] for name in HEALTH_FIELDS}

    def _operation(self, result: dict, operation_id: str) -> dict:
        if (
            result.get("operation_id") != operation_id
            or not isinstance(result.get("status"), str)
            or result["status"] not in STATUSES
            or type(result.get("ready")) is not bool
        ):
            raise AgentUnavailable()
        if result["ready"] is not (result["status"] == "SUCCEEDED"):
            raise AgentUnavailable()
        response = {name: result[name] for name in ("operation_id", "status", "ready")}
        if "error" in result:
            error = result["error"]
            if not isinstance(error, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", error):
                raise AgentUnavailable()
            response["error"] = error
        return response

    def reset(self, operation_id: str) -> dict:
        operation_id = self._operation_id(operation_id)
        return self._operation(
            self._request("POST", "/internal/vm/reset", {"operation_id": operation_id}),
            operation_id,
        )

    def operation(self, operation_id: str) -> dict:
        operation_id = self._operation_id(operation_id)
        return self._operation(
            self._request("GET", "/internal/operations/" + operation_id), operation_id
        )
