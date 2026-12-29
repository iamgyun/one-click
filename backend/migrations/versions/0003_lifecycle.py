"""Persist lifecycle deadlines, terminal outcomes, and idempotent reset jobs."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_lifecycle"
down_revision: str | Sequence[str] | None = "0002_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("experiences", sa.Column("ended_at", sa.Integer(), nullable=True))
    op.add_column("experiences", sa.Column("end_reason", sa.String(32), nullable=True))
    op.add_column("experiences", sa.Column("disconnect_deadline", sa.Integer(), nullable=True))
    op.create_table(
        "lifecycle_operations",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("experience_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("deadline", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(48), nullable=True),
        sa.CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED')",
            name="ck_lifecycle_operations_status",
        ),
        sa.ForeignKeyConstraint(
            ["experience_id"], ["experiences.id"], name="fk_lifecycle_operations_experience_id"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "lifecycle_outcomes",
        sa.Column("browser_session_id", sa.String(36), nullable=False),
        sa.Column("experience_id", sa.String(36), nullable=False),
        sa.Column("operation_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(
            ["browser_session_id"],
            ["browser_sessions.id"],
            name="fk_lifecycle_outcomes_browser_session_id",
        ),
        sa.ForeignKeyConstraint(
            ["experience_id"], ["experiences.id"], name="fk_lifecycle_outcomes_experience_id"
        ),
        sa.ForeignKeyConstraint(
            ["operation_id"], ["lifecycle_operations.id"], name="fk_lifecycle_outcomes_operation_id"
        ),
        sa.PrimaryKeyConstraint("browser_session_id"),
    )
    op.create_table(
        "end_keys",
        sa.Column("browser_session_id", sa.String(36), nullable=False),
        sa.Column("key", sa.String(128), nullable=False),
        sa.Column("lease_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(
            ["browser_session_id"], ["browser_sessions.id"], name="fk_end_keys_browser_session_id"
        ),
        sa.ForeignKeyConstraint(
            ["lease_id"], ["experiences.lease_id"], name="fk_end_keys_lease_id"
        ),
        sa.PrimaryKeyConstraint("browser_session_id", "key"),
    )
    with op.batch_alter_table("vm_slots") as batch:
        batch.add_column(sa.Column("reset_operation_id", sa.String(36), nullable=True))
        batch.create_foreign_key(
            "fk_vm_slots_reset_operation_id", "lifecycle_operations", ["reset_operation_id"], ["id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("vm_slots") as batch:
        batch.drop_constraint("fk_vm_slots_reset_operation_id", type_="foreignkey")
        batch.drop_column("reset_operation_id")
    op.drop_table("end_keys")
    op.drop_table("lifecycle_outcomes")
    op.drop_table("lifecycle_operations")
    # Modern SQLite supports direct DROP COLUMN. Avoid recreating experiences,
    # which remains referenced by the pre-existing VM ownership foreign key.
    op.drop_column("experiences", "disconnect_deadline")
    op.drop_column("experiences", "end_reason")
    op.drop_column("experiences", "ended_at")
