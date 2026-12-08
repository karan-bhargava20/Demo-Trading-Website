"""Add single-use guardian confirmation to Phase 1A onboarding."""

from alembic import op

revision = "0005_guardian_consent"
down_revision = "0004_google_onboarding"
branch_labels = None
depends_on = None

SCOPE = "NULLIF(current_setting('app.user_id', true), '')::uuid"
FUNCTIONS = (
    "fn_begin_minor_onboarding(uuid,text,text)",
    "fn_request_guardian_consent(uuid,text,text,text)",
    "fn_confirm_guardian_consent(text)",
)


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.parental_consents
            ADD COLUMN confirmation_hash text UNIQUE,
            ADD COLUMN confirmation_expires_at timestamptz;
        ALTER TABLE public.profiles ADD CONSTRAINT minor_simple_only
            CHECK (NOT is_minor OR ui_mode IS DISTINCT FROM 'advanced');
    """)
    op.execute(f"""
        CREATE FUNCTION public.fn_begin_minor_onboarding(p_user uuid, p_experience text, p_language text)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        BEGIN
            IF p_user IS DISTINCT FROM {SCOPE} THEN RETURN false; END IF;
            UPDATE public.profiles SET age_bracket = '15_17', is_minor = true, consent_status = 'pending',
                experience = p_experience, language = p_language, ui_mode = NULL
                WHERE user_id = p_user AND onboarding_step = 2 AND age_bracket IS NULL;
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO public.usage_events (user_id, feature_key, event, meta)
                VALUES (p_user, 'onboarding', 'onboarding_step', '{{"step": 2}}');
            RETURN true;
        END;
        $fn$;

        CREATE FUNCTION public.fn_request_guardian_consent(
            p_user uuid, p_email text, p_email_hash text, p_confirmation_hash text
        ) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        BEGIN
            IF p_user IS DISTINCT FROM {SCOPE} THEN RETURN 'unavailable'; END IF;
            PERFORM 1 FROM public.profiles
                WHERE user_id = p_user AND is_minor AND consent_status = 'pending' AND onboarding_step = 2
                FOR UPDATE;
            IF NOT FOUND THEN RETURN 'unavailable'; END IF;
            IF EXISTS (SELECT 1 FROM public.users WHERE id = p_user AND lower(email) = lower(p_email))
                THEN RETURN 'same'; END IF;
            INSERT INTO public.parental_consents (
                user_id, parent_email_hash, status, confirmation_hash, confirmation_expires_at
            ) VALUES (p_user, p_email_hash, 'pending', p_confirmation_hash, now() + interval '24 hours')
            ON CONFLICT (user_id) DO UPDATE SET parent_email_hash = excluded.parent_email_hash,
                confirmation_hash = excluded.confirmation_hash,
                confirmation_expires_at = excluded.confirmation_expires_at, requested_at = now()
            WHERE parental_consents.status = 'pending'
                AND parental_consents.requested_at <= now() - interval '5 minutes';
            IF NOT FOUND THEN RETURN 'wait'; END IF;
            RETURN 'ready';
        END;
        $fn$;

        CREATE FUNCTION public.fn_confirm_guardian_consent(p_confirmation_hash text)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        DECLARE account uuid;
        BEGIN
            SELECT user_id INTO account FROM public.parental_consents
                WHERE confirmation_hash = p_confirmation_hash AND status = 'pending'
                  AND confirmation_expires_at > now();
            IF account IS NULL THEN RETURN false; END IF;
            PERFORM 1 FROM public.profiles p JOIN public.users u ON u.id = p.user_id
                WHERE p.user_id = account AND p.is_minor AND p.consent_status = 'pending'
                  AND p.onboarding_step = 2 AND u.deleted_at IS NULL FOR UPDATE OF p;
            IF NOT FOUND THEN RETURN false; END IF;
            UPDATE public.parental_consents SET status = 'active', verified_at = now(),
                confirmation_hash = NULL, confirmation_expires_at = NULL
                WHERE user_id = account AND confirmation_hash = p_confirmation_hash
                  AND status = 'pending' AND confirmation_expires_at > now();
            IF NOT FOUND THEN RETURN false; END IF;
            UPDATE public.profiles SET consent_status = 'active', onboarding_step = 3 WHERE user_id = account;
            RETURN true;
        END;
        $fn$;
    """)
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{function} TO app_server_ops")
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.fn_set_consent_status(p_user uuid, p_status text) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
            UPDATE public.profiles SET consent_status = 'revoked'
                WHERE user_id = p_user AND p_user = {SCOPE} AND is_minor AND p_status = 'revoked';
        $fn$;
    """)
    replace_mode_function("(NOT is_minor OR (consent_status = 'active' AND p_mode = 'simple'))")


def replace_mode_function(minor_condition: str) -> None:
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.fn_select_mode(p_user uuid, p_mode text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        BEGIN
            IF p_user IS DISTINCT FROM {SCOPE} THEN RETURN false; END IF;
            UPDATE public.profiles SET ui_mode = p_mode, onboarding_step = 4
                WHERE user_id = p_user AND onboarding_step = 3 AND {minor_condition};
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO public.usage_events (user_id, feature_key, event, meta)
                VALUES (p_user, 'onboarding', 'mode_selected', jsonb_build_object('mode', p_mode));
            INSERT INTO public.usage_events (user_id, feature_key, event, meta)
                VALUES (p_user, 'onboarding', 'onboarding_step', '{{"step": 3}}');
            RETURN true;
        END;
        $fn$;
    """)


def downgrade() -> None:
    replace_mode_function("NOT is_minor")
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.fn_set_consent_status(p_user uuid, p_status text) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
            UPDATE public.profiles SET consent_status = p_status
                WHERE user_id = p_user AND p_user = {SCOPE} AND is_minor;
        $fn$;
    """)
    for function in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION public.{function}")
    op.execute("""
        ALTER TABLE public.profiles DROP CONSTRAINT minor_simple_only;
        ALTER TABLE public.parental_consents DROP COLUMN confirmation_hash, DROP COLUMN confirmation_expires_at;
    """)
