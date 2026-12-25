"""Exercise two anonymous clients against the loopback-only ONE CLICK service.

This uses the real VM reset flow. Run only when the local service is READY.
Credentials, cookies, and lease identifiers are never printed.
"""

from __future__ import annotations

import http.cookiejar
import json
import time
import urllib.error
import urllib.request
import uuid


ORIGIN = "http://127.0.0.1:8080"
POLL_SECONDS = 2
READY_TIMEOUT_SECONDS = 120
ACTIVE_TIMEOUT_SECONDS = 90
CURRENT_PHASE = "preflight"


class CheckFailure(Exception):
    """A check name that is safe to display without request details."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class Client:
    def __init__(self) -> None:
        self.opener = urllib.request.build_opener(
            NoRedirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        self.csrf_token: str | None = None
        self.lease_id: str | None = None

    def request(
        self, method: str, path: str, *, body: dict | None = None, key: str | None = None,
        websocket: bool = False,
    ) -> tuple[int, dict]:
        headers = {"Origin": ORIGIN}
        if self.csrf_token and method == "POST":
            headers["X-CSRF-Token"] = self.csrf_token
        if key:
            headers["Idempotency-Key"] = key
        if websocket:
            headers.update({"Connection": "Upgrade", "Upgrade": "websocket"})
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(ORIGIN + path, data=data, headers=headers, method=method)
        try:
            response = self.opener.open(request, timeout=10)
        except urllib.error.HTTPError as error:
            # Python clears an `except ... as error` binding after the block.
            response = error
        with response:
            raw = response.read(65536)
            status = response.status
        try:
            parsed = json.loads(raw) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            parsed = {}
        return status, parsed if isinstance(parsed, dict) else {}

    def open_session(self) -> None:
        status, data = self.request("POST", "/api/browser-session")
        require(status == 200 and isinstance(data.get("csrf_token"), str), "browser_session")
        self.csrf_token = data["csrf_token"]

    def start(self, key: str) -> tuple[int, dict]:
        return self.request(
            "POST", "/api/session/start", body={"scenario": "incident-response"}, key=key
        )

    def end(self, key: str) -> tuple[int, dict]:
        require(self.lease_id is not None, "missing_lease_for_end")
        return self.request(
            "POST", "/api/session/end", body={"lease_id": self.lease_id}, key=key
        )


def require(condition: bool, name: str) -> None:
    if not condition:
        raise CheckFailure(name)


def phase(name: str) -> None:
    global CURRENT_PHASE
    CURRENT_PHASE = name


def wait_for_session(client: Client, status: str, timeout: int) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        http_status, data = client.request("GET", "/api/session/current")
        require(http_status == 200, "current_session_http")
        session = data.get("session")
        if isinstance(session, dict) and session.get("status") == status:
            require(session.get("lease_id") == client.lease_id, "current_session_lease")
            return
        if not isinstance(session, dict) or session.get("status") not in {"PREPARING", "ACTIVE"}:
            raise CheckFailure("session_did_not_activate")
        time.sleep(POLL_SECONDS)
    raise CheckFailure("session_active_timeout")


def wait_ready(client: Client, timeout: int = READY_TIMEOUT_SECONDS) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, data = client.request("GET", "/api/availability")
        if status == 200 and data.get("vm_status") == "READY" and data.get("available") is True:
            return True
        if status != 200 or data.get("vm_status") == "ERROR":
            return False
        time.sleep(POLL_SECONDS)
    return False


def main() -> None:
    first, second = Client(), Client()
    acquired = False
    try:
        phase("preflight")
        require(wait_ready(first, timeout=5), "preflight_ready")
        print("preflight_ready=True", flush=True)
        phase("browser_sessions")
        first.open_session()
        second.open_session()

        phase("first_start")
        first_key = uuid.uuid4().hex
        acquired = True  # A request can commit even if its response never reaches this client.
        status, started = first.start(first_key)
        require(status == 202 and isinstance(started.get("session"), dict), "first_start")
        first.lease_id = started["session"].get("lease_id")
        require(isinstance(first.lease_id, str), "first_lease")

        phase("same_key_replay")
        replay_status, replay = first.start(first_key)
        require(replay_status == 202 and replay.get("session", {}).get("lease_id") == first.lease_id,
                "same_key_replay")
        print("same_key_same_lease=True", flush=True)

        phase("first_wait_active")
        wait_for_session(first, "ACTIVE", ACTIVE_TIMEOUT_SECONDS)
        phase("second_start_busy")
        busy_status, busy = second.start(uuid.uuid4().hex)
        require(busy_status == 409 and busy.get("error", {}).get("code") == "VM_BUSY",
                "second_start_while_busy")
        print("second_start_while_busy=409", flush=True)

        phase("other_cookie_websocket")
        blocked_status, _ = second.request(
            "GET", "/ws/desktop?lease_id=" + first.lease_id, websocket=True
        )
        require(blocked_status in {401, 403}, "other_cookie_websocket")
        print("other_cookie_websocket_denied=True", flush=True)

        phase("first_end")
        end_status, _ = first.end(uuid.uuid4().hex)
        require(end_status == 202, "first_end")
        phase("second_start_resetting")
        resetting_status, resetting = second.start(uuid.uuid4().hex)
        require(
            resetting_status in {409, 503}
            and resetting.get("error", {}).get("code") in {"VM_BUSY", "VM_UNAVAILABLE"},
            "second_start_while_resetting",
        )
        current_status, current = second.request("GET", "/api/session/current")
        require(current_status == 200 and current.get("session") is None,
                "second_not_allocated_while_resetting")
        print("second_start_while_resetting_denied=True", flush=True)
        phase("first_wait_ready")
        require(wait_ready(first), "first_reset_ready")
        print("first_reset_ready=True", flush=True)

        phase("second_start")
        status, started = second.start(uuid.uuid4().hex)
        require(status == 202 and isinstance(started.get("session"), dict), "second_start")
        second.lease_id = started["session"].get("lease_id")
        require(isinstance(second.lease_id, str) and second.lease_id != first.lease_id,
                "second_lease")
        phase("second_wait_active")
        wait_for_session(second, "ACTIVE", ACTIVE_TIMEOUT_SECONDS)

        phase("stale_first_end")
        stale_status, _ = first.end(uuid.uuid4().hex)
        require(stale_status == 200, "stale_first_end")
        current_status, current = second.request("GET", "/api/session/current")
        require(current_status == 200 and current.get("session", {}).get("status") == "ACTIVE"
                and current["session"].get("lease_id") == second.lease_id,
                "stale_end_did_not_close_second")
        print("stale_end_did_not_close_second=True", flush=True)

        phase("stale_websocket")
        stale_ws_status, _ = first.request(
            "GET", "/ws/desktop?lease_id=" + first.lease_id, websocket=True
        )
        require(stale_ws_status in {401, 403}, "stale_websocket")
        print("stale_websocket_denied=True", flush=True)

        phase("second_end")
        end_status, _ = second.end(uuid.uuid4().hex)
        require(end_status == 202, "second_end")
        phase("final_wait_ready")
        require(wait_ready(second), "final_ready")
        print("final_ready=True", flush=True)
        acquired = False
        print("local_concurrency_check_passed=True", flush=True)
    finally:
        if acquired:
            for client in (first, second):
                if client.csrf_token and not client.lease_id:
                    try:
                        current_status, current = client.request("GET", "/api/session/current")
                        session = current.get("session") if current_status == 200 else None
                        if isinstance(session, dict) and isinstance(session.get("lease_id"), str):
                            client.lease_id = session["lease_id"]
                    except Exception:
                        pass
                if client.lease_id:
                    try:
                        client.end(uuid.uuid4().hex)
                    except Exception:
                        pass
            try:
                print("cleanup_ready=" + str(wait_ready(first, timeout=45)), flush=True)
            except Exception:
                print("cleanup_ready=False", flush=True)


if __name__ == "__main__":
    try:
        main()
    except CheckFailure as error:
        print("local_concurrency_check_failed=" + str(error))
        raise SystemExit(1) from None
    except Exception as error:
        # urllib exceptions can include query strings with lease IDs.
        print(
            "local_concurrency_check_failed=unexpected_error"
            + " phase=" + CURRENT_PHASE
            + " type=" + type(error).__name__
        )
        raise SystemExit(1) from None
