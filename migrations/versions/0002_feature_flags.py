"""Create the Phase 0 feature flag registry."""

import sqlalchemy as sa
from alembic import op

revision = "0002_feature_flags"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    flags = op.create_table(
        "feature_flags",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("signoff_ref", sa.Text()),
        sa.Column("signoff_kind", sa.Text()),
        sa.Column("changed_by", sa.Text()),
        sa.Column(
            "changed_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "NOT enabled OR COALESCE(length(btrim(signoff_ref)), 0) > 0",
            name="feature_flags_enabled_requires_signoff",
        ),
        sa.CheckConstraint(
            "key IN ('voice', 'minors', 'public_ai')",
            name="feature_flags_known_key",
        ),
    )
    op.bulk_insert(flags, [{"key": key} for key in ("voice", "minors", "public_ai")])
    op.execute("GRANT SELECT ON public.feature_flags TO app_server_ops")


def downgrade() -> None:
    op.drop_table("feature_flags")
