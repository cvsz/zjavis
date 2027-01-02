"""Introduce nullable hashed refresh credential and absolute lifetime.

Sequenced after 0007_model_budget_ledger in the integrated migration graph.
"""

import sqlalchemy as sa

from alembic import op

revision = "0008_session_refresh_rotation"
down_revision = "0007_model_budget_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sessions", sa.Column("refresh_token_hash", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "sessions",
        sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_unique_constraint(
        "uq_sessions_refresh_token_hash", "sessions", ["refresh_token_hash"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_sessions_refresh_token_hash", "sessions", type_="unique")
    op.drop_column("sessions", "refresh_expires_at")
    op.drop_column("sessions", "refresh_token_hash")
