"""Create products table."""

from alembic import op
import sqlalchemy as sa

revision = "8eac04d9137b"
down_revision = "1c0d839f75b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("price", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("products")
