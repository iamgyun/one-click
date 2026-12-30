"""Pin game contracts and persist bounded answer authorization/results."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_answers"
down_revision: str | Sequence[str] | None = "0004_desktop_heartbeat"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Legacy/in-flight experiences intentionally remain unversioned.
    op.add_column("experiences", sa.Column("contract_version", sa.String(64), nullable=True))
    op.create_table(
        "answer_pairings",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("experience_id", sa.String(36), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("code_expires_at", sa.Integer(), nullable=False),
        sa.Column("claimed_at", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.Integer(), nullable=True),
        sa.Column("token_hash", sa.String(64), nullable=True),
        sa.Column("token_expires_at", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["experience_id"], ["experiences.id"], name="fk_answer_pairings_experience_id"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code_hash", name="uq_answer_pairings_code_hash"),
        sa.UniqueConstraint("token_hash", name="uq_answer_pairings_token_hash"),
    )
    op.create_index(
        "ix_answer_pairings_experience_created", "answer_pairings", ["experience_id", "created_at"]
    )
    op.create_table(
        "answer_submissions",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("experience_id", sa.String(36), nullable=False),
        sa.Column("pairing_id", sa.String(36), nullable=False),
        sa.Column("contract_version", sa.String(64), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("receipt", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("receipt_until", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["experience_id"], ["experiences.id"], name="fk_answer_submissions_experience_id"
        ),
        sa.ForeignKeyConstraint(
            ["pairing_id"], ["answer_pairings.id"], name="fk_answer_submissions_pairing_id"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("experience_id", name="uq_answer_submissions_experience_id"),
        sa.UniqueConstraint("pairing_id", name="uq_answer_submissions_pairing_id"),
    )
    op.create_index("ix_answer_submissions_expires_at", "answer_submissions", ["expires_at"])
    op.create_table(
        "answer_claim_windows",
        sa.Column("window_start", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.CheckConstraint("attempts >= 0", name="ck_answer_claim_attempts"),
        sa.PrimaryKeyConstraint("window_start"),
    )


def downgrade() -> None:
    op.drop_table("answer_claim_windows")
    op.drop_index("ix_answer_submissions_expires_at", table_name="answer_submissions")
    op.drop_table("answer_submissions")
    op.drop_index("ix_answer_pairings_experience_created", table_name="answer_pairings")
    op.drop_table("answer_pairings")
    op.drop_column("experiences", "contract_version")
