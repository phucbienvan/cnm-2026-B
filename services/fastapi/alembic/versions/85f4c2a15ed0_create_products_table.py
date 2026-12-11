"""create products table

Revision ID: 85f4c2a15ed0
Revises: 1c0d839f75b2
Create Date: 2026-12-04 15:39:03.554725

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '85f4c2a15ed0'
down_revision: Union[str, Sequence[str], None] = '1c0d839f75b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("id",sa.Integer(),primary_key= True   ,autoincrement =True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("price",sa.Integer(), nullable    = False ),
        sa.Column("description",sa.Text(),nullable=True ),
        sa.Column("user_id", sa.Integer(), nullable  =True    ),
        sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("products")
