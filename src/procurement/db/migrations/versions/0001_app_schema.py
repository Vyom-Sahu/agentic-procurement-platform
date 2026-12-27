"""app schema"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("roles", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        schema="app",
    )
    op.create_table(
        "purchase_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("requester_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("scenario", sa.Text(), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("needed_by", sa.Date(), nullable=False),
        sa.Column("budget_inr", sa.Numeric(precision=14, scale=2, asdecimal=False), nullable=False),
        sa.Column(
            "status",
            sa.Enum("draft", "submitted", name="request_status", schema="app"),
            server_default="draft",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["requester_id"], ["app.users.id"], name=op.f("fk_purchase_requests_requester_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_requests")),
        schema="app",
    )
    op.create_index(
        op.f("ix_purchase_requests_requester_id"),
        "purchase_requests",
        ["requester_id"],
        unique=False,
        schema="app",
    )
    op.create_table(
        "quotation_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("supplier_id", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("file_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["app.purchase_requests.id"],
            name=op.f("fk_quotation_documents_request_id_purchase_requests"),
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["app.users.id"], name=op.f("fk_quotation_documents_uploaded_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quotation_documents")),
        sa.UniqueConstraint(
            "request_id", "file_hash", name=op.f("uq_quotation_documents_request_id_file_hash")
        ),
        schema="app",
    )
    op.create_table(
        "runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "running",
                "awaiting_approval",
                "completed",
                "failed",
                name="run_status",
                schema="app",
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("events_dropped", sa.Integer(), server_default="0", nullable=False),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["app.purchase_requests.id"],
            name=op.f("fk_runs_request_id_purchase_requests"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_runs")),
        schema="app",
    )
    op.create_index(op.f("ix_runs_request_id"), "runs", ["request_id"], unique=False, schema="app")
    op.create_table(
        "approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("open", "approved", "rejected", name="approval_status", schema="app"),
            server_default="open",
            nullable=False,
        ),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["app.users.id"], name=op.f("fk_approvals_decided_by_users")
        ),
        sa.ForeignKeyConstraint(["run_id"], ["app.runs.id"], name=op.f("fk_approvals_run_id_runs")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approvals")),
        sa.UniqueConstraint("run_id", name=op.f("uq_approvals_run_id")),
        schema="app",
    )
    op.create_table(
        "procurement_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("recommendation", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("chosen_supplier_id", sa.Integer(), nullable=False),
        sa.Column("total_inr", sa.Numeric(precision=14, scale=2, asdecimal=False), nullable=False),
        sa.Column("po_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["app.purchase_requests.id"],
            name=op.f("fk_procurement_decisions_request_id_purchase_requests"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["app.runs.id"], name=op.f("fk_procurement_decisions_run_id_runs")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_procurement_decisions")),
        sa.UniqueConstraint("run_id", name=op.f("uq_procurement_decisions_run_id")),
        schema="app",
    )
    op.create_table(
        "run_events",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column(
            "ts", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("node", sa.Text(), nullable=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"], ["app.runs.id"], name=op.f("fk_run_events_run_id_runs")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_run_events")),
        sa.UniqueConstraint("run_id", "seq", name=op.f("uq_run_events_run_id_seq")),
        schema="app",
    )
    # The documents server may read this one table and nothing else in the app schema.
    op.execute("GRANT SELECT ON app.quotation_documents TO docs_writer")


def downgrade() -> None:
    op.drop_table("run_events", schema="app")
    op.drop_table("procurement_decisions", schema="app")
    op.drop_table("approvals", schema="app")
    op.drop_index(op.f("ix_runs_request_id"), table_name="runs", schema="app")
    op.drop_table("runs", schema="app")
    op.drop_table("quotation_documents", schema="app")
    op.drop_index(
        op.f("ix_purchase_requests_requester_id"), table_name="purchase_requests", schema="app"
    )
    op.drop_table("purchase_requests", schema="app")
    op.drop_table("users", schema="app")
    for enum in ("approval_status", "run_status", "request_status"):
        op.execute(f"DROP TYPE app.{enum}")
