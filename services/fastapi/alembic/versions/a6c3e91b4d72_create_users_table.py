"""Create users table."""

from alembic import op

revision = "a6c3e91b4d72"
down_revision = "1c0d839f75b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE users (
            id serial PRIMARY KEY,
            name varchar(255) NOT NULL,
            email varchar(255) NOT NULL UNIQUE,
            email_verified_at timestamptz,
            password varchar(255) NOT NULL,
            remember_token varchar(100),
            created_at timestamptz,
            updated_at timestamptz
        )
    """)


def downgrade() -> None:
    op.drop_table("users")
