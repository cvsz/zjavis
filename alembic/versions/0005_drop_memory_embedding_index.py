"""Remove the unused B-tree index over JSON-encoded memory embeddings.

Revision ID: 0005_drop_memory_embedding_index
Revises: 0004_add_memory_embedding

Semantic search computes similarity in Python, not through this index.
The ORM does not declare the index; dropping it restores migration/model
parity without changing stored embeddings.
"""

from __future__ import annotations

from alembic import op

revision = "0005_drop_memory_embedding_index"
down_revision = "0004_add_memory_embedding"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Align the migrated schema with the ORM."""
    op.drop_index("ix_memories_embedding", table_name="memories")


def downgrade() -> None:
    """Restore the previous schema (large embeddings may prevent rebuilding)."""
    op.create_index("ix_memories_embedding", "memories", ["embedding"], unique=False)
