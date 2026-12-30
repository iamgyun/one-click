import re
import secrets
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import ApiError
from app.lifecycle import end_experience
from app.models import AnswerSubmission, BrowserSession, Experience, VmSlot
from app.schemas import (
    AvailabilityResponse,
    BrowserSessionResponse,
    DesktopAccessResponse,
    ErrorResponse,
    LifecycleResultResponse,
    SessionResponse,
)
from app.security import (
    COOKIE_NAME,
    find_browser,
    require_browser,
    require_csrf,
    require_desktop_lease,
    require_origin,
    timestamp,
    token_digest,
    utc_string,
)
from app.session_service import get_current_experience, start_experience, write_session

router = APIRouter(prefix="/api", tags=["sessions"])

# Runtime validation uses raw Request headers to reject duplicates. Describe the
# same contract explicitly so generated clients and Swagger expose the inputs.
browser_cookie = APIKeyCookie(
    name=COOKIE_NAME,
    scheme_name="BrowserSession",
    auto_error=False,
    description="Browser-managed HttpOnly cookie. Call POST /api/browser-session first.",
)
CSRF = {
    "in": "header",
    "name": "X-CSRF-Token",
    "required": True,
    "schema": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
}
START_KEY = {
    "in": "header",
    "name": "Idempotency-Key",
    "required": True,
    "schema": {"type": "string", "pattern": "^[A-Za-z0-9._:-]{1,128}$"},
}


def errors(*statuses: int) -> dict:
    return {status: {"model": ErrorResponse} for status in statuses}


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: str = Field(min_length=1, max_length=64)


class DesktopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lease_id: UUID


class EndRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lease_id: UUID


def session_payload(experience: Experience | None, now: int) -> dict:
    return {
        "session": {
            "session_id": experience.id,
            "lease_id": experience.lease_id,
            "status": experience.status,
            "scenario": experience.scenario,
            "contract_version": experience.contract_version,
            "expires_at": utc_string(experience.expires_at)
            if experience.expires_at is not None
            else None,
        }
        if experience
        else None,
        "server_time": utc_string(now),
    }


@router.post(
    "/browser-session",
    response_model=BrowserSessionResponse,
    description="Requires the browser-supplied Origin to match PUBLIC_ORIGIN exactly.",
    responses=errors(403, 503),
)
def browser_session(request: Request, response: Response) -> dict:
    require_origin(request)
    settings = request.app.state.settings
    with write_session(request.app.state.engine) as db:
        now = timestamp()
        browser = find_browser(db, request, now)
        if browser is None:
            token = secrets.token_urlsafe(32)
            browser = BrowserSession(
                id=str(uuid4()),
                token_hash=token_digest(token),
                csrf_token=secrets.token_hex(32),
                created_at=now,
                expires_at=now + settings.browser_session_ttl_seconds,
            )
            db.add(browser)
            response.set_cookie(
                COOKIE_NAME,
                token,
                max_age=settings.browser_session_ttl_seconds,
                httponly=True,
                secure=settings.cookie_secure,
                samesite="lax",
                path="/",
            )
        return {"csrf_token": browser.csrf_token, "expires_at": utc_string(browser.expires_at)}


@router.get("/availability", response_model=AvailabilityResponse, responses=errors(503))
def availability(request: Request) -> dict:
    with Session(request.app.state.engine) as db:
        slot = db.get(VmSlot, 1)
        if slot is None:
            raise ApiError(503, "DATABASE_NOT_READY", "데이터베이스가 준비되지 않았습니다.")
        return {
            "state": slot.state,
            "available": slot.state == "READY" and slot.current_experience_id is None,
        }


@router.post(
    "/session/start",
    status_code=202,
    response_model=SessionResponse,
    responses={
        200: {"model": SessionResponse, "description": "Existing lease"},
        **errors(401, 403, 409, 503),
    },
    dependencies=[Depends(browser_cookie)],
    openapi_extra={"parameters": [CSRF, START_KEY]},
    description="Requires the browser-supplied Origin to match PUBLIC_ORIGIN exactly.",
)
def start(payload: StartRequest, request: Request, response: Response) -> dict:
    require_origin(request)
    keys = request.headers.getlist("idempotency-key")
    if len(keys) != 1 or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", keys[0]):
        raise ApiError(422, "IDEMPOTENCY_KEY_REQUIRED", "유효한 Idempotency-Key가 필요합니다.")
    with write_session(request.app.state.engine) as db:
        now = timestamp()
        browser = require_browser(db, request, now)
        require_csrf(request, browser)
        experience, created = start_experience(
            db,
            browser,
            payload.scenario,
            keys[0],
            now,
            request.app.state.settings.preparation_timeout_seconds,
        )
        response.status_code = 202 if created else 200
        return session_payload(experience, now)


@router.get(
    "/session/current",
    response_model=SessionResponse,
    responses=errors(401, 503),
    dependencies=[Depends(browser_cookie)],
)
def current(request: Request) -> dict:
    with Session(request.app.state.engine) as db:
        now = timestamp()
        browser = require_browser(db, request, now)
        return session_payload(get_current_experience(db, browser.id), now)


