"""Bounded JSON endpoints for browser pairing and native final submissions."""

import asyncio
import json
import re
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ValidationError

from app import answers_service
from app.api.sessions import CSRF, START_KEY, browser_cookie, errors
from app.errors import ApiError
from app.game_contract import AnswerRequest, ClaimRequest, PairingRequest
from app.schemas import AnswerClaimResponse, AnswerPairingResponse, AnswerSubmissionResponse
from app.security import require_origin

router = APIRouter(prefix="/api/session", tags=["answers"])
submission_bearer = HTTPBearer(auto_error=False, scheme_name="SubmissionToken")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("Invalid JSON number")


async def _payload(request: Request, model: type[BaseModel], limit: int):
    types = request.headers.getlist("content-type")
    if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
        raise ApiError(422, "VALIDATION_ERROR", "JSON 본문을 확인해 주세요.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise ApiError(413, "PAYLOAD_TOO_LARGE", "요청 본문이 너무 큽니다.")
        body.extend(chunk)
    try:
        return model.model_validate(
            json.loads(body, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
        )
    except ValueError, UnicodeError, ValidationError, RecursionError:
        raise ApiError(422, "VALIDATION_ERROR", "요청 본문을 확인해 주세요.") from None


def _optional_origin(request: Request) -> None:
    if request.headers.getlist("origin"):
        require_origin(request)


def _no_query(request: Request) -> None:
    if request.query_params:
        raise ApiError(422, "VALIDATION_ERROR", "요청 주소를 확인해 주세요.")


def _body_schema(model: type[BaseModel]) -> dict:
    return {
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": model.model_json_schema()}},
        }
    }


@router.post(
    "/answer-pairings",
    status_code=201,
    response_model=AnswerPairingResponse,
    dependencies=[Depends(browser_cookie)],
    openapi_extra={**_body_schema(PairingRequest), "parameters": [CSRF]},
    responses=errors(401, 403, 409, 413, 422, 429, 503),
)
async def issue_pairing(request: Request) -> dict:
    require_origin(request)
    _no_query(request)
    payload = await _payload(request, PairingRequest, 2048)
    return await asyncio.to_thread(
        answers_service.issue_pairing, request.app.state.engine, request, payload
    )


@router.post(
    "/answer-pairings/claim",
    response_model=AnswerClaimResponse,
    openapi_extra=_body_schema(ClaimRequest),
    responses=errors(403, 413, 422, 429, 503),
)
async def claim_pairing(request: Request) -> dict:
    _optional_origin(request)
    _no_query(request)
    payload = await _payload(request, ClaimRequest, 2048)
    return await asyncio.to_thread(
        answers_service.claim_pairing,
        request.app.state.engine,
        payload,
        settings=request.app.state.settings,
    )


@router.post(
    "/answers",
    status_code=201,
    response_model=AnswerSubmissionResponse,
    dependencies=[Depends(submission_bearer)],
    openapi_extra={**_body_schema(AnswerRequest), "parameters": [START_KEY]},
    responses={200: {"model": AnswerSubmissionResponse}, **errors(401, 403, 409, 413, 422, 503)},
)
async def submit_answers(request: Request, response: Response) -> dict:
    _optional_origin(request)
    _no_query(request)
    authorization = request.headers.getlist("authorization")
    matched = (
        re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", authorization[0])
        if len(authorization) == 1
        else None
    )
    if matched is None:
        raise ApiError(401, "SUBMISSION_AUTH_REQUIRED", "답안 제출 권한을 확인해 주세요.")
    keys = request.headers.getlist("idempotency-key")
    if len(keys) != 1 or re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", keys[0]) is None:
        raise ApiError(422, "VALIDATION_ERROR", "요청 키를 확인해 주세요.")
    payload = await _payload(request, AnswerRequest, 8192)
    result, created = await asyncio.to_thread(
        answers_service.submit_answers,
        request.app.state.engine,
        matched[1],
        keys[0],
        payload,
        settings=request.app.state.settings,
    )
    response.status_code = 201 if created else 200
    return result


@router.get(
    "/answers",
    response_model=AnswerSubmissionResponse,
    dependencies=[Depends(browser_cookie)],
    openapi_extra={
        "parameters": [
            {
                "in": "query",
                "name": "session_id",
                "required": True,
                "schema": {"type": "string", "format": "uuid"},
            }
        ]
    },
    responses=errors(401, 403, 404, 422, 503),
)
async def get_submission(request: Request) -> dict:
    _optional_origin(request)
    if (
        list(request.query_params.keys()) != ["session_id"]
        or len(request.query_params.getlist("session_id")) != 1
    ):
        raise ApiError(422, "VALIDATION_ERROR", "체험 ID를 확인해 주세요.")
    try:
        session_id = str(UUID(request.query_params["session_id"]))
    except ValueError:
        raise ApiError(422, "VALIDATION_ERROR", "체험 ID를 확인해 주세요.") from None
    return await asyncio.to_thread(
        answers_service.get_submission, request.app.state.engine, request, session_id
    )
