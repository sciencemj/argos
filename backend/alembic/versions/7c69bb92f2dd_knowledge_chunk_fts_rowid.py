"""knowledge chunk fts rowid

Revision ID: 7c69bb92f2dd
Revises: aa0df3321f62
Create Date: 2026-12-23 22:32:00.386811

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7c69bb92f2dd"
down_revision: str | Sequence[str] | None = "aa0df3321f62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("knowledge_chunk") as batch:
        batch.add_column(sa.Column("fts_rowid", sa.Integer(), nullable=True))
    op.execute(
        "UPDATE knowledge_chunk SET fts_rowid = f.rowid "
        "FROM (SELECT rowid, chunk_id FROM knowledge_fts) AS f "
        "WHERE f.chunk_id = knowledge_chunk.id"
    )


def downgrade() -> None:
    with op.batch_alter_table("knowledge_chunk") as batch:
        batch.drop_column("fts_rowid")
