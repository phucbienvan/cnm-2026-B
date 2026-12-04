"""Create documents and document chunks."""

from alembic import op

from app.core.config import settings

revision = "1c0d839f75b2"
down_revision = None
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
    op.execute("CREATE INDEX products_user_id_idx ON products (user_id)")


def downgrade() -> None:
    op.drop_table("products")