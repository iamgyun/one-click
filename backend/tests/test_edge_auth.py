import pytest
from alembic import command
from fastapi.testclient import TestClient
from httpx2 import Headers
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocketDisconnect
from test_lifecycle_api import ORIGIN, FakeAgent, vm_state, wait_for

from app.application import create_app
from app.config import Settings
from app.database import migration_config
from app.edge_auth import EdgeSecretBoundary

EDGE_SECRET = "synthetic-edge-secret-with-at-least-32-characters"


@pytest.mark.parametrize(
    "headers",
    [
        [],
        [("X-Edge-Secret", EDGE_SECRET), ("X-Edge-Secret", EDGE_SECRET)],
        [(b"X-Edge-Secret", b"\xff" * 50)],
    ],
)
def test_edge_rejects_missing_ambiguous_or_non_ascii_secret_before_api(headers, settings, caplog):
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_path=settings.database_path,
        origin_shared_secret=EDGE_SECRET,
    )
    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.get("/api/health", headers=headers)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "EDGE_FORBIDDEN"
        assert response.headers["cache-control"] == "no-store"
        assert EDGE_SECRET not in response.text
        assert EDGE_SECRET not in caplog.text
    assert not settings.database_path.exists()


def test_edge_secret_does_not_replace_browser_auth_or_origin(settings):
    settings = Settings(
        _env_file=None,
        app_env="test",
        public_origin=ORIGIN,
        database_path=settings.database_path,
        origin_shared_secret=EDGE_SECRET,
    )
    command.upgrade(migration_config(settings), "head")
    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN) as client:
        trusted = {"X-Edge-Secret": EDGE_SECRET}
        assert client.get("/api/health", headers=trusted).status_code == 200
        assert client.get("/api/session/current", headers=trusted).status_code == 401
        assert client.post("/api/browser-session", headers=trusted).status_code == 403
        bootstrap = client.post("/api/browser-session", headers={**trusted, "Origin": ORIGIN})
        assert bootstrap.status_code == 200, bootstrap.text
        assert bootstrap.headers["cache-control"] == "no-store"
        current = client.get("/api/session/current", headers=trusted)
        assert current.status_code == 200
        assert current.json()["session"] is None


def test_edge_protects_websocket_upgrade_and_allows_only_exact_secret():
    accepted = []

    async def endpoint(websocket):
        accepted.append(True)
        await websocket.accept()
        await websocket.send_bytes(b"synthetic-rfb")
        await websocket.close()

    app = Starlette(routes=[WebSocketRoute("/ws/desktop", endpoint)])
    app.add_middleware(EdgeSecretBoundary, secret=EDGE_SECRET)
    invalid = [
        [],
        [("X-Edge-Secret", "wrong-secret")],
        [("X-Edge-Secret", EDGE_SECRET), ("X-Edge-Secret", EDGE_SECRET)],
        [(b"X-Edge-Secret", b"\xff" * 50)],
    ]
    with TestClient(app) as client:
        for headers in invalid:
            with (
                pytest.raises(WebSocketDisconnect) as error,
                client.websocket_connect("/ws/desktop", headers=Headers(headers)),
            ):
                pass
            assert error.value.code == 1008
        assert not accepted
        with client.websocket_connect(
            "/ws/desktop", headers={"X-Edge-Secret": EDGE_SECRET}
        ) as websocket:
            assert websocket.receive_bytes() == b"synthetic-rfb"
        assert accepted == [True]


def test_invalid_service_secrets_are_rejected_without_printing_inputs(settings):
    secret = "private-secret-sentinel\n"
    for field in ("origin_shared_secret", "host_agent_token"):
        with pytest.raises(ValidationError) as error:
            Settings(_env_file=None, database_path=settings.database_path, **{field: secret})
        assert secret not in str(error.value)
        assert "private-secret-sentinel" not in str(error.value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, lifecycle_enabled=True)


def test_lifecycle_startup_requires_migration_without_calling_agent(settings):
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_path=settings.database_path,
        lifecycle_enabled=True,
        host_agent_token="synthetic-agent-token-with-at-least-32-characters",
    )
    agent = FakeAgent()
    app = create_app(settings, agent_client=agent)
    with pytest.raises(RuntimeError, match="migration"), TestClient(app):
        pass
    assert not agent.reset_ids
    assert not settings.database_path.exists()


def test_second_runtime_refuses_startup_without_disabling_first(settings):
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_path=settings.database_path,
        public_origin=ORIGIN,
        lifecycle_enabled=True,
        lifecycle_poll_seconds=0.05,
        host_agent_token="synthetic-agent-token-with-at-least-32-characters",
    )
    command.upgrade(migration_config(settings), "head")
    first_agent = FakeAgent()
    first_app = create_app(settings, agent_client=first_agent)
    second_agent = FakeAgent()
    second_app = create_app(settings, agent_client=second_agent)
    with TestClient(first_app, base_url=ORIGIN) as first:
        wait_for(lambda: vm_state(first) == "READY")
        reset_ids = list(first_agent.reset_ids)
        with pytest.raises(RuntimeError, match="Another API runtime"), TestClient(second_app):
            pass
        assert not second_agent.reset_ids
        assert first.get("/api/health").status_code == 200
        assert vm_state(first) == "READY"
        assert first_agent.reset_ids == reset_ids
