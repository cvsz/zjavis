"""Durable global inference admission ledger."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0007_model_budget_ledger"
down_revision = "0006_approval_action_digest"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_budget_windows",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("limit", sa.BigInteger(), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("charged", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            'charged >= 0 AND charged <= "limit"', name="ck_budget_window_charge"
        ),
        sa.CheckConstraint(
            ' "limit" > 0 AND window_seconds > 0 ', name="ck_budget_window_policy"
        ),
        sa.CheckConstraint("ends_at > started_at", name="ck_budget_window_duration"),
    )
    op.create_index(
        "ix_model_budget_windows_started_at", "model_budget_windows", ["started_at"]
    )
    op.create_table(
        "model_budget_reservations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "window_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("model_budget_windows.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(128), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("reserved", sa.BigInteger(), nullable=False),
        sa.Column("charged", sa.BigInteger(), nullable=False),
        sa.Column("settled", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "reserved > 0 AND charged > 0 AND charged <= reserved",
            name="ck_budget_reservation_charge",
        ),
    )
    op.create_index(
        "ix_model_budget_reservations_window_id",
        "model_budget_reservations",
        ["window_id"],
    )


def downgrade() -> None:
    op.drop_table("model_budget_reservations")
    op.drop_table("model_budget_windows")
