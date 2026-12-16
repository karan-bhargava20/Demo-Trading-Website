"""Store replay state separately from all live execution tables."""

from alembic import op

revision = "0011_replay"
down_revision = "0010_trade_journal"
branch_labels = None
depends_on = None

TABLES = ("replay_sessions", "replay_wallets", "replay_orders", "replay_fills", "replay_positions")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.replay_sessions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
            symbol text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
            start_ts timestamptz NOT NULL, end_ts timestamptz NOT NULL,
            replay_timestamp timestamptz NOT NULL, clock_at timestamptz NOT NULL DEFAULT now(),
            speed smallint NOT NULL CHECK (speed BETWEEN 1 AND 10), playing boolean NOT NULL DEFAULT false,
            candle_snapshot jsonb NOT NULL, market_metadata jsonb NOT NULL, fx_rates jsonb NOT NULL DEFAULT '{}',
            UNIQUE (id,user_id), CHECK (replay_timestamp BETWEEN start_ts AND end_ts)
        );
        CREATE INDEX replay_owner_idx ON public.replay_sessions (user_id,created_at DESC);
        CREATE TABLE public.replay_wallets (
            replay_session_id uuid PRIMARY KEY, user_id uuid NOT NULL,
            initial_paise bigint NOT NULL CHECK (initial_paise > 0),
            cash_paise bigint NOT NULL CHECK (cash_paise >= 0),
            FOREIGN KEY (replay_session_id,user_id) REFERENCES public.replay_sessions (id,user_id) ON DELETE CASCADE
        );
        CREATE TABLE public.replay_orders (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), replay_session_id uuid NOT NULL, user_id uuid NOT NULL,
            body jsonb NOT NULL, idem_key text, status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','filled','cancelled','expired')),
            reason text, created_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
            triggered boolean NOT NULL DEFAULT false, reserved_paise bigint NOT NULL DEFAULT 0,
            oco_group uuid, reduce_only boolean NOT NULL DEFAULT false,
            UNIQUE (id,replay_session_id,user_id), UNIQUE (replay_session_id,idem_key),
            FOREIGN KEY (replay_session_id,user_id) REFERENCES public.replay_sessions (id,user_id) ON DELETE CASCADE
        );
        CREATE INDEX replay_pending_idx ON public.replay_orders (replay_session_id,created_at,id) WHERE status='pending';
        CREATE TABLE public.replay_fills (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), replay_session_id uuid NOT NULL, user_id uuid NOT NULL,
            order_id uuid NOT NULL UNIQUE, filled_at timestamptz NOT NULL, price numeric NOT NULL CHECK (price > 0),
            quantity numeric NOT NULL CHECK (quantity > 0), turnover_paise bigint NOT NULL, fees_paise bigint NOT NULL,
            realized_paise bigint, fx_fallback boolean NOT NULL DEFAULT false,
            FOREIGN KEY (order_id,replay_session_id,user_id)
                REFERENCES public.replay_orders (id,replay_session_id,user_id) ON DELETE CASCADE
        );
        CREATE INDEX replay_fills_owner_idx ON public.replay_fills (user_id,filled_at,id);
        CREATE TABLE public.replay_positions (
            replay_session_id uuid NOT NULL, user_id uuid NOT NULL, product text NOT NULL,
            quantity numeric NOT NULL CHECK (quantity <> 0), average_price numeric NOT NULL CHECK (average_price > 0),
            margin_paise bigint NOT NULL CHECK (margin_paise >= 0), cost_paise bigint NOT NULL CHECK (cost_paise >= 0),
            entry_fees_paise bigint NOT NULL CHECK (entry_fees_paise >= 0), opened_at timestamptz NOT NULL,
            PRIMARY KEY (replay_session_id,product),
            FOREIGN KEY (replay_session_id,user_id) REFERENCES public.replay_sessions (id,user_id) ON DELETE CASCADE
        );
    """)
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            REVOKE ALL ON public.{table} FROM PUBLIC,app_user_ops,app_server_ops;
            CREATE POLICY own_replay ON public.{table} TO app_server_ops
                USING (user_id=nullif(current_setting('app.user_id',true),'')::uuid)
                WITH CHECK (user_id=nullif(current_setting('app.user_id',true),'')::uuid);
            GRANT SELECT,INSERT ON public.{table} TO app_server_ops;
        """)
    op.execute("""
        GRANT UPDATE (replay_timestamp,clock_at,speed,playing) ON public.replay_sessions TO app_server_ops;
        GRANT UPDATE (cash_paise) ON public.replay_wallets TO app_server_ops;
        GRANT UPDATE (status,reason,reserved_paise,triggered) ON public.replay_orders TO app_server_ops;
        GRANT UPDATE (quantity,average_price,margin_paise,cost_paise,entry_fees_paise,opened_at), DELETE
            ON public.replay_positions TO app_server_ops;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.replay_fills,public.replay_positions,public.replay_orders,"
               "public.replay_wallets,public.replay_sessions")
