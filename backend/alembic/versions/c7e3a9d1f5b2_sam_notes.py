"""What a school told Sam that isn't saved elsewhere (Saturday is a half day...)

Revision ID: c7e3a9d1f5b2
Revises: b5d1e7a3c9f2
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c7e3a9d1f5b2"
down_revision = "b5d1e7a3c9f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sam_notes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("school_id", sa.Integer(), sa.ForeignKey("schools.id", ondelete="CASCADE"), nullable=False),
        sa.Column("text", sa.String(300), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_sam_notes_school_id", "sam_notes", ["school_id"])


def downgrade() -> None:
    op.drop_index("ix_sam_notes_school_id", table_name="sam_notes")
    op.drop_table("sam_notes")
