"""Store non-executable AI proposals and bounded quota counters."""

from alembic import op

revision = "0012_ai_agent"
down_revision = "0011_replay"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.order_proposals (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
            params jsonb NOT NULL, params_hash text NOT NULL, token_hash text NOT NULL UNIQUE,
            status text NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed','confirmed','expired','cancelled','rejected')),
            expires_at timestamptz NOT NULL,
            order_id uuid REFERENCES public.orders ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(), confirmed_at timestamptz,
            UNIQUE (id,user_id)
        );
        CREATE INDEX proposals_by_owner ON public.order_proposals(user_id,expires_at);
        ALTER TABLE public.orders ADD CONSTRAINT orders_proposal_owner_fk
            FOREIGN KEY (proposal_id,user_id) REFERENCES public.order_proposals(id,user_id)
            ON DELETE SET NULL (proposal_id);
        ALTER TABLE public.order_proposals ENABLE ROW LEVEL SECURITY;
        REVOKE ALL ON public.order_proposals FROM PUBLIC,app_user_ops,app_server_ops;
        GRANT SELECT, INSERT (user_id,params,params_hash,token_hash,expires_at),
            UPDATE (status,order_id,confirmed_at) ON public.order_proposals TO app_server_ops;
        CREATE POLICY own_proposal ON public.order_proposals TO app_server_ops
            USING (user_id=nullif(current_setting('app.user_id',true),'')::uuid)
            WITH CHECK (user_id=nullif(current_setting('app.user_id',true),'')::uuid);

        ALTER POLICY privacy_notice_insert ON public.consents WITH CHECK (type IN ('privacy','ai_third_party'));
        GRANT INSERT (user_id,day,metric,count), UPDATE (count) ON public.usage_counters TO app_server_ops;

        CREATE TABLE public.agent_quota_windows (
            metric text NOT NULL, window_start timestamptz NOT NULL, count bigint NOT NULL CHECK (count >= 0),
            PRIMARY KEY (metric,window_start)
        );
        REVOKE ALL ON public.agent_quota_windows FROM PUBLIC,app_user_ops,app_server_ops;
        GRANT SELECT, INSERT, UPDATE (count), DELETE ON public.agent_quota_windows TO app_server_ops;
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE public.orders DROP CONSTRAINT orders_proposal_owner_fk;
        DROP TABLE public.order_proposals, public.agent_quota_windows;
        REVOKE INSERT (user_id,day,metric,count), UPDATE (count) ON public.usage_counters FROM app_server_ops;
        ALTER POLICY privacy_notice_insert ON public.consents WITH CHECK (type='privacy');
    """)
