import sqlalchemy as sa
from alembic import op

revision = "b7a3d92e51c4"
down_revision = "1c0d839f75b2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
    )


def downgrade():
    op.drop_table("products")
