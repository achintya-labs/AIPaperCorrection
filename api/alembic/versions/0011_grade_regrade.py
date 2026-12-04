"""Single-question re-evaluation: a queued job on the grade (regrade_* columns)

Revision ID: 0011
Revises: 0010
"""
from alembic import op
import sqlalchemy as sa


revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("grades") as batch:
        batch.add_column(sa.Column("regrade_status", sa.String(length=20), nullable=True))
        batch.add_column(sa.Column("regrade_rubric_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("regrade_error", sa.Text(), nullable=True))
        batch.add_column(sa.Column("regrade_claimed_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("regrade_claimed_by", sa.String(length=100), nullable=True))
        batch.create_foreign_key("fk_grades_regrade_rubric", "rubrics", ["regrade_rubric_id"], ["id"])
        batch.create_index("ix_grades_regrade_status", ["regrade_status"])


def downgrade() -> None:
    with op.batch_alter_table("grades") as batch:
        batch.drop_index("ix_grades_regrade_status")
        batch.drop_constraint("fk_grades_regrade_rubric", type_="foreignkey")
        for col in ("regrade_claimed_by", "regrade_claimed_at", "regrade_error", "regrade_rubric_id", "regrade_status"):
            batch.drop_column(col)
