"""Register integrations and prevent concurrent duplicate active uploads."""
import sqlalchemy as sa
from alembic import op

revision = "91a23bf721cb"
down_revision = "860a60d45746"


def upgrade():
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("mcp_servers"):
        op.create_table("mcp_servers", sa.Column("id", sa.String, primary_key=True),
                        sa.Column("user_id", sa.String, index=True, nullable=False),
                        sa.Column("name", sa.String, nullable=False),
                        sa.Column("transport", sa.String, nullable=False),
                        sa.Column("url", sa.Text), sa.Column("headers", sa.JSON),
                        sa.Column("command", sa.String), sa.Column("args", sa.JSON),
                        sa.Column("env", sa.JSON), sa.Column("enabled", sa.Boolean, nullable=False),
                        sa.Column("created_at", sa.TIMESTAMP, server_default=sa.func.now()),
                        sa.Column("updated_at", sa.TIMESTAMP, server_default=sa.func.now()))
    # Existing unreviewed integrations must be explicitly enabled again.
    op.execute("UPDATE mcp_servers SET enabled = false")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_upload_pending ON documents "
               "(session_id, file_hash) WHERE status IN ('UPLOADED','QUEUED','PROCESSING')")


def downgrade():
    op.drop_index("uq_upload_pending", table_name="documents")
    # Preserve configuration data, including pre-existing tables.
