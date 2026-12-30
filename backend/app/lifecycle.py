"""Durable single-VM lifecycle; host calls never hold a SQLite write lock."""

import time
from collections.abc import Callable
from typing import Protocol
from uuid import uuid4

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import ApiError
from app.models import (
    AnswerPairing,
    AnswerSubmission,
    BrowserSession,
    EndKey,
    Experience,
    LifecycleOperation,
    LifecycleOutcome,
    VmSlot,
)
from app.session_service import write_session

# Fixed failure codes emitted by the host agent's reset-operation journal.
# Keep raw agent output out of the database and within error_code's 48 characters.
_AGENT_RESET_FAILURE_CODES = frozenset(
    {
        "AGENT_RESTARTED",
        "AGENT_STOPPED",
        "JOURNAL_UNAVAILABLE",
        "JOURNAL_WRITE_FAILED",
        "READY_TIMEOUT",
        "RESET_FAILED",
        "VMRUN_FAILED",
        "VMRUN_TIMEOUT",
        "VMRUN_UNAVAILABLE",
        "VNC_CLIENTS_ACTIVE",
        "VNC_OWNER_UNVERIFIED",
        "VNC_PROBE_UNAVAILABLE",
        "WORKER_UNAVAILABLE",
    }
)


class Agent(Protocol):
    def health(self) -> dict: ...

    def reset(self, operation_id: str) -> dict: ...

    def operation(self, operation_id: str) -> dict: ...


def _slot(db: Session) -> VmSlot:
    slot = db.get(VmSlot, 1)
    if slot is None:
        raise ApiError(503, "DATABASE_NOT_READY", "데이터베이스가 준비되지 않았습니다.")
    return slot


def _schedule_reset(
    db: Session, slot: VmSlot, experience: Experience | None, now: int, timeout: int
) -> LifecycleOperation:
    operation = LifecycleOperation(
        id=str(uuid4()),
        experience_id=experience.id if experience else None,
        status="PENDING",
        created_at=now,
        deadline=now + timeout,
        error_code=None,
    )
    db.add(operation)
    db.flush()
    slot.reset_operation_id = operation.id
    slot.state = "RESETTING"
    if experience is not None:
        outcome = db.get(LifecycleOutcome, experience.browser_session_id)
        if outcome is None:
            db.add(
                LifecycleOutcome(
                    browser_session_id=experience.browser_session_id,
                    experience_id=experience.id,
                    operation_id=operation.id,
                )
            )
        else:
            outcome.experience_id = experience.id
            outcome.operation_id = operation.id
    return operation


def _finish(db: Session, experience: Experience, now: int, reason: str) -> None:
    # Preserve a consumed grant only for the short, immutable receipt replay.
    submitted_pairing = db.scalar(
        select(AnswerSubmission.pairing_id).where(AnswerSubmission.experience_id == experience.id)
    )
    for pairing in db.scalars(
        select(AnswerPairing).where(AnswerPairing.experience_id == experience.id)
    ):
        pairing.code_hash = None
        if pairing.id != submitted_pairing:
            pairing.revoked_at = now
            pairing.token_hash = None
    if experience.status in {"ENDED", "EXPIRED"}:
        return
    experience.status = "ENDED" if reason == "USER_ENDED" else "EXPIRED"
    experience.ended_at = now
    experience.end_reason = reason
    experience.disconnect_deadline = None


