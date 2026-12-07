"""Store in-app Contact/Report submissions."""

import sqlalchemy as sa
from alembic import op

revision = "0003_support_requests"
down_revision = "0002_feature_flags"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "support_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid()),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("reply_email", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default="new"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.execute("GRANT INSERT ON public.support_requests TO app_server_ops")
    op.execute("ALTER TABLE public.support_requests ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY support_anonymous_insert ON public.support_requests "
        "FOR INSERT TO app_server_ops WITH CHECK (user_id IS NULL)"
    )


def downgrade() -> None:
    op.drop_table("support_requests")
