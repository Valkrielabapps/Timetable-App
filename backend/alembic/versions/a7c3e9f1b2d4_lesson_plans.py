"""lesson plans and their uploaded files

Revision ID: a7c3e9f1b2d4
Revises: e5b1c9d3a7f2
Create Date: 2026-12-26 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7c3e9f1b2d4'
down_revision: Union[str, None] = 'e5b1c9d3a7f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'lesson_plans',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('school_id', sa.Integer(), sa.ForeignKey('schools.id'), nullable=False),
        sa.Column('teacher_id', sa.Integer(), sa.ForeignKey('teachers.id', ondelete='SET NULL'), nullable=True),
        sa.Column('teacher_name', sa.String(length=200), nullable=False),
        sa.Column('author_user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('title', sa.String(length=160), nullable=False),
        sa.Column('date_from', sa.Date(), nullable=False),
        sa.Column('date_to', sa.Date(), nullable=False),
        sa.Column('content', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('reviewer_comment', sa.Text(), nullable=True),
        sa.Column('reviewed_by_user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('reviewed_by_name', sa.String(length=200), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_lesson_plans_school_id', 'lesson_plans', ['school_id'])
    op.create_index('ix_lesson_plans_teacher_id', 'lesson_plans', ['teacher_id'])
    op.create_index('ix_lesson_plans_author_user_id', 'lesson_plans', ['author_user_id'])
    op.create_index('ix_lesson_plans_date_from', 'lesson_plans', ['date_from'])
    op.create_index('ix_lesson_plans_status', 'lesson_plans', ['status'])

    op.create_table(
        'lesson_plan_files',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('lesson_plans.id', ondelete='CASCADE'), nullable=False),
        sa.Column('filename', sa.String(length=200), nullable=False),
        sa.Column('content_type', sa.String(length=100), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('storage_key', sa.String(length=300), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_lesson_plan_files_plan_id', 'lesson_plan_files', ['plan_id'])


def downgrade() -> None:
    op.drop_table('lesson_plan_files')
    op.drop_table('lesson_plans')
