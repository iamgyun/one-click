from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class VmSlot(Base):
    """The sole authoritative pointer to the currently allocated experience."""

    __tablename__ = "vm_slots"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_vm_slots_single_slot"),
        CheckConstraint(
            "state IN ('READY', 'PREPARING', 'ACTIVE', 'RESETTING', 'ERROR')",
            name="ck_vm_slots_state",
        ),
        UniqueConstraint("vm_id", name="uq_vm_slots_vm_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vm_id: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'RESETTING'")
    )
    current_experience_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("experiences.id", name="fk_vm_slots_current_experience_id_experiences"),
        nullable=True,
    )
    reset_operation_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("lifecycle_operations.id", name="fk_vm_slots_reset_operation_id"),
        nullable=True,
    )


class BrowserSession(Base):
    __tablename__ = "browser_sessions"
    __table_args__ = (UniqueConstraint("token_hash", name="uq_browser_sessions_token_hash"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[int] = mapped_column(Integer, nullable=False)


class Experience(Base):
    __tablename__ = "experiences"
    __table_args__ = (
        UniqueConstraint("lease_id", name="uq_experiences_lease_id"),
        CheckConstraint(
            "status IN ('PREPARING', 'ACTIVE', 'ENDED', 'EXPIRED')",
            name="ck_experiences_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    browser_session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("browser_sessions.id", name="fk_experiences_browser_session_id"),
        nullable=False,
    )
    lease_id: Mapped[str] = mapped_column(String(36), nullable=False)
    scenario: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[int] = mapped_column(Integer, nullable=False)
    preparation_deadline: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ended_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    disconnect_deadline: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_heartbeat_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    contract_version: Mapped[str | None] = mapped_column(String(64), nullable=True)


class StartKey(Base):
    __tablename__ = "start_keys"

    browser_session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("browser_sessions.id", name="fk_start_keys_browser_session_id"),
        primary_key=True,
    )
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    scenario: Mapped[str] = mapped_column(String(64), nullable=False)
    experience_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("experiences.id", name="fk_start_keys_experience_id"),
        nullable=False,
    )


class LifecycleOperation(Base):
    """Durable host-reset request; network retries always retain this ID."""

    __tablename__ = "lifecycle_operations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED')",
            name="ck_lifecycle_operations_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experience_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("experiences.id", name="fk_lifecycle_operations_experience_id"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[int] = mapped_column(Integer, nullable=False)
    deadline: Mapped[int] = mapped_column(Integer, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)


class EndKey(Base):
    __tablename__ = "end_keys"

    browser_session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("browser_sessions.id", name="fk_end_keys_browser_session_id"),
        primary_key=True,
    )
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    lease_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("experiences.lease_id", name="fk_end_keys_lease_id"),
        nullable=False,
    )


class LifecycleOutcome(Base):
    """Latest completed lifecycle per browser, independent of timestamp ties."""

    __tablename__ = "lifecycle_outcomes"

    browser_session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("browser_sessions.id", name="fk_lifecycle_outcomes_browser_session_id"),
        primary_key=True,
    )
    experience_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("experiences.id", name="fk_lifecycle_outcomes_experience_id"),
        nullable=False,
    )
    operation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("lifecycle_operations.id", name="fk_lifecycle_outcomes_operation_id"),
        nullable=False,
    )


class AnswerPairing(Base):
    """Short-lived code/grant digests; never persist either raw secret."""

    __tablename__ = "answer_pairings"
    __table_args__ = (
        UniqueConstraint("code_hash", name="uq_answer_pairings_code_hash"),
        UniqueConstraint("token_hash", name="uq_answer_pairings_token_hash"),
        Index("ix_answer_pairings_experience_created", "experience_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experience_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("experiences.id", name="fk_answer_pairings_experience_id")
    )
    code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer)
    code_expires_at: Mapped[int] = mapped_column(Integer)
    claimed_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    revoked_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    token_expires_at: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AnswerSubmission(Base):
    """One immutable server-graded result per experience, independent of reset."""

    __tablename__ = "answer_submissions"
    __table_args__ = (
        UniqueConstraint("experience_id", name="uq_answer_submissions_experience_id"),
        UniqueConstraint("pairing_id", name="uq_answer_submissions_pairing_id"),
        Index("ix_answer_submissions_expires_at", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experience_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("experiences.id", name="fk_answer_submissions_experience_id")
    )
    pairing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("answer_pairings.id", name="fk_answer_submissions_pairing_id")
    )
    contract_version: Mapped[str] = mapped_column(String(64))
    payload_hash: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    receipt: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[int] = mapped_column(Integer)
    receipt_until: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[int] = mapped_column(Integer)


class AnswerClaimWindow(Base):
    """Database-scoped fixed UTC minute budget, including unsuccessful claims."""

    __tablename__ = "answer_claim_windows"
    __table_args__ = (CheckConstraint("attempts >= 0", name="ck_answer_claim_attempts"),)

    window_start: Mapped[int] = mapped_column(Integer, primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer)
