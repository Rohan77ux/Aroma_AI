"""Store per-account OAuth credentials."""
import sqlalchemy as sa
from alembic import op

revision = "2b6f4a8d1c03"
down_revision = "91a23bf721cb"


def upgrade():
    op.create_table(
        "oauth_credentials",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=False),
        sa.UniqueConstraint("user_id", "provider", name="uq_oauth_user_provider"),
    )


def downgrade():
    op.drop_table("oauth_credentials")
