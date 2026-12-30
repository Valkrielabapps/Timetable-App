"""payment orders remember how many teachers they pay for

Revision ID: b4e8d2c6a1f9
Revises: a7c3e9f1b2d4
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'b4e8d2c6a1f9'
down_revision: Union[str, None] = 'a7c3e9f1b2d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('payment_orders', sa.Column('teachers', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('payment_orders', 'teachers')
