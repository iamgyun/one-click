"""Track desktop heartbeat when a proxy leaves a WebSocket half open."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_desktop_heartbeat"
down_revision: str | Sequence[str] | None = "0003_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("experiences", sa.Column("last_heartbeat_at", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("experiences", "last_heartbeat_at")
