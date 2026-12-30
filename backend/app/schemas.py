from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"


class ReadinessResponse(HealthResponse):
    database: Literal["ready"] = "ready"


class BrowserSessionResponse(BaseModel):
    csrf_token: str
    expires_at: datetime


class SessionDetail(BaseModel):
    session_id: UUID
    lease_id: UUID
    status: Literal["PREPARING", "ACTIVE", "ENDED", "EXPIRED"]
    scenario: str
    contract_version: str | None = None
    expires_at: datetime | None


class SessionResponse(BaseModel):
    session: SessionDetail | None
    server_time: datetime


class AvailabilityResponse(BaseModel):
    state: Literal["READY", "PREPARING", "ACTIVE", "RESETTING", "ERROR"]
    available: bool


class VncCredentials(BaseModel):
    password: str


class DesktopAccessResponse(BaseModel):
    websocket_url: str
    vnc_credentials: VncCredentials | None = None


class GameScore(BaseModel):
    total: int
    max: Literal[100]
    account_protection: int
    ransomware_response: int


class QuestionResult(BaseModel):
    selected: list[int]
    correct: bool
    points: int
    max_points: Literal[10]


class GameSubmission(BaseModel):
    submission_id: UUID
    session_id: UUID
    lease_id: UUID
    contract_version: str
    status: Literal["submitted"]
    source: Literal["guide_choices"]
    submitted_at: datetime
    score: GameScore
    ending_id: Literal["END_01", "END_02", "END_03", "END_04", "END_05"]
    ending_stage_id: Literal["29", "30", "31", "32", "33"]
    answers: dict[str, list[int]]
    final_choice: dict[str, list[int]]
    question_results: dict[str, QuestionResult]


class AnswerSubmissionResponse(BaseModel):
    submission: GameSubmission | None


class AnswerPairingResponse(BaseModel):
    pairing_id: UUID
    pairing_code: str
    pairing_expires_at: datetime
    session_id: UUID
    lease_id: UUID
    contract_version: str


class AnswerClaimResponse(BaseModel):
    submission_token: str
    session_id: UUID
    lease_id: UUID
    contract_version: str
    expires_at: datetime


class LifecycleResult(BaseModel):
    status: Literal["completed", "interrupted", "reset_failed"]
    session_id: UUID
    lease_id: UUID
    reason: str | None
    scoring_pending: bool = False
    answer_status: Literal["submitted", "not_submitted"] = "not_submitted"
    game_result: GameSubmission | None = None


class LifecycleResultResponse(BaseModel):
    result: LifecycleResult | None
