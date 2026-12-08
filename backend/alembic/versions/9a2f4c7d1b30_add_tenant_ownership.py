"""Add tenant ownership to derived business records.

Revision ID: 9a2f4c7d1b30
Revises: 4c9b3a3fc039
"""
from alembic import op
import sqlalchemy as sa

revision = "9a2f4c7d1b30"
down_revision = "4c9b3a3fc039"
branch_labels = None
depends_on = None

def upgrade():
    for table in ("commitments", "tasks", "meetings"):
        op.add_column(table, sa.Column("owner_user_id", sa.String(length=36), nullable=True))
        op.create_foreign_key(f"fk_{table}_owner_user_id_users", table, "users", ["owner_user_id"], ["id"], ondelete="CASCADE")
        op.create_index(f"ix_{table}_owner_user_id", table, ["owner_user_id"])
    bind = op.get_bind()
    bind.execute(sa.text("UPDATE commitments c SET owner_user_id = a.user_id FROM email_messages e JOIN connected_accounts a ON a.id = e.connected_account_id WHERE c.source_email_id = e.id AND c.owner_user_id IS NULL"))
    bind.execute(sa.text("UPDATE tasks t SET owner_user_id = a.user_id FROM email_messages e JOIN connected_accounts a ON a.id = e.connected_account_id WHERE t.source_email_id = e.id AND t.owner_user_id IS NULL"))
    bind.execute(sa.text("UPDATE meetings m SET owner_user_id = a.user_id FROM email_messages e JOIN connected_accounts a ON a.id = e.connected_account_id WHERE m.source_email_id = e.id AND m.owner_user_id IS NULL"))

def downgrade():
    for table in ("meetings", "tasks", "commitments"):
        op.drop_index(f"ix_{table}_owner_user_id", table_name=table)
        op.drop_constraint(f"fk_{table}_owner_user_id_users", table, type_="foreignkey")
        op.drop_column(table, "owner_user_id")
