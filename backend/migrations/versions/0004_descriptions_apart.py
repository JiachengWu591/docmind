"""descriptions of pictures apart from the words of the document

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chunks", sa.Column("description", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_chunks_only_figures_described"), "chunks", "description IS NULL OR kind = 'figure'"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_chunks_only_figures_described"), "chunks", type_="check")
    op.drop_column("chunks", "description")
