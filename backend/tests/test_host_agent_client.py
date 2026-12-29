import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.host_agent import MAX_RESPONSE_BYTES, AgentUnavailable, HostAgentClient, validate_agent_url

TOKEN = "synthetic-host-agent-test-secret-at-least-32-characters"
HEALTH = {name: True for name in ("ok", "vm_running", "vnc_ready", "app_ready", "vm_ready")}


@contextmanager
def http_agent(respond):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.respond()

        def do_POST(self):
            self.respond()

        def respond(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            requests.append((self.command, self.path, self.headers.get("Authorization"), body))
            try:
                respond(self)
            except BrokenPipeError, ConnectionResetError:
                pass

        def log_message(self, _format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        settings = SimpleNamespace(
            host_agent_base_url=f"http://127.0.0.1:{server.server_port}",
            host_agent_token=SecretStr(TOKEN),
            host_agent_timeout_seconds=1,
        )
        yield settings, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        assert not thread.is_alive()


def reply(handler, data, status=200, headers=None):
    raw = json.dumps(data).encode() if not isinstance(data, bytes) else data
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(raw)))
    for name, value in (headers or {}).items():
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(raw)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9000",
        "https://10.1.2.3",
        "http://172.16.0.1:9000",
        "http://192.168.1.2",
        "http://100.64.0.2:9000",
    ],
)
def test_fixed_private_origin_is_accepted(url):
    assert validate_agent_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://8.8.8.8",
        "http://localhost:9000",
        "http://10.1.2.3/",
        "http://10.1.2.3/path",
        "http://user:password@127.0.0.1",
        "http://127.0.0.1?",
        "http://127.0.0.1#",
        "http://127.0.0.1:0",
        "http://127.0.0.1:65536",
        "http://169.254.169.254",
        "http://100.128.0.1",
        "http://127.1",
        "http://0177.0.0.1",
        "http://[::1]",
        "\x00http://127.0.0.1",
        "http://127.0.0.1\n",
        "file:///private/path",
    ],
)
def test_agent_origin_rejects_remote_dynamic_and_ambiguous_destinations(url):
    with pytest.raises(ValueError, match="private HTTP"):
        validate_agent_url(url)


def test_agent_contract_and_authentication_without_proxy_environment(monkeypatch):
    operation_id = str(uuid4())

    def respond(handler):
        if handler.path == "/internal/health":
            reply(handler, {**HEALTH, "unexpected": "must-not-propagate"})
        else:
            reply(
                handler,
                {"operation_id": operation_id, "status": "SUCCEEDED", "ready": True},
                202 if handler.command == "POST" else 200,
            )

    monkeypatch.setenv("HTTP_PROXY", "http://192.0.2.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://192.0.2.1:1")
    with http_agent(respond) as (settings, requests):
        client = HostAgentClient(settings)
        assert client.health() == HEALTH
        assert client.reset(operation_id)["ready"] is True
        assert client.operation(operation_id)["status"] == "SUCCEEDED"
        assert [(method, path) for method, path, _, _ in requests] == [
            ("GET", "/internal/health"),
            ("POST", "/internal/vm/reset"),
            ("GET", "/internal/operations/" + operation_id),
        ]
        assert all(auth == "Bearer " + TOKEN for _, _, auth, _ in requests)
        assert json.loads(requests[1][3]) == {"operation_id": operation_id}


