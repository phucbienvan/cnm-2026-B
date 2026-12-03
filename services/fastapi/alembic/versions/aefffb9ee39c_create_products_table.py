"""create products table

Revision ID: aefffb9ee39c
Revises: 1c0d839f75b2
Create Date: 2026-12-04 01:04:38.421308

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'aefffb9ee39c'
down_revision: Union[str, Sequence[str], None] = '1c0d839f75b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("""
        CREATE TABLE products (
            id bigserial PRIMARY KEY,
            name varchar(255) NOT NULL,
            description text NOT NULL,
            price integer NOT NULL,
            user_id integer,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            deleted_at timestamptz
        )
    """)

def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("products")
