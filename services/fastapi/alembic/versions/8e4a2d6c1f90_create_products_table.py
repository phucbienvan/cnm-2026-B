"""Create products table."""

from alembic import op

revision = "8e4a2d6c1f90"
down_revision = "a6c3e91b4d72"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE products (
            id serial PRIMARY KEY,
            name varchar(255) NOT NULL,
            price integer NOT NULL,
            description text NOT NULL,
            user_id integer REFERENCES users(id) ON DELETE SET NULL
        )
    """)


def downgrade() -> None:
    op.drop_table("products")
