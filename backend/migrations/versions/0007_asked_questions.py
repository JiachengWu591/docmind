"""what became of each question, in numbers

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "asked_questions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("by_admin", sa.Boolean(), nullable=False),
        sa.Column(
            "outcome",
            sa.Enum(
                "answered",
                "not_in_documents",
                "which_document",
                "BUDGET_EXHAUSTED",
                "SEARCH_UNAVAILABLE",
                "NO_ANSWER",
                "ANSWER_REJECTED",
                "INTERNAL",
                "DAILY_LIMIT",
                name="outcome",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("seconds", sa.Float(), nullable=False),
        sa.Column("cost_cny", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asked_questions")),
    )
    op.create_index(op.f("ix_asked_questions_day"), "asked_questions", ["day"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_asked_questions_day"), table_name="asked_questions")
    op.drop_table("asked_questions")
