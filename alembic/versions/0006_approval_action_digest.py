"""Bind approvals to their intended task action; legacy grants stay unbound."""

import sqlalchemy as sa

from alembic import op

revision = "0006_approval_action_digest"
down_revision = "0005_drop_memory_embedding_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "approvals", sa.Column("action_digest", sa.String(length=64), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("approvals", "action_digest")
