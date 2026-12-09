"""Persist live orders, positions and watcher recovery state."""

from alembic import op

revision = "0007_trading"
down_revision = "0006_chart_usage"
branch_labels = None
depends_on = None

ACCOUNT_TABLES = ("orders", "fills", "positions", "trades", "risk_acks")
CONTEXT = "nullif(current_setting('app.user_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.wallets ADD COLUMN created_at timestamptz NOT NULL DEFAULT now(),
            ADD COLUMN archived_at timestamptz, ADD COLUMN reset_at timestamptz;
        ALTER TABLE public.wallets ADD CONSTRAINT wallets_id_user_key UNIQUE (id, user_id);
        CREATE TABLE public.orders (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
            wallet_id uuid NOT NULL,
            FOREIGN KEY (wallet_id, user_id) REFERENCES public.wallets (id, user_id) ON DELETE CASCADE,
            symbol text NOT NULL, product text NOT NULL, body jsonb NOT NULL,
            source text NOT NULL CHECK (source IN ('manual','bracket','square_off','stop_out','reset','ai')),
            proposal_id uuid UNIQUE, idem_key text, idem_body_hash text, submit_result jsonb,
            parent_id uuid REFERENCES public.orders ON DELETE CASCADE, oco_group uuid,
            reduce_only boolean NOT NULL DEFAULT false, triggered boolean NOT NULL DEFAULT false,
            status text NOT NULL DEFAULT 'pending' CHECK (status IN (
                'pending','filled','cancelled','cancelled_insufficient_funds','expired')),
            reason text, reserved_paise bigint NOT NULL DEFAULT 0 CHECK (reserved_paise >= 0),
            created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
            evaluated_at timestamptz, updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (id, user_id), UNIQUE (user_id, idem_key)
        );
        CREATE INDEX orders_pending_idx ON public.orders (symbol, created_at) WHERE status = 'pending';
        CREATE INDEX orders_account_idx ON public.orders (wallet_id, created_at DESC);
        CREATE TABLE public.tick_sequences (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, symbol text NOT NULL,
            tick_key text NOT NULL, observed_at timestamptz NOT NULL, UNIQUE(symbol,tick_key),
            source text NOT NULL, bid numeric NOT NULL, ask numeric NOT NULL, last numeric NOT NULL
        );
        CREATE INDEX tick_sequences_observed_idx ON public.tick_sequences(observed_at);
        CREATE TABLE public.fills (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL,
            order_id uuid NOT NULL UNIQUE, tick_seq bigint NOT NULL,
            FOREIGN KEY (order_id,user_id) REFERENCES public.orders (id,user_id) ON DELETE CASCADE,
            quantity numeric NOT NULL CHECK (quantity > 0), price numeric NOT NULL CHECK (price > 0),
            turnover_paise bigint NOT NULL, fees_paise bigint NOT NULL,
            quote_json jsonb NOT NULL, breakdown jsonb NOT NULL, fx_rate numeric, fx_markup_bps numeric,
            catch_up boolean NOT NULL, filled_at timestamptz NOT NULL,
            UNIQUE (order_id,tick_seq)
        );
        CREATE TABLE public.trades (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL, wallet_id uuid NOT NULL,
            FOREIGN KEY (wallet_id,user_id) REFERENCES public.wallets (id,user_id) ON DELETE CASCADE,
            symbol text NOT NULL, product text NOT NULL, side text NOT NULL CHECK (side IN ('buy','sell')),
            opened_at timestamptz NOT NULL, closed_at timestamptz,
            opened_quantity numeric NOT NULL, closed_quantity numeric NOT NULL DEFAULT 0,
            average_entry numeric NOT NULL, average_exit numeric,
            realized_paise bigint NOT NULL DEFAULT 0,
            price_effect_paise bigint NOT NULL DEFAULT 0, fx_effect_paise bigint NOT NULL DEFAULT 0,
            entry_fees_paise bigint NOT NULL DEFAULT 0, exit_fees_paise bigint NOT NULL DEFAULT 0,
            exit_reason text
        );
        ALTER TABLE public.fills ADD COLUMN entry_trade_id uuid REFERENCES public.trades ON DELETE SET NULL,
            ADD COLUMN exit_trade_id uuid REFERENCES public.trades ON DELETE SET NULL;
        CREATE INDEX trades_account_idx ON public.trades (wallet_id, opened_at DESC);
        CREATE TABLE public.positions (
            user_id uuid NOT NULL, wallet_id uuid NOT NULL, symbol text NOT NULL, product text NOT NULL,
            FOREIGN KEY (wallet_id,user_id) REFERENCES public.wallets (id,user_id) ON DELETE CASCADE,
            quantity numeric NOT NULL CHECK (quantity <> 0), average_price numeric NOT NULL,
            trade_id uuid NOT NULL REFERENCES public.trades ON DELETE CASCADE,
            margin_paise bigint NOT NULL CHECK (margin_paise >= 0),
            cost_paise bigint NOT NULL CHECK (cost_paise >= 0),
            entry_fees_paise bigint NOT NULL CHECK (entry_fees_paise >= 0),
            PRIMARY KEY(wallet_id,symbol,product)
        );
        CREATE TABLE public.risk_acks (
            order_id uuid PRIMARY KEY, user_id uuid NOT NULL,
            FOREIGN KEY (order_id,user_id) REFERENCES public.orders (id,user_id) ON DELETE CASCADE,
            risk_pct numeric, equity_paise bigint NOT NULL, acknowledged_at timestamptz NOT NULL DEFAULT now(),
            kind text NOT NULL CHECK (kind IN ('over_1pct','no_stop'))
        );
        CREATE TABLE public.watcher_state (
            id boolean PRIMARY KEY DEFAULT true CHECK(id), last_ok_at timestamptz
        );
        CREATE OR REPLACE FUNCTION public.fn_live_watcher_registry()
        RETURNS TABLE (order_id uuid, user_id uuid, wallet_id uuid, symbol text, product text, body jsonb,
                       created_at timestamptz, expires_at timestamptz, evaluated_at timestamptz,
                       triggered boolean, oco_group uuid, source text)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT id,user_id,wallet_id,symbol,product,body,created_at,expires_at,evaluated_at,triggered,oco_group,source
              FROM public.orders WHERE status='pending' ORDER BY created_at,id
        $$;
        CREATE OR REPLACE FUNCTION public.fn_live_margin_registry()
        RETURNS TABLE (user_id uuid, wallet_id uuid, symbol text, product text)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT user_id,wallet_id,symbol,product FROM public.positions WHERE product IN ('intraday','forex')
        $$;
        CREATE FUNCTION public.fn_prune_live_ticks() RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
            DELETE FROM public.tick_sequences WHERE observed_at < now() - interval '30 days'
        $$;
        REVOKE ALL ON FUNCTION public.fn_live_watcher_registry(), public.fn_live_margin_registry(),
            public.fn_prune_live_ticks() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.fn_live_watcher_registry(), public.fn_live_margin_registry(),
            public.fn_prune_live_ticks() TO app_server_ops;
        REVOKE ALL ON public.tick_sequences, public.watcher_state FROM PUBLIC,app_user_ops,app_server_ops;
        GRANT SELECT,INSERT ON public.tick_sequences TO app_server_ops;
        GRANT SELECT,INSERT,UPDATE ON public.watcher_state TO app_server_ops;
        GRANT UPDATE (cash_paise,status,archived_at), INSERT (user_id,initial_paise,cash_paise,reset_at)
            ON public.wallets TO app_server_ops;
        CREATE POLICY insert_own_ledger ON public.ledger FOR INSERT TO app_server_ops
            WITH CHECK (EXISTS (SELECT 1 FROM public.wallets WHERE id=wallet_id));
        GRANT INSERT ON public.ledger,public.notifications,public.usage_events TO app_server_ops;
        GRANT UPDATE (read_at) ON public.notifications TO app_server_ops;
    """)
    for table in ACCOUNT_TABLES:
        op.execute(f"""
            REVOKE ALL ON public.{table} FROM PUBLIC,app_user_ops,app_server_ops;
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY trading_owner ON public.{table} TO app_server_ops
                USING (user_id = {CONTEXT}) WITH CHECK (user_id = {CONTEXT});
            GRANT SELECT,INSERT ON public.{table} TO app_server_ops;
        """)
    op.execute("""
        GRANT UPDATE ON public.orders,public.positions,public.trades TO app_server_ops;
        GRANT DELETE ON public.positions TO app_server_ops;
    """)


def downgrade() -> None:
    op.execute("""
        DROP FUNCTION IF EXISTS public.fn_prune_live_ticks();
        DROP FUNCTION public.fn_live_margin_registry(), public.fn_live_watcher_registry();
        DROP TABLE public.risk_acks,public.fills,public.positions,public.trades,public.orders,
            public.tick_sequences,public.watcher_state;
        REVOKE UPDATE (cash_paise,status,archived_at), INSERT (user_id,initial_paise,cash_paise,reset_at)
            ON public.wallets FROM app_server_ops;
        REVOKE INSERT ON public.ledger,public.notifications,public.usage_events FROM app_server_ops;
        REVOKE UPDATE (read_at) ON public.notifications FROM app_server_ops;
        DROP POLICY insert_own_ledger ON public.ledger;
        ALTER TABLE public.wallets DROP CONSTRAINT wallets_id_user_key,
            DROP COLUMN created_at,DROP COLUMN archived_at,DROP COLUMN reset_at;
    """)
