"""agent run cloud tokens, kind and nullable space

Revision ID: 8d1aca84cc9c
Revises: 4813575aff00
Create Date: 2026-12-06 19:31:33.796488

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8d1aca84cc9c"
down_revision: str | Sequence[str] | None = "4813575aff00"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The space FK was created unnamed; batch mode finds it by this name.
NAMING = {"fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"}
SPACE_FK = "fk_agent_run_space_id_space"


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("agent_run", schema=None, naming_convention=NAMING) as batch_op:
        batch_op.alter_column("space_id", existing_type=sa.String(length=36), nullable=True)
        batch_op.drop_constraint(SPACE_FK, type_="foreignkey")
        batch_op.create_foreign_key(SPACE_FK, "space", ["space_id"], ["id"], ondelete="SET NULL")
        batch_op.add_column(
            sa.Column("cloud_tokens", sa.Integer(), server_default="0", nullable=False)
        )
        batch_op.add_column(
            sa.Column("kind", sa.String(length=10), server_default="turn", nullable=False)
        )
    # Runs so far were metered by the answer's locality: keep their usage.
    op.execute(
        "UPDATE agent_run SET cloud_tokens = input_tokens + output_tokens "
        "WHERE json_extract(router_decision_json, '$.locality') = 'cloud'"
    )

    # ### end Alembic commands ###


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DELETE FROM agent_run WHERE space_id IS NULL")  # metering rows of gone spaces
    with op.batch_alter_table("agent_run", schema=None) as batch_op:
        batch_op.drop_column("kind")
        batch_op.drop_column("cloud_tokens")
    with op.batch_alter_table("agent_run", schema=None, naming_convention=NAMING) as batch_op:
        batch_op.drop_constraint(SPACE_FK, type_="foreignkey")
        batch_op.create_foreign_key(SPACE_FK, "space", ["space_id"], ["id"])
        batch_op.alter_column("space_id", existing_type=sa.String(length=36), nullable=False)

    # ### end Alembic commands ###
