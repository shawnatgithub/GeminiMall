"""Transactional coordination for allocation and shared configuration."""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("project_resources",
        sa.Column("project_id", sa.String(64), nullable=False),
        sa.Column("resource", sa.String(64), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("project_id", "resource"))


def downgrade():
    raise RuntimeError("Destructive downgrade is disabled; rehearse compatible application rollback on a restored copy")
