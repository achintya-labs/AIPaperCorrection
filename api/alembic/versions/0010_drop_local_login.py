"""Drop the legacy local-login columns (users.password_hash, users.token_version)

Sign-in is Tinyauth + LDAP only now. Nothing reads these columns any more, and `run.sh migrate` (which exports users to
LLDAP) never needed them, so they can go at any time. Safe to re-run: it only drops what is still there.

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa


revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("users")}
    with op.batch_alter_table("users") as batch:
        for col in ("password_hash", "token_version"):
            if col in have:
                batch.drop_column(col)


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("password_hash", sa.String(length=255), nullable=False, server_default=""))
        batch.add_column(sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"))
