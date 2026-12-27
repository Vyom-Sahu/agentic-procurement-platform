"""audit log"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("chain_id", sa.Text(), nullable=False),
        sa.Column("chain_seq", sa.BigInteger(), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "actor_type",
            sa.Enum("user", "agent", "mcp", "system", name="actor_type", schema="app"),
            nullable=False,
        ),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("resource", sa.Text(), nullable=False),
        sa.Column("canonical", sa.Text(), nullable=False),
        sa.Column("prev_hash", sa.LargeBinary(), nullable=False),
        sa.Column("record_hash", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_log")),
        sa.UniqueConstraint("chain_id", "chain_seq", name=op.f("uq_audit_log_chain_id_chain_seq")),
        schema="app",
    )
    op.create_index(
        op.f("ix_audit_log_chain_id_resource_event_type"),
        "audit_log",
        ["chain_id", "resource", "event_type"],
        unique=False,
        schema="app",
    )
    op.execute(
        """
        CREATE FUNCTION app.audit_reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'app.audit_log is append-only: % rejected', TG_OP;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER audit_reject_mutation BEFORE UPDATE OR DELETE ON app.audit_log "
        "FOR EACH ROW EXECUTE FUNCTION app.audit_reject_mutation()"
    )
    op.execute(
        "CREATE TRIGGER audit_reject_truncate BEFORE TRUNCATE ON app.audit_log "
        "FOR EACH STATEMENT EXECUTE FUNCTION app.audit_reject_mutation()"
    )
    op.execute("GRANT INSERT, SELECT ON app.audit_log TO audit_writer")
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON app.audit_log FROM app_rw")


def downgrade() -> None:
    op.drop_index(
        op.f("ix_audit_log_chain_id_resource_event_type"), table_name="audit_log", schema="app"
    )
    op.drop_table("audit_log", schema="app")
    op.execute("DROP FUNCTION app.audit_reject_mutation")
    op.execute("DROP TYPE app.actor_type")