def end_experience(
    db: Session,
    browser: BrowserSession,
    lease_id: str,
    key: str,
    now: int,
    reset_timeout_seconds: int,
) -> tuple[Experience, bool]:
    """End only the owned lease. Caller must hold write_session's transaction."""
    previous = db.get(EndKey, (browser.id, key))
    if previous is not None and previous.lease_id != lease_id:
        raise ApiError(
            409, "IDEMPOTENCY_CONFLICT", "같은 요청 키에 다른 내용을 사용할 수 없습니다."
        )
    experience = db.scalar(select(Experience).where(Experience.lease_id == lease_id))
    if experience is None or experience.browser_session_id != browser.id:
        raise ApiError(403, "SESSION_FORBIDDEN", "현재 체험을 종료할 수 없습니다.")
    if experience.status in {"ENDED", "EXPIRED"}:
        if previous is None:
            db.add(EndKey(browser_session_id=browser.id, key=key, lease_id=lease_id))
        return experience, False
    slot = _slot(db)
    if slot.current_experience_id != experience.id:
        raise ApiError(409, "STALE_REQUEST", "이전 체험의 종료 요청을 사용할 수 없습니다.")
    if slot.state not in {"PREPARING", "ACTIVE"} or slot.state != experience.status:
        raise ApiError(409, "SESSION_NOT_ACTIVE", "체험을 종료할 수 없는 상태입니다.")
    reason = "USER_ENDED"
    if experience.expires_at is not None and experience.expires_at <= now:
        reason = "SESSION_EXPIRED"
    _finish(db, experience, now, reason)
    _schedule_reset(db, slot, experience, now, reset_timeout_seconds)
    db.add(EndKey(browser_session_id=browser.id, key=key, lease_id=lease_id))
    return experience, True


def request_retry(engine: Engine, settings: Settings, now: int | None = None) -> LifecycleOperation:
    """Local operator recovery only: request one new reset after an ERROR."""
    now = int(time.time()) if now is None else now
    with write_session(engine) as db:
        slot = _slot(db)
        if slot.state != "ERROR":
            raise ApiError(409, "RESET_NOT_FAILED", "실패한 초기화만 다시 요청할 수 있습니다.")
        experience = (
            db.get(Experience, slot.current_experience_id) if slot.current_experience_id else None
        )
        return _schedule_reset(db, slot, experience, now, settings.reset_timeout_seconds)


