"""Create products table."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import BIGINT

revision = "20261204_products"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("price", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("user_id", BIGINT(unsigned=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_products_user"),
        sa.Index("ix_products_user_id", "user_id"),
        mysql_engine="InnoDB",
    )


def downgrade() -> None:
    op.drop_table("products")
