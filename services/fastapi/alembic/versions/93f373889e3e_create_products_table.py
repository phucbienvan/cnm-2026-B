"""create products table

Revision ID: 93f373889e3e
Revises: 1c0d839f75b2
Create Date: 2026-12-02 21:04:19.605189

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '93f373889e3e'
down_revision: Union[str, Sequence[str], None] = '1c0d839f75b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'products',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('price', sa.Numeric(10, 2), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
    )
    op.create_index('ix_products_user_id', 'products', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_products_user_id', table_name='products')
    op.drop_table('products')
