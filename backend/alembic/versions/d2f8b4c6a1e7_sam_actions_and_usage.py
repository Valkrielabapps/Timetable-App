"""Sam's action log (one-time cards) and daily usage per school

Revision ID: d2f8b4c6a1e7
Revises: c7e3a9d1f5b2
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d2f8b4c6a1e7"
down_revision = "c7e3a9d1f5b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sam_actions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("school_id", sa.Integer(), sa.ForeignKey("schools.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("token_id", sa.String(64), nullable=False, unique=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("op", sa.String(8), nullable=False, server_default="apply"),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("title", sa.String(200), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("timetable_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_sam_actions_school_id", "sam_actions", ["school_id"])
    op.create_index("ix_sam_actions_created_at", "sam_actions", ["created_at"])
    op.create_table(
        "sam_usage",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("school_id", sa.Integer(), sa.ForeignKey("schools.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        *[sa.Column(c, sa.Integer(), nullable=False, server_default="0") for c in (
            "questions", "input_tokens", "output_tokens", "lookups", "proposals", "applied",
            "ai_errors", "tool_errors", "action_errors")],
        sa.UniqueConstraint("school_id", "day", name="uq_sam_usage_school_day"),
    )
    op.create_index("ix_sam_usage_school_id", "sam_usage", ["school_id"])
    op.create_index("ix_sam_usage_day", "sam_usage", ["day"])


def downgrade() -> None:
    op.drop_index("ix_sam_usage_day", table_name="sam_usage")
    op.drop_index("ix_sam_usage_school_id", table_name="sam_usage")
    op.drop_table("sam_usage")
    op.drop_index("ix_sam_actions_created_at", table_name="sam_actions")
    op.drop_index("ix_sam_actions_school_id", table_name="sam_actions")
    op.drop_table("sam_actions")