class LifecycleService:
    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        agent: Agent,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.agent = agent
        self.clock = clock

    def snapshot_state(self) -> str:
        with Session(self.engine) as db:
            return _slot(db).state

    def recover(self) -> None:
        """Invalidate pre-restart control, preserving any in-flight reset ID."""
        with write_session(self.engine) as db:
            now = int(self.clock())
            slot = _slot(db)
            if slot.state == "ERROR":
                return
            experience = (
                db.get(Experience, slot.current_experience_id)
                if slot.current_experience_id
                else None
            )
            if experience:
                _finish(db, experience, now, "SERVER_RESTARTED")
            operation = (
                db.get(LifecycleOperation, slot.reset_operation_id)
                if slot.reset_operation_id
                else None
            )
            if slot.state == "RESETTING" and operation:
                if operation.status in {"PENDING", "RUNNING"}:
                    return
                if operation.status == "FAILED":
                    slot.state = "ERROR"
                    return
            _schedule_reset(db, slot, experience, now, self.settings.reset_timeout_seconds)

    def step(self, screens_drained: bool = False) -> None:
        """Perform a bounded lifecycle tick, called by the single worker."""
        with write_session(self.engine) as db:
            now = int(self.clock())
            slot = _slot(db)
            experience = (
                db.get(Experience, slot.current_experience_id)
                if slot.current_experience_id
                else None
            )
            if slot.state in {"READY", "ERROR"}:
                return
            if slot.state in {"PREPARING", "ACTIVE"}:
                if experience is None or experience.status != slot.state:
                    slot.state = "ERROR"
                    return
                reason = self._expired_reason(db, experience, now)
                if reason:
                    _finish(db, experience, now, reason)
                    _schedule_reset(db, slot, experience, now, self.settings.reset_timeout_seconds)
                    return
                if slot.state == "ACTIVE":
                    return
                experience_id = experience.id
                action = "prepare"
                operation_id = None
            else:
                operation = (
                    db.get(LifecycleOperation, slot.reset_operation_id)
                    if slot.reset_operation_id
                    else None
                )
                if operation is None:
                    operation = _schedule_reset(
                        db, slot, experience, now, self.settings.reset_timeout_seconds
                    )
                if operation.deadline <= now:
                    self._fail(slot, operation, "RESET_TIMEOUT")
                    return
                if operation.status == "FAILED":
                    slot.state = "ERROR"
                    return
                if operation.status == "SUCCEEDED":
                    # A terminal record unexpectedly attached to RESETTING is
                    # not sufficient proof of fresh readiness after recovery.
                    self._fail(slot, operation, "RESET_STATE_INVALID")
                    return
                # A failed screen drain must still reach the durable deadline,
                # but can never cause a host reset before the screen is closed.
                if not screens_drained:
                    return
                operation_id = operation.id
                action = "submit" if operation.status == "PENDING" else "poll"
                experience_id = None

        try:
            if action == "prepare":
                response = self.agent.health()
            elif action == "submit":
                response = self.agent.reset(operation_id)
            else:
                response = self.agent.operation(operation_id)
        except Exception:
            # A lost reset response may mean the host already accepted it.
            # Keep its durable ID; retries can never become a second reset.
            return

        with write_session(self.engine) as db:
            now = int(self.clock())
            slot = _slot(db)
            if action == "prepare":
                if slot.state != "PREPARING" or slot.current_experience_id != experience_id:
                    return
                experience = db.get(Experience, experience_id)
                reason = self._expired_reason(db, experience, now)
                if reason:
                    _finish(db, experience, now, reason)
                    _schedule_reset(db, slot, experience, now, self.settings.reset_timeout_seconds)
                elif isinstance(response, dict) and all(
                    response.get(field) is True
                    for field in ("ok", "vm_running", "vnc_ready", "app_ready", "vm_ready")
                ):
                    slot.state = experience.status = "ACTIVE"
                    experience.expires_at = now + self.settings.session_duration_seconds
                    experience.disconnect_deadline = now + self.settings.reconnect_grace_seconds
                    experience.last_heartbeat_at = now
                return
            if slot.state != "RESETTING" or slot.reset_operation_id != operation_id:
                return
            operation = db.get(LifecycleOperation, operation_id)
            if operation.deadline <= now:
                self._fail(slot, operation, "RESET_TIMEOUT")
                return
            if (
                not isinstance(response, dict)
                or response.get("operation_id") != operation_id
                or response.get("status") not in {"PENDING", "RUNNING", "SUCCEEDED", "FAILED"}
                or type(response.get("ready")) is not bool
            ):
                self._fail(slot, operation, "AGENT_INVALID_RESPONSE")
            elif response["status"] == "FAILED":
                error_code = response.get("error")
                if not isinstance(error_code, str) or error_code not in _AGENT_RESET_FAILURE_CODES:
                    error_code = "RESET_FAILED"
                self._fail(slot, operation, error_code)
            elif response["status"] == "SUCCEEDED":
                if response["ready"] is not True:
                    self._fail(slot, operation, "RESET_NOT_READY")
                else:
                    operation.status = "SUCCEEDED"
                    operation.error_code = None
                    slot.current_experience_id = None
                    slot.state = "READY"
            else:
                operation.status = "RUNNING"

    @staticmethod
    def _fail(slot: VmSlot, operation: LifecycleOperation, code: str) -> None:
        slot.state = "ERROR"
        operation.status = "FAILED"
        operation.error_code = code

    def _expired_reason(self, db: Session, experience: Experience, now: int) -> str | None:
        browser = db.get(BrowserSession, experience.browser_session_id)
        if browser is None or browser.expires_at <= now:
            return "BROWSER_EXPIRED"
        if experience.status == "PREPARING" and experience.preparation_deadline <= now:
            return "PREPARATION_TIMEOUT"
        if experience.status == "ACTIVE":
            if experience.expires_at is None or experience.expires_at <= now:
                return "SESSION_EXPIRED"
            if experience.disconnect_deadline is not None and experience.disconnect_deadline <= now:
                return "RECONNECT_TIMEOUT"
            if (
                experience.disconnect_deadline is None
                and experience.last_heartbeat_at is not None
                and experience.last_heartbeat_at + self.settings.heartbeat_timeout_seconds <= now
            ):
                # A proxy can leave the upstream WebSocket open after its browser disappears.
                return "RECONNECT_TIMEOUT"
        return None
