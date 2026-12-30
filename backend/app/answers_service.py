"""Lease-scoped answer pairing and immutable, server-graded submissions."""

import copy
import re
import secrets
from uuid import uuid4

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import ApiError
from app.game_contract import (
    CONTRACT_VERSION,
    CROCKFORD_ALPHABET,
    SCENARIO_ID,
    AnswerRequest,
    ClaimRequest,
    PairingRequest,
    canonical_payload,
    grade_answers,
    payload_digest,
)
from app.models import (
    AnswerClaimWindow,
    AnswerPairing,
    AnswerSubmission,
    BrowserSession,
    Experience,
)
from app.security import (
    require_browser,
    require_csrf,
    require_desktop_lease,
    require_origin,
    timestamp,
    token_digest,
    utc_string,
)
from app.session_service import write_session


def _invalid_pairing() -> ApiError:
    return ApiError(403, "PAIRING_INVALID", "연결 코드를 사용할 수 없습니다.")


def _submission_auth() -> ApiError:
    return ApiError(401, "SUBMISSION_AUTH_REQUIRED", "답안 제출 권한을 확인해 주세요.")


def _version(experience: Experience, requested: str) -> None:
    if experience.contract_version is None:
        raise ApiError(409, "CONTRACT_NOT_PINNED", "새 체험에서 다시 연결해 주세요.")
    if experience.contract_version != requested or requested != CONTRACT_VERSION:
        raise ApiError(409, "CONTRACT_VERSION_MISMATCH", "체험 콘텐츠 버전이 일치하지 않습니다.")


def _heartbeat_expired(experience: Experience, now: int, settings: Settings) -> bool:
    return (
        experience.disconnect_deadline is None
        and experience.last_heartbeat_at is not None
        and experience.last_heartbeat_at + settings.heartbeat_timeout_seconds <= now
    )


def _active(
    db: Session, experience: Experience, browser: BrowserSession, now: int, settings: Settings
) -> int:
    """Use the configured common lease gate and recheck time after its reads."""
    now = max(now, timestamp())
    try:
        current = require_desktop_lease(
            db,
            browser,
            experience.lease_id,
            now,
            grace_seconds=settings.reconnect_grace_seconds,
            heartbeat_timeout_seconds=settings.heartbeat_timeout_seconds,
        )
        if current.id != experience.id:
            raise ApiError(409, "SESSION_NOT_ACTIVE", "현재 체험을 사용할 수 없습니다.")
    except ApiError:
        now = max(now, timestamp())
        expired = (
            browser.expires_at <= now
            or (experience.expires_at is not None and experience.expires_at <= now)
            or (
                experience.disconnect_deadline is not None and experience.disconnect_deadline <= now
            )
            or _heartbeat_expired(experience, now, settings)
        )
        raise ApiError(
            409,
            "SESSION_EXPIRED" if expired else "SESSION_NOT_ACTIVE",
            "체험 사용권이 만료되었거나 사용할 수 없습니다.",
        ) from None
    now = max(now, timestamp())
    if (
        browser.expires_at <= now
        or experience.expires_at is None
        or experience.expires_at <= now
        or (experience.disconnect_deadline is not None and experience.disconnect_deadline <= now)
        or _heartbeat_expired(experience, now, settings)
    ):
        raise ApiError(409, "SESSION_EXPIRED", "체험 사용권이 만료되었습니다.")
    return now


def _submission(db: Session, experience_id: str) -> AnswerSubmission | None:
    return db.scalar(
        select(AnswerSubmission).where(AnswerSubmission.experience_id == experience_id)
    )


def _revoke(pairing: AnswerPairing, now: int) -> None:
    if pairing.revoked_at is None:
        pairing.revoked_at = now
    pairing.code_hash = None
    pairing.token_hash = None


def _unused_secret(db: Session, column, generate) -> tuple[str, str] | None:
    # All claim/issue writers already hold the database write reservation.
    # Check before changing the previous grant, and never spin on a bad RNG.
    for _ in range(5):
        value = generate()
        digest = token_digest(value)
        if db.scalar(select(AnswerPairing.id).where(column == digest)) is None:
            return value, digest
    return None


def _unavailable() -> ApiError:
    return ApiError(503, "DATABASE_UNAVAILABLE", "잠시 후 다시 시도해 주세요.")


