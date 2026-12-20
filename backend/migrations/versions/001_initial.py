import sqlalchemy as sa
from alembic import op

revision = "001"
down_revision = None


def upgrade():
    op.create_table(
        "records",
        sa.Column("kind", sa.String, primary_key=True),
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("slot", sa.Integer, unique=True),
        sa.Column("payload", sa.Text, nullable=False),
    )
    op.create_table(
        "receipts",
        sa.Column("key", sa.String, primary_key=True),
        sa.Column("digest", sa.String, nullable=False),
        sa.Column("expires", sa.Integer, nullable=False, index=True),
        sa.Column("response", sa.Text, nullable=False),
    )
    op.create_table(
        "events",
        sa.Column("sequence", sa.Integer, primary_key=True),
        sa.Column("payload", sa.Text, nullable=False),
        sqlite_autoincrement=True,
    )


def downgrade():
    for table in ("events", "receipts", "records"):
        op.drop_table(table)
