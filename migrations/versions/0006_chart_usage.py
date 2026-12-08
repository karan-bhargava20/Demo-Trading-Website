"""Record validated chart selections under the authenticated user scope."""

from alembic import op

revision = "0006_chart_usage"
down_revision = "0005_guardian_consent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION public.fn_chart_usage(p_user uuid, p_event text, p_value text)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
            INSERT INTO public.usage_events (user_id, feature_key, event, meta)
                SELECT p_user, 'chart', p_event, jsonb_build_object('value', p_value)
                WHERE p_user = NULLIF(current_setting('app.user_id', true), '')::uuid
                  AND CASE p_event
                    WHEN 'chart_type_changed' THEN p_value IN ('candles', 'line')
                    WHEN 'indicator_added' THEN p_value IN ('EMA', 'SMA', 'RSI', 'Volume')
                    WHEN 'drawing_used' THEN p_value IN ('trend', 'horizontal', 'vertical', 'rr')
                    WHEN 'timeframe_changed' THEN p_value IN ('1m','3m','5m','15m','30m','1h','1D')
                    ELSE false END;
        $fn$;
        REVOKE ALL ON FUNCTION public.fn_chart_usage(uuid,text,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.fn_chart_usage(uuid,text,text) TO app_server_ops;
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION public.fn_chart_usage(uuid,text,text)")