def issue_pairing(engine: Engine, request, payload: PairingRequest) -> dict:
    require_origin(request)
    settings = request.app.state.settings
    with write_session(engine) as db:
        now = timestamp()
        browser = require_browser(db, request, now)
        require_csrf(request, browser)
        experience = db.get(Experience, str(payload.session_id))
        if (
            experience is None
            or experience.browser_session_id != browser.id
            or experience.lease_id != str(payload.lease_id)
        ):
            raise ApiError(403, "SESSION_FORBIDDEN", "현재 체험에 연결할 수 없습니다.")
        _version(experience, payload.contract_version)
        now = _active(db, experience, browser, now, settings)
        if _submission(db, experience.id) is not None:
            raise ApiError(409, "RESULT_ALREADY_SUBMITTED", "이미 제출된 체험입니다.")
        recent = db.scalar(
            select(func.count())
            .select_from(AnswerPairing)
            .where(
                AnswerPairing.experience_id == experience.id,
                AnswerPairing.created_at > now - 60,
            )
        )
        if recent >= 3:
            raise ApiError(429, "RATE_LIMITED", "잠시 후 다시 시도해 주세요.")
        candidate = _unused_secret(
            db,
            AnswerPairing.code_hash,
            lambda: "".join(secrets.choice(CROCKFORD_ALPHABET) for _ in range(12)),
        )
        if candidate is None:
            raise _unavailable()
        code, code_hash = candidate
        now = _active(db, experience, browser, now, settings)
        for previous in db.scalars(
            select(AnswerPairing).where(AnswerPairing.experience_id == experience.id)
        ):
            _revoke(previous, now)
        pairing = AnswerPairing(
            id=str(uuid4()),
            experience_id=experience.id,
            code_hash=code_hash,
            created_at=now,
            code_expires_at=min(now + 120, experience.expires_at),
        )
        db.add(pairing)
        return {
            "pairing_id": pairing.id,
            "pairing_code": code,
            "pairing_expires_at": utc_string(pairing.code_expires_at),
            "session_id": experience.id,
            "lease_id": experience.lease_id,
            "contract_version": experience.contract_version,
        }


def claim_pairing(engine: Engine, payload: ClaimRequest, *, settings: Settings) -> dict:
    # Do not raise claim failures inside the transaction: unsuccessful guesses
    # consume the same database-wide quota as successful claims.
    failure = None
    result = None
    with write_session(engine) as db:
        now = timestamp()
        window_start = now - now % 60
        window = db.get(AnswerClaimWindow, window_start)
        if window is None:
            window = AnswerClaimWindow(window_start=window_start, attempts=0)
            db.add(window)
        if window.attempts >= 30:
            failure = ApiError(429, "RATE_LIMITED", "잠시 후 다시 시도해 주세요.")
        else:
            window.attempts += 1
            pairing = db.scalar(
                select(AnswerPairing).where(
                    AnswerPairing.code_hash == token_digest(payload.pairing_code)
                )
            )
            experience = db.get(Experience, pairing.experience_id) if pairing else None
            browser = db.get(BrowserSession, experience.browser_session_id) if experience else None
            now = max(now, timestamp())
            if (
                pairing is None
                or pairing.revoked_at is not None
                or pairing.claimed_at is not None
                or pairing.code_expires_at <= now
                or experience is None
                or browser is None
                or _submission(db, experience.id) is not None
            ):
                failure = _invalid_pairing()
            else:
                try:
                    _version(experience, CONTRACT_VERSION)
                    now = _active(db, experience, browser, now, settings)
                    if pairing.code_expires_at <= now:
                        raise _invalid_pairing()
                except ApiError:
                    failure = _invalid_pairing()
                if failure is None:
                    candidate = _unused_secret(
                        db, AnswerPairing.token_hash, lambda: secrets.token_urlsafe(32)
                    )
                    if candidate is None:
                        failure = _unavailable()
                    else:
                        try:
                            now = _active(db, experience, browser, now, settings)
                            if pairing.code_expires_at <= now:
                                raise _invalid_pairing()
                        except ApiError:
                            failure = _invalid_pairing()
                if failure is None:
                    token, token_hash = candidate
                    pairing.code_hash = None
                    pairing.claimed_at = now
                    pairing.token_hash = token_hash
                    pairing.token_expires_at = min(experience.expires_at, browser.expires_at)
                    result = {
                        "submission_token": token,
                        "session_id": experience.id,
                        "lease_id": experience.lease_id,
                        "contract_version": experience.contract_version,
                        "expires_at": utc_string(pairing.token_expires_at),
                    }
    if failure is not None:
        raise failure
    return result