@pytest.mark.parametrize("endpoint", ["health", "operation"])
@pytest.mark.parametrize("framing", ["fixed", "chunked", "incomplete-chunk"])
def test_complete_json_with_truncated_http_framing_fails_closed(endpoint, framing):
    operation_id = str(uuid4())
    payload = (
        HEALTH
        if endpoint == "health"
        else {"operation_id": operation_id, "status": "SUCCEEDED", "ready": True}
    )
    raw = json.dumps(payload, separators=(",", ":")).encode()

    def respond(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        if framing == "fixed":
            handler.send_header("Content-Length", str(len(raw) + 2))
        else:
            handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        if framing == "fixed":
            handler.wfile.write(raw)
        elif framing == "chunked":
            # A complete data chunk without the required terminating zero chunk.
            handler.wfile.write(f"{len(raw):x}\r\n".encode() + raw + b"\r\n")
        else:
            handler.wfile.write(f"{len(raw) + 2:x}\r\n".encode() + raw)
        handler.close_connection = True

    with http_agent(respond) as (settings, _):
        client = HostAgentClient(settings)
        with pytest.raises(AgentUnavailable):
            client.health() if endpoint == "health" else client.operation(operation_id)


@pytest.mark.parametrize("endpoint", ["health", "operation"])
@pytest.mark.parametrize("framing", ["fixed", "chunked"])
def test_complete_fixed_length_and_chunked_responses_are_accepted(endpoint, framing):
    operation_id = str(uuid4())
    payload = (
        HEALTH
        if endpoint == "health"
        else {"operation_id": operation_id, "status": "SUCCEEDED", "ready": True}
    )
    raw = json.dumps(payload).encode()

    def respond(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        if framing == "fixed":
            handler.send_header("Content-Length", str(len(raw)))
        else:
            handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        if framing == "fixed":
            handler.wfile.write(raw)
        else:
            handler.wfile.write(f"{len(raw):x}\r\n".encode() + raw + b"\r\n0\r\n\r\n")

    with http_agent(respond) as (settings, _):
        client = HostAgentClient(settings)
        result = client.health() if endpoint == "health" else client.operation(operation_id)
        assert result == payload


@pytest.mark.parametrize(
    "framing", ["duplicate-length", "length-and-chunked", "unsupported-coding", "duplicate-coding"]
)
def test_ambiguous_or_unsupported_http_framing_fails_closed(framing):
    raw = json.dumps(HEALTH).encode()

    def respond(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        if framing in {"duplicate-length", "length-and-chunked"}:
            handler.send_header("Content-Length", str(len(raw)))
        if framing == "duplicate-length":
            handler.send_header("Content-Length", str(len(raw)))
        elif framing == "length-and-chunked":
            handler.send_header("Transfer-Encoding", "chunked")
        elif framing == "unsupported-coding":
            handler.send_header("Transfer-Encoding", "identity")
        else:
            handler.send_header("Transfer-Encoding", "chunked")
            handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        if framing == "length-and-chunked":
            handler.wfile.write(f"{len(raw):x}\r\n".encode() + raw + b"\r\n0\r\n\r\n")
        else:
            handler.wfile.write(raw)

    with http_agent(respond) as (settings, _):
        with pytest.raises(AgentUnavailable):
            HostAgentClient(settings).health()


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {**HEALTH, "ok": 1},
        {**HEALTH, "vm_running": False},
        b'{"ok":true,"ok":false}',
        b"not json",
        b"x" * (MAX_RESPONSE_BYTES + 1),
    ],
)
def test_invalid_health_and_oversized_json_fail_closed(payload):
    with http_agent(lambda handler: reply(handler, payload)) as (settings, _):
        with pytest.raises(AgentUnavailable):
            HostAgentClient(settings).health()


@pytest.mark.parametrize("status", [302, 401, 404, 409, 500])
def test_http_failures_are_redacted_and_redirects_are_not_followed(status, caplog):
    with http_agent(
        lambda handler: reply(
            handler,
            {"error": {"message": TOKEN}},
            status,
            {"Location": "http://127.0.0.1/private-redirect"},
        )
    ) as (settings, requests):
        with pytest.raises(AgentUnavailable) as error:
            HostAgentClient(settings).health()
        assert str(error.value) == "Host agent is unavailable."
        assert TOKEN not in caplog.text
        assert len(requests) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"operation_id": str(uuid4())},
        {"status": []},
        {"status": "UNKNOWN"},
        {"ready": 1},
        {"status": "RUNNING", "ready": True},
        {"error": "private path value"},
    ],
)
def test_reset_and_poll_require_exact_operation_and_valid_state(overrides):
    operation_id = str(uuid4())
    payload = {"operation_id": operation_id, "status": "SUCCEEDED", "ready": True, **overrides}
    with http_agent(lambda handler: reply(handler, payload)) as (settings, _):
        client = HostAgentClient(settings)
        with pytest.raises(AgentUnavailable):
            client.reset(operation_id)
        with pytest.raises(AgentUnavailable):
            client.operation(operation_id)


def test_unsafe_operation_id_never_reaches_agent():
    with http_agent(lambda handler: reply(handler, HEALTH)) as (settings, requests):
        with pytest.raises(AgentUnavailable):
            HostAgentClient(settings).operation("../health?secret=1")
        assert requests == []


@pytest.mark.parametrize("trickle_headers", [False, True])
def test_absolute_deadline_interrupts_trickled_headers_and_body(trickle_headers):
    def respond(handler):
        if trickle_headers:
            # Each fragment arrives before the socket idle timeout.
            chunks = [b"HTTP/1.0 200 OK\r\n", b"X-Slow: one\r\n", b"X-Slow: two\r\n"]
        else:
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", "100")
            handler.end_headers()
            chunks = [b"{", b'"', b"o", b"k"]
        for chunk in chunks:
            handler.wfile.write(chunk)
            handler.wfile.flush()
            time.sleep(0.08)

    with http_agent(respond) as (settings, _):
        settings.host_agent_timeout_seconds = 0.15
        before = time.monotonic()
        with pytest.raises(AgentUnavailable):
            HostAgentClient(settings).health()
        assert time.monotonic() - before < 0.7
        assert not any(t.name.startswith("agent-deadline-") for t in threading.enumerate())


def test_failed_operation_preserves_only_safe_error_code():
    operation_id = str(uuid4())
    payload = {
        "operation_id": operation_id,
        "status": "FAILED",
        "ready": False,
        "error": "AGENT_RESTARTED",
        "local_path": "must-not-propagate",
    }
    with http_agent(lambda handler: reply(handler, payload)) as (settings, _):
        assert HostAgentClient(settings).operation(operation_id) == {
            key: payload[key] for key in ("operation_id", "status", "ready", "error")
        }


def test_https_never_sends_credentials_before_tls_handshake():
    # A plaintext listener cannot authenticate as an HTTPS host agent.
    with http_agent(lambda handler: reply(handler, HEALTH)) as (settings, requests):
        settings.host_agent_base_url = settings.host_agent_base_url.replace("http:", "https:")
        settings.host_agent_timeout_seconds = 0.15
        before = time.monotonic()
        with pytest.raises(AgentUnavailable):
            HostAgentClient(settings).health()
        assert time.monotonic() - before < 0.7
        assert requests == []
