"""Keep a private journal entry for each closed live trade."""

from alembic import op

revision = "0010_trade_journal"
down_revision = "0009_refresh_reuse"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.trades ADD CONSTRAINT trades_id_user_key UNIQUE (id, user_id);
        CREATE TABLE public.journal_entries (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            trade_id uuid NOT NULL UNIQUE,
            user_id uuid NOT NULL,
            notes text NOT NULL DEFAULT '' CHECK (length(notes) <= 2000),
            tags text[] NOT NULL DEFAULT '{}'
                CHECK (cardinality(tags) <= 4 AND array_position(tags, NULL) IS NULL
                    AND tags <@ ARRAY['FOMO','MOVED_STOP_LOSS','OVERSIZED','NO_PLAN']::text[]),
            created_at timestamptz NOT NULL,
            FOREIGN KEY (trade_id, user_id) REFERENCES public.trades (id, user_id) ON DELETE CASCADE
        );
        CREATE INDEX journal_owner_date_idx ON public.journal_entries (user_id, created_at DESC, id DESC);
        ALTER TABLE public.journal_entries ENABLE ROW LEVEL SECURITY;
        REVOKE ALL ON public.journal_entries FROM PUBLIC, app_user_ops, app_server_ops;
        GRANT SELECT, INSERT (trade_id,user_id,created_at), UPDATE (notes,tags)
            ON public.journal_entries TO app_server_ops;
        CREATE POLICY own_closed_trade ON public.journal_entries TO app_server_ops
            USING (user_id = nullif(current_setting('app.user_id',true),'')::uuid)
            WITH CHECK (user_id = nullif(current_setting('app.user_id',true),'')::uuid AND EXISTS (
                SELECT 1 FROM public.trades t WHERE t.id=journal_entries.trade_id
                    AND t.user_id=journal_entries.user_id AND t.closed_at IS NOT NULL
            ));

        CREATE FUNCTION public.fn_journal_closed_trade() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            INSERT INTO public.journal_entries (trade_id,user_id,created_at)
            VALUES (NEW.id,NEW.user_id,NEW.closed_at)
            ON CONFLICT (trade_id) DO NOTHING;
            RETURN NEW;
        END;
        $$;
        REVOKE ALL ON FUNCTION public.fn_journal_closed_trade() FROM PUBLIC;
        CREATE TRIGGER journal_closed_trade
        AFTER INSERT OR UPDATE OF closed_at ON public.trades FOR EACH ROW
        WHEN (NEW.closed_at IS NOT NULL) EXECUTE FUNCTION public.fn_journal_closed_trade();

        INSERT INTO public.journal_entries (trade_id,user_id,created_at)
        SELECT id,user_id,closed_at FROM public.trades WHERE closed_at IS NOT NULL
        ON CONFLICT (trade_id) DO NOTHING;
        CREATE INDEX fills_entry_trade_idx ON public.fills (entry_trade_id) WHERE entry_trade_id IS NOT NULL;
        CREATE VIEW public.live_learning_results WITH (security_invoker=true) AS
            SELECT t.id,t.user_id,t.closed_at,t.realized_paise,j.tags, EXISTS (
                SELECT 1 FROM public.fills f JOIN public.risk_acks a ON a.order_id=f.order_id AND a.user_id=f.user_id
                WHERE f.entry_trade_id=t.id AND f.user_id=t.user_id
            ) AS risk_overridden
            FROM public.trades t JOIN public.journal_entries j ON j.trade_id=t.id AND j.user_id=t.user_id
            WHERE t.closed_at IS NOT NULL;
        REVOKE ALL ON public.live_learning_results FROM PUBLIC, app_user_ops;
        GRANT SELECT ON public.live_learning_results TO app_server_ops;
    """)


def downgrade() -> None:
    op.execute("""
        DROP TRIGGER journal_closed_trade ON public.trades;
        DROP FUNCTION public.fn_journal_closed_trade();
        DROP VIEW public.live_learning_results;
        DROP INDEX IF EXISTS public.fills_entry_trade_idx;
        DROP TABLE public.journal_entries;
        ALTER TABLE public.trades DROP CONSTRAINT trades_id_user_key;
    """)