def submit_answers(
    engine: Engine, token: str, key: str, payload: AnswerRequest, *, settings: Settings
) -> tuple[dict, bool]:
    if not isinstance(token, str) or re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
        raise _submission_auth()
    if not isinstance(key, str) or re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key) is None:
        raise ApiError(422, "VALIDATION_ERROR", "요청 키를 확인해 주세요.")
    fingerprint = payload_digest(payload)
    with write_session(engine) as db:
        now = timestamp()
        pairing = db.scalar(
            select(AnswerPairing).where(AnswerPairing.token_hash == token_digest(token))
        )
        if pairing is None:
            raise _submission_auth()
        existing = _submission(db, pairing.experience_id)
        now = max(now, timestamp())
        if existing is not None:
            # Consumed credentials authorize only their immutable receipt. This
            # must precede revocation and current-lease checks after reset/end.
            if existing.pairing_id != pairing.id or existing.receipt_until <= now:
                raise _submission_auth()
            if existing.idempotency_key != key:
                raise ApiError(409, "RESULT_ALREADY_SUBMITTED", "이미 제출된 체험입니다.")
            if existing.payload_hash != fingerprint:
                raise ApiError(
                    409, "IDEMPOTENCY_CONFLICT", "같은 요청 키에 다른 내용을 사용할 수 없습니다."
                )
            return {"submission": copy.deepcopy(existing.receipt)}, False
        if (
            pairing.revoked_at is not None
            or pairing.claimed_at is None
            or pairing.token_expires_at is None
            or pairing.token_expires_at <= now
        ):
            raise _submission_auth()
        experience = db.get(Experience, pairing.experience_id)
        browser = db.get(BrowserSession, experience.browser_session_id) if experience else None
        if experience is None or browser is None:
            raise _submission_auth()
        if experience.id != str(payload.session_id) or experience.lease_id != str(payload.lease_id):
            raise ApiError(403, "SESSION_FORBIDDEN", "현재 체험에 답안을 제출할 수 없습니다.")
        _version(experience, payload.contract_version)
        if payload.scenario_id != SCENARIO_ID or experience.scenario != payload.scenario_id:
            raise ApiError(
                409, "CONTRACT_VERSION_MISMATCH", "체험 콘텐츠 버전이 일치하지 않습니다."
            )
        now = _active(db, experience, browser, now, settings)
        normalized = canonical_payload(payload)
        submission_id = str(uuid4())
        receipt = {
            "submission_id": submission_id,
            "session_id": experience.id,
            "lease_id": experience.lease_id,
            "contract_version": experience.contract_version,
            "status": "submitted",
            **grade_answers(payload),
            "answers": normalized["answers"],
            "final_choice": normalized["final_choice"],
            "source": "guide_choices",
            "submitted_at": utc_string(now),
        }
        db.add(
            AnswerSubmission(
                id=submission_id,
                experience_id=experience.id,
                pairing_id=pairing.id,
                contract_version=experience.contract_version,
                payload_hash=fingerprint,
                idempotency_key=key,
                receipt=copy.deepcopy(receipt),
                created_at=now,
                receipt_until=now + 120,
                expires_at=max(browser.expires_at, now + 120),
            )
        )
        for other in db.scalars(
            select(AnswerPairing).where(
                AnswerPairing.experience_id == experience.id, AnswerPairing.id != pairing.id
            )
        ):
            _revoke(other, now)
        return {"submission": copy.deepcopy(receipt)}, True


def get_submission(engine: Engine, request, session_id: str) -> dict:
    with Session(engine) as db:
        now = timestamp()
        browser = require_browser(db, request, now)
        experience = db.get(Experience, str(session_id))
        submission = _submission(db, experience.id) if experience else None
        now = max(now, timestamp())
        if browser.expires_at <= now:
            raise ApiError(401, "AUTH_REQUIRED", "참가자 세션을 다시 생성해 주세요.")
        if experience is None or experience.browser_session_id != browser.id:
            raise ApiError(404, "SESSION_NOT_FOUND", "체험 결과를 찾을 수 없습니다.")
        if submission is None or submission.expires_at <= now:
            return {"submission": None}
        return {"submission": copy.deepcopy(submission.receipt)}


def cleanup_answers(engine: Engine, now: int | None = None, *, settings: Settings) -> None:
    with write_session(engine) as db:
        now = timestamp() if now is None else now
        for submission in db.scalars(
            select(AnswerSubmission).where(AnswerSubmission.expires_at <= now)
        ):
            db.delete(submission)
        db.flush()
        for pairing in db.scalars(select(AnswerPairing)):
            submission = db.scalar(
                select(AnswerSubmission).where(AnswerSubmission.pairing_id == pairing.id)
            )
            if submission is not None:
                pairing.code_hash = None
                if submission.receipt_until <= now:
                    pairing.token_hash = None
                continue
            experience = db.get(Experience, pairing.experience_id)
            browser = db.get(BrowserSession, experience.browser_session_id) if experience else None
            if experience is None or browser is None:
                _revoke(pairing, now)
            else:
                try:
                    _active(db, experience, browser, now, settings)
                except ApiError:
                    _revoke(pairing, now)
            if pairing.revoked_at is not None or pairing.code_expires_at <= now:
                pairing.code_hash = None
            if (
                pairing.revoked_at is not None
                or pairing.token_expires_at is None
                or pairing.token_expires_at <= now
            ):
                pairing.token_hash = None
            if (
                pairing.code_hash is None
                and pairing.token_hash is None
                and pairing.created_at <= now - 60
            ):
                db.delete(pairing)
        for window in db.scalars(
            select(AnswerClaimWindow).where(AnswerClaimWindow.window_start < now - 60)
        ):
            db.delete(window)
