"""Create the products table."""

from alembic import op

revision = "a61d49e80c32"
down_revision = "1c0d839f75b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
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
    op.drop_table("products")