@router.post(
    "/session/desktop-access",
    response_model=DesktopAccessResponse,
    response_model_exclude_none=True,
    responses=errors(401, 403, 409, 503),
    dependencies=[Depends(browser_cookie)],
    openapi_extra={"parameters": [CSRF]},
    description="Requires the browser-supplied Origin to match PUBLIC_ORIGIN exactly.",
)
def desktop_access(payload: DesktopRequest, request: Request) -> dict:
    require_origin(request)
    with Session(request.app.state.engine) as db:
        now = timestamp()
        browser = require_browser(db, request, now)
        require_csrf(request, browser)
        require_desktop_lease(
            db,
            browser,
            str(payload.lease_id),
            now,
            grace_seconds=request.app.state.settings.reconnect_grace_seconds,
            heartbeat_timeout_seconds=request.app.state.settings.heartbeat_timeout_seconds,
            public_request=True,
        )
        settings = request.app.state.settings
        result = {
            "websocket_url": "ws"
            + settings.public_origin[4:]
            + "/ws/desktop?lease_id="
            + str(payload.lease_id)
        }
        password = settings.vnc_password.get_secret_value()
        if password:
            result["vnc_credentials"] = {"password": password}
        return result


@router.post(
    "/session/heartbeat",
    response_model=dict[str, bool],
    responses=errors(401, 403, 409, 503),
    dependencies=[Depends(browser_cookie)],
    openapi_extra={"parameters": [CSRF]},
    description="Refreshes only the current connected desktop presence, never its lease expiry.",
)
def desktop_heartbeat(payload: DesktopRequest, request: Request) -> dict:
    require_origin(request)
    with write_session(request.app.state.engine) as db:
        now = timestamp()
        browser = require_browser(db, request, now)
        require_csrf(request, browser)
        experience = require_desktop_lease(
            db,
            browser,
            str(payload.lease_id),
            now,
            grace_seconds=request.app.state.settings.reconnect_grace_seconds,
            heartbeat_timeout_seconds=request.app.state.settings.heartbeat_timeout_seconds,
            public_request=True,
        )
        if experience.disconnect_deadline is not None:
            # A heartbeat from a closed or not-yet-open desktop cannot cancel grace.
            raise ApiError(409, "DESKTOP_NOT_CONNECTED", "화면 연결이 필요합니다.")
        experience.last_heartbeat_at = now
    return {"ok": True}


@router.post(
    "/session/end",
    status_code=202,
    response_model=SessionResponse,
    dependencies=[Depends(browser_cookie)],
    openapi_extra={"parameters": [CSRF, START_KEY]},
    responses={200: {"model": SessionResponse}, **errors(401, 403, 409, 503)},
)
async def end(payload: EndRequest, request: Request, response: Response) -> dict:
    import asyncio

    require_origin(request)
    keys = request.headers.getlist("idempotency-key")
    if len(keys) != 1 or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", keys[0]):
        raise ApiError(422, "IDEMPOTENCY_KEY_REQUIRED", "유효한 Idempotency-Key가 필요합니다.")

    def terminate():
        with write_session(request.app.state.engine) as db:
            now = timestamp()
            browser = require_browser(db, request, now)
            require_csrf(request, browser)
            experience, created = end_experience(
                db,
                browser,
                str(payload.lease_id),
                keys[0],
                now,
                request.app.state.settings.reset_timeout_seconds,
            )
            return session_payload(experience, now), created

    result, created = await asyncio.to_thread(terminate)
    if created:
        await request.app.state.desktop_registry.drain()
    request.app.state.lifecycle_wakeup.set()
    response.status_code = 202 if created else 200
    return result


@router.get(
    "/session/result",
    response_model=LifecycleResultResponse,
    dependencies=[Depends(browser_cookie)],
    responses=errors(401, 409, 503),
)
def lifecycle_result(request: Request) -> dict:
    from app.models import LifecycleOperation, LifecycleOutcome

    with Session(request.app.state.engine) as db:
        now = timestamp()
        browser = require_browser(db, request, now)
        current = get_current_experience(db, browser.id)
        if current and current.status in {"PREPARING", "ACTIVE"}:
            raise ApiError(409, "RESULT_PENDING", "체험이 진행 중입니다.")
        outcome = db.get(LifecycleOutcome, browser.id)
        if outcome is None:
            return {"result": None}
        experience = db.get(Experience, outcome.experience_id)
        operation = db.get(LifecycleOperation, outcome.operation_id)
        if operation is None or operation.status not in {"SUCCEEDED", "FAILED"}:
            raise ApiError(409, "RESULT_PENDING", "체험 환경을 정리하고 있습니다.")
        submission = db.scalar(
            select(AnswerSubmission).where(AnswerSubmission.experience_id == experience.id)
        )
        now = max(now, timestamp())
        if browser.expires_at <= now:
            raise ApiError(401, "AUTH_REQUIRED", "참가자 세션을 다시 생성해 주세요.")
        game_result = submission.receipt if submission and submission.expires_at > now else None
        return {
            "result": {
                "status": "reset_failed"
                if operation.status == "FAILED"
                else "completed"
                if game_result
                else "interrupted",
                "session_id": experience.id,
                "lease_id": experience.lease_id,
                "reason": experience.end_reason,
                "scoring_pending": False,
                "answer_status": "submitted" if game_result else "not_submitted",
                "game_result": game_result,
            }
        }
