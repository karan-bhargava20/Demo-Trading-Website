"""Revoke the active session when an unexpired rotated refresh token is reused."""

from alembic import op

revision = "0009_refresh_reuse"
down_revision = "0008_privacy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.used_refresh_tokens (
            token_hash text PRIMARY KEY,
            session_id uuid NOT NULL REFERENCES public.sessions ON DELETE CASCADE,
            expires_at timestamptz NOT NULL
        );
        CREATE INDEX used_refresh_tokens_session_idx
            ON public.used_refresh_tokens (session_id, expires_at);
        ALTER TABLE public.used_refresh_tokens ENABLE ROW LEVEL SECURITY;
        REVOKE ALL ON public.used_refresh_tokens FROM PUBLIC, app_server_ops, app_user_ops;

        CREATE OR REPLACE FUNCTION public.fn_rotate_session(p_current text, p_new text)
        RETURNS TABLE (account_id uuid, session_id uuid)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        DECLARE
            active_session uuid;
            active_user uuid;
            previous_expiry timestamptz;
        BEGIN
            SELECT s.id, s.user_id, s.expires_at
            INTO active_session, active_user, previous_expiry
            FROM public.sessions s JOIN public.users u ON u.id=s.user_id
            WHERE s.refresh_hash=p_current AND s.expires_at>now()
              AND s.revoked_at IS NULL AND u.deleted_at IS NULL
            FOR UPDATE OF s;

            IF FOUND THEN
                INSERT INTO public.used_refresh_tokens(token_hash, session_id, expires_at)
                    VALUES (p_current, active_session, previous_expiry);
                UPDATE public.sessions
                    SET refresh_hash=p_new, expires_at=now()+interval '30 days'
                    WHERE id=active_session;
                DELETE FROM public.used_refresh_tokens AS used
                    WHERE used.session_id=active_session AND used.expires_at<=now();
                RETURN QUERY SELECT active_user, active_session;
            ELSE
                UPDATE public.sessions s SET revoked_at=now()
                    FROM public.used_refresh_tokens used
                    WHERE used.token_hash=p_current AND used.expires_at>now()
                      AND s.id=used.session_id AND s.revoked_at IS NULL;
            END IF;
        END
        $fn$;
    """)


def downgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION public.fn_rotate_session(p_current text, p_new text)
        RETURNS TABLE (account_id uuid, session_id uuid)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
            UPDATE public.sessions s SET refresh_hash=p_new, expires_at=now()+interval '30 days'
                FROM public.users u
                WHERE s.refresh_hash=p_current AND s.expires_at>now() AND s.revoked_at IS NULL
                  AND u.id=s.user_id AND u.deleted_at IS NULL
                RETURNING s.user_id, s.id;
        $fn$;
        DROP TABLE public.used_refresh_tokens;
    """)
